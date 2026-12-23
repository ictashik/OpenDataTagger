"""What a person does to a run (DESIGN §6): pause, stop, resume, re-run, review;
from this process and from another one while cells are in flight."""

from __future__ import annotations

import asyncio
import dataclasses
import sqlite3
import sys
from pathlib import Path

import pytest
from engine_helpers import (
    MODEL,
    Fleet,
    cell_views,
    completions,
    counts,
    engine,
    finish,
    make_project,
    outcomes,
    running_engine,
    spec,
    until,
    user_text,
)

from odt.contracts import AnswerType, Condition
from odt.db import repo_columns, repo_projects, repo_reviews, repo_runs
from odt.engine import (
    InvalidRequestError,
    NotAllowedError,
    NotFoundError,
    create_run,
    pause_run,
    rerun_cell,
    resume_run,
    retry_failed,
    review_cell,
    run_summary,
    runs,
    stop_run,
)
from odt.engine.runs import canonical_value


async def test_pause_lets_requests_in_flight_finish_and_leases_nothing_new(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.completion_delay_s = 0.4
    project = make_project(conn, [spec("a")], rows=4)
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: counts(conn, created.run_id).get("leased") == 1)
        assert pause_run(conn, created.run_id).status == "paused"
        assert pause_run(conn, created.run_id).status == "paused"  # asking twice is fine
        await until(lambda: counts(conn, created.run_id).get("done") == 1)
        await asyncio.sleep(0.2)
        assert counts(conn, created.run_id) == {"done": 1, "pending": 3}
        assert len(completions(server)) == 1
        server.completion_delay_s = 0.0
        assert resume_run(conn, created.run_id).status == "running"
        await until(lambda: run_summary(conn, created.run_id).status == "finished")


async def test_stop_abandons_the_request_in_flight_and_resume_finishes(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.completion_delay_s = 3.0
    project = make_project(conn, [spec("a")], rows=3)
    created = create_run(conn, project, models=[MODEL])

    work = asyncio.create_task(engine(data_dir).run_until_idle(run_id=created.run_id))
    await until(lambda: counts(conn, created.run_id).get("leased") == 1)
    stop_run(conn, created.run_id)
    # The engine does not wait the 3 s for the reply.
    await asyncio.wait_for(work, 1.5)

    assert counts(conn, created.run_id) == {"cancelled": 3}
    assert all(v.value is None for v in cell_views(conn, created.run_id))
    assert outcomes(conn, created.run_id) == {}
    assert run_summary(conn, created.run_id).counts.cancelled == 3

    server.completion_delay_s = 0.0
    assert resume_run(conn, created.run_id).status == "running"
    await finish(data_dir, created.run_id)
    assert counts(conn, created.run_id) == {"done": 3}


_OTHER_PROCESS = """
import sys
from odt import engine

conn = engine.open_database(sys.argv[1])
action = {"pause": engine.pause_run, "resume": engine.resume_run, "stop": engine.stop_run}
print(action[sys.argv[2]](conn, sys.argv[3]).status)
"""


async def _elsewhere(data_dir: Path, action: str, run_id: str) -> str:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _OTHER_PROCESS,
        str(data_dir),
        action,
        run_id,
        stdout=asyncio.subprocess.PIPE,
    )
    out, _ = await asyncio.wait_for(process.communicate(), 30)
    assert process.returncode == 0
    return out.decode().strip()


