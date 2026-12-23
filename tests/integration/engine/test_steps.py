"""The engine seam of DESIGN §19: several calls for one cell, giving up, the
sticky model, and runs over chosen rows."""

from __future__ import annotations

import asyncio
import signal
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import (
    MODEL,
    Fleet,
    cell_views,
    completions,
    counts,
    engine,
    make_project,
    outcomes,
    spec,
    until,
    user_text,
)
from two_calls import SECOND, TwoCalls, steps_for

from odt.contracts import Condition
from odt.db import repo_arenas, repo_attempts, repo_cells, repo_columns, repo_runs, repo_votes
from odt.engine import create_run, dispatcher, rerun_cell, retry_failed, run_summary
from odt.engine.steps import Steps
from odt.testing import FakeServer


def answer(text: str) -> dict[str, str]:
    return {"answer": text, "explanation": f"because {text}"}


def two_models() -> FakeServer:
    """One machine that has both models and says which one answered."""
    server = FakeServer(mode="ollama")
    server.model_tags = [MODEL, SECOND]
    server.script = lambda model, request: answer(f"from {model}")
    return server


async def finish(data_dir: Path, run_id: str, steps: Steps | None = None) -> None:
    """Work on the run, with every column made of ``steps``; None: as built."""
    options: dict[str, Any] = {} if steps is None else {"steps_factory": lambda column: steps}
    await asyncio.wait_for(engine(data_dir, **options).run_until_idle(run_id=run_id), 30)


