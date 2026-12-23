"""A whole run, start to end (brief T15): columns, conditions, context, routers,
several runs, and what a run records."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from engine_helpers import (
    MODEL,
    Fleet,
    cell_views,
    completions,
    counts,
    finish,
    make_project,
    outcomes,
    running_engine,
    spec,
    until,
    user_text,
)

from odt.contracts import AnswerType, Condition, Think
from odt.db import repo_runs
from odt.engine import cell_prompt, create_run, run_summary
from odt.testing import FakeServer

KIND = spec("kind", prompt="What kind is {note}?", type=AnswerType.CATEGORY, options=("a", "b"))


async def test_i3_a_whole_run_finishes_and_every_answer_has_provenance(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", slots=3)
    urgent = spec("urgent", type=AnswerType.BOOL)
    project = make_project(conn, [KIND, urgent], rows=8)

    created = create_run(conn, project, models=[MODEL])
    assert created.status == "running"
    assert created.preview.cells == 16
    assert [m.label for m in created.preview.used] == ["local/local"]
    await finish(data_dir, created.run_id)

    summary = run_summary(conn, created.run_id)
    assert (summary.status, summary.counts.done, summary.counts.total) == ("finished", 16, 16)
    assert summary.finished_at is not None
    for view in cell_views(conn, created.run_id):
        assert view.value in ("a", "yes")
        assert (view.machine, view.model) == ("local", MODEL)
        assert (view.prompt_tokens, view.completion_tokens, view.tries) == (11, 7, 1)
        assert view.elapsed_ms is not None
    assert outcomes(conn, created.run_id) == {"ok": 16}
    assert len(completions(server)) == 16
    # The second column is asked after the first, with its answer in the record.
    second = [user_text(r) for r in completions(server) if "Fill in urgent" in user_text(r)]
    assert len(second) == 8 and all("  kind: a" in text for text in second)
    sent = completions(server)[0].json_body()
    assert sent["max_tokens"] == 1024 and sent["reasoning_effort"] == "none"


async def test_conditions_are_evaluated_without_calls(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    project = make_project(
        conn,
        [
            # On an input column: decided when the run is created.
            spec("odd", condition=Condition(field="tag", op="==", value="x", default="no")),
            # On an earlier output, which answers "a": decided when that is done.
            KIND,
            spec("only_b", condition=Condition(field="kind", op="==", value="b")),
        ],
        rows=4,
    )

    created = create_run(conn, project, models=[MODEL])
    assert counts(conn, created.run_id) == {"pending": 10, "skipped": 2}
    await finish(data_dir, created.run_id)

    assert counts(conn, created.run_id) == {"done": 6, "skipped": 6}
    assert run_summary(conn, created.run_id).status == "finished"
    skipped = [v.value for v in cell_views(conn, created.run_id) if v.status == "skipped"]
    assert sorted(skipped) == ["N/A"] * 4 + ["no"] * 2
    assert len(completions(server)) == 6


async def test_a_condition_column_can_send_its_prompt_and_answer(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    why = spec(
        "why",
        context=(),
        condition=Condition(field="kind", op="==", value="a", send_context=True),
    )
    project = make_project(conn, [KIND, why], rows=1)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)

    text = user_text(completions(server)[1])
    assert text == (
        "Context from 'kind':\n"
        "  Prompt: What kind is synthetic note 00000?\n"
        "  Answer: a\n"
        "  Explanation: \n\n"
        "Task: Fill in why."
    )
    view = cell_views(conn, created.run_id)[1]
    assert cell_prompt(conn, view.id).messages[1]["content"] == text


async def test_sample_rows_takes_the_first_rows_and_priority_goes_first(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    first = make_project(conn, [spec("later")], rows=5, name="first")
    second = make_project(conn, [spec("sooner")], rows=5, name="second")
    low = create_run(conn, first, models=[MODEL], sample_rows=2)
    high = create_run(conn, second, models=[MODEL], sample_rows=3, priority=5)
    await finish(data_dir)

    asked = [user_text(r).rsplit("Task: ", 1)[1] for r in completions(server)]
    assert asked == ["Fill in sooner."] * 3 + ["Fill in later."] * 2
    assert [v.row_idx for v in cell_views(conn, low.run_id)] == [0, 1]
    assert run_summary(conn, high.run_id).status == "finished"


async def test_a_router_run_names_the_machine_and_waits_for_trust(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("router", FakeServer(mode="router"))
    project = make_project(conn, [KIND], rows=6)

    created = create_run(conn, project, models=["fake-model-a", "fake-model-b"])
    # Router machines start untrusted (§15): the run waits and says what to do.
    assert created.status == "waiting"
    reason = run_summary(conn, created.run_id).wait_reason
    assert reason is not None and "odt machine trust" in reason and "router/alpha" in reason

    from odt.db import repo_fleet

    async with running_engine(data_dir):
        repo_fleet.set_trusted(conn, fleet.machine("router", "alpha").id, True)
        await until(lambda: run_summary(conn, created.run_id).status == "finished")

    for view in cell_views(conn, created.run_id):
        assert (view.machine, view.model, view.status) == ("alpha", "fake-model-a", "done")
    for request in completions(server):
        assert request.path == "/batch/v1/chat/completions"
        assert request.headers["x-fleet-allow"] == "alpha"
        assert request.headers["x-fleet-models"] == "fake-model-a,fake-model-b"


async def test_a_cell_too_large_for_every_context_leaves_the_run_waiting(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = FakeServer(mode="ollama")
    server.context_length = 2048
    await fleet.add("local", server)
    project = make_project(conn, [spec("deep", think=Think.LOW)], rows=2)  # 8000 tokens
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: run_summary(conn, created.run_id).status == "waiting")

    reason = run_summary(conn, created.run_id).wait_reason
    assert reason is not None and "tokens" in reason and "2048" in reason
    assert completions(server) == []


async def test_a_run_over_more_than_one_chunk_is_materialised_whole(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    await fleet.add("local")
    condition = Condition(field="tag", op="==", value="x")
    project = make_project(conn, [KIND, spec("odd", condition=condition)], rows=6001)
    created = create_run(conn, project, models=[MODEL])
    assert counts(conn, created.run_id) == {"pending": 9001, "skipped": 3001}
    run = repo_runs.get_run(conn, created.run_id)
    assert run is not None and run.status == "running" and run.started_at is not None