async def test_pause_and_stop_from_another_process_while_cells_are_in_flight(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", slots=4)
    server.completion_delay_s = 2.0
    project = make_project(conn, [spec("a"), spec("b")], rows=20)
    created = create_run(conn, project, models=[MODEL])
    run_id = created.run_id

    async with running_engine(data_dir) as worker:
        await until(lambda: counts(conn, run_id).get("leased") == 4)
        assert await _elsewhere(data_dir, "pause", run_id) == "paused"
        await until(lambda: counts(conn, run_id).get("done") == 4)
        await asyncio.sleep(0.2)
        assert counts(conn, run_id) == {"done": 4, "pending": 36}
        assert len(completions(server)) == 4

        assert await _elsewhere(data_dir, "resume", run_id) == "running"
        await until(lambda: counts(conn, run_id).get("leased") == 4)
        assert await _elsewhere(data_dir, "stop", run_id) == "stopped"
        await until(lambda: not worker._in_flight, timeout=1.0)  # not after the reply
        await asyncio.sleep(2.2)  # the late replies have been sent by now
        assert counts(conn, run_id) == {"done": 4, "cancelled": 36}
        assert outcomes(conn, run_id) == {"ok": 4}

        server.completion_delay_s = 0.0
        assert await _elsewhere(data_dir, "resume", run_id) == "running"
        await until(lambda: run_summary(conn, run_id).status == "finished", timeout=20)
    assert counts(conn, run_id) == {"done": 40}


async def test_retry_and_rerun_reopen_a_finished_run(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.invalid_nth = 1
    project = make_project(conn, [spec("a")], rows=2)
    created = create_run(conn, project, models=[MODEL], max_tries=1)
    await finish(data_dir, created.run_id)
    assert run_summary(conn, created.run_id).status == "finished_with_errors"
    with pytest.raises(NotAllowedError):
        resume_run(conn, created.run_id)
    with pytest.raises(NotAllowedError):
        pause_run(conn, created.run_id)
    with pytest.raises(NotAllowedError):
        stop_run(conn, created.run_id)

    server.invalid_nth = None
    assert retry_failed(conn, created.run_id).status == "running"
    await finish(data_dir, created.run_id)
    assert run_summary(conn, created.run_id).status == "finished"
    assert retry_failed(conn, created.run_id).status == "finished"  # nothing failed

    view = cell_views(conn, created.run_id)[0]
    review_cell(conn, view.id, "reject")
    again = rerun_cell(conn, view.id)
    assert (again.status, again.value, again.tries, again.review) == ("pending", None, 0, None)
    assert run_summary(conn, created.run_id).status == "running"
    with pytest.raises(NotAllowedError):
        rerun_cell(conn, view.id)  # it is pending now
    await finish(data_dir, created.run_id)
    assert run_summary(conn, created.run_id).status == "finished"


async def test_an_edit_of_a_failed_cell_runs_the_cells_it_unblocks(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.invalid_nth = 1
    project = make_project(conn, [spec("a"), spec("b")], rows=2)
    created = create_run(conn, project, models=[MODEL], max_tries=1)
    await finish(data_dir, created.run_id)
    assert run_summary(conn, created.run_id).counts.blocked == 2

    server.invalid_nth = None
    failed = next(v for v in cell_views(conn, created.run_id) if v.status == "failed")
    with pytest.raises(NotAllowedError):
        review_cell(conn, failed.id, "accept")
    edited = review_cell(conn, failed.id, "edit", "a person's answer")
    assert (edited.status, edited.value, edited.effective_value) == (
        "failed",
        None,
        "a person's answer",
    )
    summary = run_summary(conn, created.run_id)
    assert (summary.status, summary.finished_at) == ("running", None)
    await finish(data_dir, created.run_id)

    # An edited cell stays failed; the other row's dependent stays blocked.
    summary = run_summary(conn, created.run_id)
    assert summary.status == "finished_with_errors"
    assert (summary.counts.done, summary.counts.failed, summary.counts.blocked) == (1, 2, 1)
    assert "  a: a person's answer" in user_text(completions(server)[-1])


def test_an_edit_is_checked_against_the_column_type() -> None:
    boolean = spec("b", type=AnswerType.BOOL)
    choice = spec("c", type=AnswerType.CATEGORY, options=("Billing", "other"))
    number = spec("n", type=AnswerType.NUMBER, minimum=0, maximum=10)
    shape = spec("j", type=AnswerType.JSON, json_schema={"type": "array"})
    assert canonical_value(boolean, " YES ") == "yes"
    assert canonical_value(choice, "billing") == "Billing"
    assert canonical_value(number, "3.50") == "3.5"
    assert canonical_value(shape, '[1, "two"]') == '[1,"two"]'
    assert canonical_value(spec("t"), "  as typed ") == "  as typed "
    for column, wrong in (
        (boolean, "maybe"),
        (choice, "sales"),
        (number, "11"),
        (number, "ten"),
        (number, "NaN"),
        (shape, '{"a": 1}'),
        (shape, "["),
    ):
        with pytest.raises(InvalidRequestError):
            canonical_value(column, wrong)


async def test_i2_a_run_keeps_the_configuration_it_started_with(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    project = make_project(conn, [spec("a", prompt="First wording of {note}.")], rows=2)
    created = create_run(conn, project, models=[MODEL])
    before = repo_runs.get_run(conn, created.run_id)
    assert before is not None

    column = repo_columns.list_columns(conn, project)[0]
    repo_columns.edit_spec(conn, column.id, spec("a", prompt="Second wording."))
    repo_columns.create_column(conn, project, "later", 1, spec("later"))
    repo_projects.update(conn, project, context_columns=["tag"])
    await finish(data_dir, created.run_id)

    assert [user_text(r) for r in completions(server)] == [
        f"Record:\n  note: synthetic note {i:05d}\n  tag: {t}\n\n"
        f"Task: First wording of synthetic note {i:05d}."
        for i, t in enumerate(("y", "x"))
    ]
    after = repo_runs.get_run(conn, created.run_id)
    assert after is not None and after.snapshot == before.snapshot
    assert counts(conn, created.run_id) == {"done": 2}


async def test_i4_only_allowed_and_trusted_machines_see_rows(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    allowed = await fleet.add("allowed")
    stranger = await fleet.add("stranger", trusted=False, slots=4)
    outside = await fleet.add("outside", slots=4)
    ids = [fleet.machine(name).id for name in ("allowed", "stranger")]
    project = make_project(conn, [spec("a")], rows=6, allowed_machines=ids)

    created = create_run(conn, project, models=[MODEL])
    reasons = {m.host_name: m.reason for m in created.preview.machines}
    assert reasons == {
        "allowed": None,
        "stranger": "not trusted",
        "outside": "not allowed by the project",
    }
    run = repo_runs.get_run(conn, created.run_id)
    assert run is not None and run.snapshot.machine_ids == (fleet.machine("allowed").id,)
    await finish(data_dir, created.run_id)

    assert len(completions(allowed)) == 6
    assert completions(stranger) == [] and completions(outside) == []
    states = {m.name: m.state for m in run_summary(conn, created.run_id).machines}
    assert states == {"allowed": "idle", "stranger": "not_allowed", "outside": "not_allowed"}


async def test_i4_trust_taken_away_stops_the_rows_at_once(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    from odt.db import repo_fleet

    server = await fleet.add("local")
    server.completion_delay_s = 0.3
    project = make_project(conn, [spec("a")], rows=4)
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: len(completions(server)) == 1)
        repo_fleet.set_trusted(conn, fleet.machine("local").id, False)
        await until(lambda: run_summary(conn, created.run_id).status == "waiting")
        await asyncio.sleep(0.4)
    assert len(completions(server)) == 1
    assert counts(conn, created.run_id) == {"done": 1, "pending": 3}


async def test_i4_narrowing_applies_to_the_next_lease_and_widening_adds_nothing(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    kept = await fleet.add("kept")
    dropped = await fleet.add("dropped")
    later = await fleet.add("later")
    for server in (kept, dropped, later):
        server.completion_delay_s = 0.3
    first, second, third = (fleet.machine(n).id for n in ("kept", "dropped", "later"))
    project = make_project(conn, [spec("a")], rows=8, allowed_machines=[first, second])
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: len(completions(dropped)) == 1)
        # Take one machine of the run away and allow one the run never had.
        repo_projects.update(conn, project, allowed_machines=[first, third])
        await until(lambda: run_summary(conn, created.run_id).status == "finished")

    assert len(completions(dropped)) == 1
    assert completions(later) == []
    assert len(completions(kept)) == 7
    assert counts(conn, created.run_id) == {"done": 8}


async def test_a_run_stopped_while_being_created_is_completed_by_resume(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fleet.add("local")
    condition = Condition(field="tag", op="==", value="x")
    project = make_project(conn, [spec("a", condition=condition)], rows=6)
    monkeypatch.setattr(runs, "CHUNK_CELLS", 2)

    real = runs.datasets.get_rows
    calls = 0

    def interrupted(*args: object, **kwargs: object) -> object:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(runs.datasets, "get_rows", interrupted)
    with pytest.raises(KeyboardInterrupt):
        create_run(conn, project, models=[MODEL])
    monkeypatch.setattr(runs.datasets, "get_rows", real)

    run = repo_runs.list_runs(conn, project)[0]
    assert run.status == "draft" and sum(counts(conn, run.id).values()) == 2
    await finish(data_dir)  # the engine leaves a draft alone
    assert sum(counts(conn, run.id).values()) == 2
    assert stop_run(conn, run.id).status == "stopped"
    assert resume_run(conn, run.id).status == "running"
    assert sum(counts(conn, run.id).values()) == 6
    await finish(data_dir, run.id)
    assert counts(conn, run.id) == {"done": 3, "skipped": 3}


async def test_an_interrupted_creation_can_be_resumed_directly(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fleet.add("local")
    project = make_project(conn, [spec("a")], rows=3)
    monkeypatch.setattr(runs, "_materialise", lambda *args, **kwargs: None)
    monkeypatch.setattr(runs, "_start", lambda conn, run_id: repo_runs.get_run(conn, run_id))
    created = create_run(conn, project, models=[MODEL])
    monkeypatch.undo()
    assert created.status == "draft"
    assert resume_run(conn, created.run_id).status == "running"
    await finish(data_dir, created.run_id)
    assert counts(conn, created.run_id) == {"done": 3}


async def test_requests_that_cannot_be_carried_out_say_why(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    await fleet.add("local")
    empty = repo_projects.create(conn, "no data").id
    bare = make_project(conn, [], rows=2, name="no columns")
    choiceless = make_project(
        conn, [spec("c", type=AnswerType.CATEGORY)], rows=2, name="no options"
    )
    good = make_project(conn, [spec("a")], rows=2)
    cases = [
        (NotFoundError, "no project", ("missing",), {"models": [MODEL]}),
        (InvalidRequestError, "no data", (empty,), {"models": [MODEL]}),
        (InvalidRequestError, "no output columns", (bare,), {"models": [MODEL]}),
        (InvalidRequestError, "no options", (choiceless,), {"models": [MODEL]}),
        (InvalidRequestError, "model", (good,), {"models": [" "]}),
        (InvalidRequestError, "sample_rows", (good,), {"models": [MODEL], "sample_rows": 0}),
        (InvalidRequestError, "max_tries", (good,), {"models": [MODEL], "max_tries": 0}),
        (InvalidRequestError, "timeout_s", (good,), {"models": [MODEL], "timeout_s": 0}),
        (NotFoundError, "no machine", (good,), {"models": [MODEL], "machine_ids": ["nope"]}),
        (
            InvalidRequestError,
            "none of the selected",
            (good,),
            {"models": [MODEL], "machine_ids": []},
        ),
    ]
    for error, words, args, options in cases:
        with pytest.raises(error, match=words):
            create_run(conn, *args, **options)
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    for action in (pause_run, resume_run, retry_failed, run_summary, stop_run):
        with pytest.raises(NotFoundError):
            action(conn, "missing")
    for cell_action in (rerun_cell, lambda c, i: review_cell(c, i, "accept")):
        with pytest.raises(NotFoundError):
            cell_action(conn, 999)


async def test_a_review_of_a_cell_keeps_the_stored_answer(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local")
    project = make_project(conn, [spec("a", type=AnswerType.BOOL)], rows=1)
    created = create_run(conn, project, models=[MODEL])
    view = cell_views(conn, created.run_id)[0]
    with pytest.raises(NotAllowedError):
        review_cell(conn, view.id, "edit", "no")  # pending
    await finish(data_dir, created.run_id)
    with pytest.raises(InvalidRequestError):
        review_cell(conn, view.id, "edit")
    with pytest.raises(InvalidRequestError):
        review_cell(conn, view.id, "approve")

    edited = review_cell(conn, view.id, "edit", "No")
    assert (edited.value, edited.effective_value) == ("yes", "no")
    accepted = review_cell(conn, view.id, "accept", "ignored")
    assert accepted.effective_value == "yes" and accepted.review is not None
    assert [r.value for r in repo_reviews.list_for_cell(conn, view.id)] == ["no", None]
    assert dataclasses.asdict(run_summary(conn, created.run_id))["status"] == "finished"