def cell_row(conn: sqlite3.Connection, cell_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM cells WHERE id = ?", (cell_id,)).fetchone()
    assert row is not None
    return row


def asked(server: FakeServer) -> list[str]:
    return [str(request.json_body()["model"]) for request in completions(server)]


async def test_two_calls_make_one_vote_and_the_second_answer_is_the_cell(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", two_models())
    server.prompt_tokens = 31
    project = make_project(conn, [spec("a")], rows=1)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id, TwoCalls())

    [view] = cell_views(conn, run.run_id)
    assert (view.status, view.value, view.model, view.tries, view.flag) == (
        "done",
        f"from {SECOND}",
        SECOND,
        1,
        None,
    )
    assert view.prompt_tokens == 31
    [vote] = repo_votes.list_for_cell(conn, view.id)
    assert (vote.role, vote.value, vote.served_model, vote.explanation) == (
        "answer",
        f"from {MODEL}",
        MODEL,
        f"because from {MODEL}",
    )
    assert [a.model for a in repo_attempts.list_for_cell(conn, view.id)] == [MODEL, SECOND]
    assert run_summary(conn, run.run_id).status == "finished"


_ENGINE_PROCESS = """
import asyncio, sys
sys.path.insert(0, sys.argv[2])
from two_calls import steps_for
from odt.engine import Engine

async def main():
    await Engine(sys.argv[1], tick_s=0.02, steps_factory=steps_for).run_forever(asyncio.Event())

asyncio.run(main())
"""


async def test_i6_an_engine_killed_between_two_calls_makes_only_the_second(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    first = await fleet.add("one")
    second = FakeServer(mode="ollama")
    second.model_tags = [SECOND]
    second.completion_delay_s = 60.0
    await fleet.add("two", second)
    project = make_project(conn, [spec("a")], rows=1)
    run = create_run(conn, project, models=[MODEL])

    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _ENGINE_PROCESS, str(data_dir), str(Path(__file__).parent)
    )
    try:
        await until(lambda: len(completions(second)) == 1, timeout=20)
    finally:
        process.send_signal(signal.SIGKILL)
        await process.wait()
    [view] = cell_views(conn, run.run_id)
    assert view.value is None
    assert len(repo_votes.list_for_cell(conn, view.id)) == 1

    second.completion_delay_s = 0.0
    await finish(data_dir, run.run_id, TwoCalls())

    assert counts(conn, run.run_id) == {"done": 1}
    assert len(completions(first)) == 1  # the first answer was kept, not asked again
    assert len(completions(second)) == 2  # the one the kill lost, and its repeat
    assert len(repo_votes.list_for_cell(conn, view.id)) == 1


async def test_i1_a_call_given_up_keeps_the_held_answer_and_flags_it(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", two_models())
    server.script = lambda model, request: answer("kept") if model == MODEL else "not json"
    server.prompt_tokens = 29
    project = make_project(conn, [spec("a")], rows=1)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id, TwoCalls())

    [view] = cell_views(conn, run.run_id)
    assert (view.status, view.value, view.model) == ("done", "kept", MODEL)
    assert view.flag is not None and view.flag.startswith("gave up: invalid JSON")
    assert view.tries == 3 and view.prompt_tokens == 29
    assert outcomes(conn, run.run_id) == {"ok": 1, "invalid": 3}
    summary = run_summary(conn, run.run_id)
    assert (summary.status, summary.needs_review) == ("finished", 1)


async def test_a_rejected_second_call_is_given_up_at_once(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    first = await fleet.add("one")
    second = FakeServer(mode="ollama")
    second.model_tags = [SECOND]
    second.fail_nth, second.fail_status, second.fail_completions_only = 1, 400, True
    await fleet.add("two", second)
    project = make_project(conn, [spec("a")], rows=1)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id, TwoCalls())

    [view] = cell_views(conn, run.run_id)
    assert view.status == "done" and view.flag is not None and "gave up" in view.flag
    assert len(completions(first)) == len(completions(second)) == 1


async def test_i1_a_cell_that_holds_no_answer_fails(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", two_models())
    server.script = lambda model, request: "not json"
    project = make_project(conn, [spec("a")], rows=1)
    run = create_run(conn, project, models=[MODEL], max_tries=2)

    await finish(data_dir, run.run_id, TwoCalls())

    [view] = cell_views(conn, run.run_id)
    assert (view.status, view.value) == ("failed", None)
    assert repo_votes.list_for_cell(conn, view.id) == []


async def test_an_invalid_first_answer_can_escalate_without_a_retry(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", two_models())
    server.script = lambda model, request: "not json" if model == MODEL else answer("second")
    project = make_project(conn, [spec("a")], rows=1)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id, TwoCalls(escalate_invalid=True))

    [view] = cell_views(conn, run.run_id)
    assert (view.status, view.value, view.model) == ("done", "second", SECOND)
    assert asked(server) == [MODEL, SECOND]
    assert repo_votes.list_for_cell(conn, view.id) == []
    assert cell_row(conn, view.id)["escalated"] == 1


async def test_a_re_run_forgets_the_votes_the_flag_and_the_escalation(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", two_models())
    server.script = lambda model, request: answer("kept") if model == MODEL else "not json"
    project = make_project(conn, [spec("a")], rows=1)
    run = create_run(conn, project, models=[MODEL])
    await finish(data_dir, run.run_id, TwoCalls())
    [view] = cell_views(conn, run.run_id)
    assert view.flag and repo_votes.list_for_cell(conn, view.id)

    rerun_cell(conn, view.id)

    row = cell_row(conn, view.id)
    assert (row["status"], row["flag"], row["escalated"]) == ("pending", None, 0)
    assert repo_votes.list_for_cell(conn, view.id) == []


async def test_retrying_a_failed_cell_keeps_its_votes_and_a_re_run_does_not(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", two_models())
    server.script = lambda model, request: answer("kept") if model == MODEL else "not json"
    project = make_project(conn, [spec("a")], rows=1)
    run = create_run(conn, project, models=[MODEL])
    steps = TwoCalls(keep_held=False)
    await finish(data_dir, run.run_id, steps)
    [view] = cell_views(conn, run.run_id)
    assert view.status == "failed"

    retry_failed(conn, run.run_id)
    assert len(repo_votes.list_for_cell(conn, view.id)) == 1
    server.script = lambda model, request: answer(f"from {model}")
    before = len(completions(server))
    await finish(data_dir, run.run_id, steps)
    assert asked(server)[before:] == [SECOND]  # only the call that was missing

    server.script = lambda model, request: "not json" if model == SECOND else answer("kept")
    rerun_cell(conn, view.id)
    await finish(data_dir, run.run_id, steps)
    assert cell_row(conn, view.id)["status"] == "failed"
    rerun_cell(conn, view.id)  # a failed cell: no trigger covers this one
    assert repo_votes.list_for_cell(conn, view.id) == []
    assert cell_row(conn, view.id)["escalated"] == 0


@pytest.mark.parametrize("margin", [16, 2])  # 2: most rows lie beyond what a tick reads first
async def test_one_slot_and_two_models_change_the_model_once(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    monkeypatch: pytest.MonkeyPatch,
    margin: int,
) -> None:
    monkeypatch.setattr(dispatcher, "_READY_MARGIN", margin)
    server = await fleet.add("local", two_models())
    project = make_project(conn, [spec("a")], rows=12)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id, TwoCalls())

    assert asked(server) == [MODEL] * 12 + [SECOND] * 12


async def test_a_run_of_higher_priority_takes_the_server_from_the_sticky_model(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", two_models())
    server.completion_delay_s = 0.05
    low = make_project(conn, [spec("a")], rows=6, name="low")
    high = make_project(conn, [spec("b")], rows=2, name="high")
    create_run(conn, low, models=[MODEL])
    worker = engine(data_dir)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_forever(stop))
    try:
        await until(lambda: len(completions(server)) >= 1)
        create_run(conn, high, models=[SECOND], priority=5)
        await until(lambda: len(completions(server)) == 8)
    finally:
        stop.set()
        await asyncio.wait_for(task, 10)
    order = asked(server)
    assert order.index(SECOND) < 4 and order[-1] == MODEL


async def test_a_model_no_machine_has_leaves_the_run_waiting_and_names_it(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local")
    project = make_project(conn, [spec("a")], rows=40)
    run = create_run(conn, project, models=[MODEL])
    chosen = TwoCalls()
    worker = engine(data_dir, steps_factory=lambda column: chosen)

    await asyncio.wait_for(
        worker.run_until_idle(run_id=run.run_id, return_when_waiting=True), 30
    )

    summary = run_summary(conn, run.run_id)
    assert summary.status == "waiting"
    assert summary.wait_reason is not None and SECOND in summary.wait_reason
    assert summary.counts.pending == 40


async def test_later_columns_wait_for_the_last_call(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", two_models())
    project = make_project(conn, [spec("a"), spec("b", prompt="Given {a}.")], rows=1)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id, TwoCalls())

    second_column = [user_text(r) for r in completions(server) if "Given" in user_text(r)]
    assert second_column and all(f"Given from {SECOND}." in text for text in second_column)


# --- a run over chosen rows and columns, and arena runs ------------------------


def column_ids(conn: sqlite3.Connection, project: str) -> dict[str, str]:
    return {c.name: c.id for c in repo_columns.list_columns(conn, project)}


async def test_a_run_can_be_made_over_chosen_rows_columns_and_versions(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    project = make_project(
        conn,
        [spec("a", prompt="old a"), spec("b"), spec("c", condition=Condition("tag", "==", "x"))],
        rows=10,
    )
    ids = column_ids(conn, project)
    old = repo_columns.latest_version(conn, ids["a"])
    assert old is not None
    repo_columns.edit_spec(conn, ids["a"], spec("a", prompt="new a"))

    run = create_run(
        conn,
        project,
        models=[MODEL],
        rows=[7, 2, 7],
        column_ids=[ids["a"], ids["c"]],
        version_ids={ids["a"]: old.id},
    )

    made = {(v.row_idx, v.column_id) for v in cell_views(conn, run.run_id)}
    assert made == {(2, ids["a"]), (2, ids["c"]), (7, ids["a"]), (7, ids["c"])}
    assert run.preview.rows == 2 and run.preview.cells == 4
    await finish(data_dir, run.run_id)
    # row 2 is tag "y": its c is skipped; row 7 is "x"
    assert counts(conn, run.run_id) == {"done": 3, "skipped": 1}
    texts = [user_text(r) for r in completions(server)]
    assert any("Task: old a" in text for text in texts)
    assert not any("new a" in text for text in texts)


async def test_stop_and_resume_add_no_rows_to_a_run_over_chosen_rows(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    from odt.engine import resume_run, stop_run

    await fleet.add("local")
    project = make_project(conn, [spec("a")], rows=10)
    run = create_run(conn, project, models=[MODEL], rows=[1, 3])
    stop_run(conn, run.run_id)

    resume_run(conn, run.run_id)

    assert counts(conn, run.run_id) == {"pending": 2}


async def test_arena_runs_are_worked_on_and_left_out_of_the_lists(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local")
    project = make_project(conn, [spec("a")], rows=4)
    [column] = repo_columns.list_columns(conn, project)
    arena = repo_arenas.create(
        conn,
        project,
        column.id,
        repo_runs_dataset(conn, project),
        [0, 1],
        {},
    )
    run = create_run(
        conn, project, models=[MODEL], rows=arena.rows, arena_id=arena.id, arena_label="one"
    )

    assert repo_runs.list_runs(conn, project) == []
    assert repo_runs.list_runs_by_status(conn, ("running",)) == []
    [listed] = repo_runs.list_arena_runs(conn, arena.id)
    assert (listed.id, listed.arena_label) == (run.run_id, "one")

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 2}
    plain = create_run(conn, project, models=[MODEL])
    assert plain.number == 2  # the numbers stay unique
    assert [r.id for r in repo_runs.list_runs(conn, project)] == [plain.run_id]


def repo_runs_dataset(conn: sqlite3.Connection, project: str) -> str:
    from odt.db import repo_datasets

    dataset = repo_datasets.current_dataset(conn, project)
    assert dataset is not None
    return dataset.id


async def test_the_export_names_why_a_cell_is_flagged(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    from odt.ingest import export_run

    server = await fleet.add("local", two_models())
    server.script = lambda model, request: answer("kept") if model == MODEL else "not json"
    project = make_project(conn, [spec("a")], rows=2)
    run = create_run(conn, project, models=[MODEL])

    def header(**options: Any) -> list[str]:
        data = export_run(conn, run.run_id, **options).data.decode("utf-8-sig")
        return data.splitlines()[0].split(",")

    assert "a_flag" not in header(provenance=True)
    await finish(data_dir, run.run_id, TwoCalls())

    assert header(provenance=True)[-3:] == ["a_machine", "a_model", "a_flag"]
    assert "a_flag" not in header()
    body = export_run(conn, run.run_id, provenance=True).data.decode("utf-8-sig")
    assert body.count("gave up: invalid JSON") == 2
    assert repo_cells.count_needs_review(conn, run.run_id) == 2


def test_an_extension_module_is_used_for_the_columns_it_claims() -> None:
    from odt.engine import steps

    assert isinstance(steps.steps_for(spec("a")), steps.PlainSteps)
    assert isinstance(steps_for(spec("a")), TwoCalls)
