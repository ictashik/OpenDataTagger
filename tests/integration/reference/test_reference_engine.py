"""DESIGN §23 end to end: the index, the lookup before a call, and what may not
happen (I1, I2, I4, I6)."""

from __future__ import annotations

import asyncio
import sqlite3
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
    outcomes,
    running_engine,
    until,
    user_text,
)
from reference_helpers import (
    ARM,
    EMBED,
    LEG,
    attach,
    embed_inputs,
    looking,
    make_rows,
    server,
)

from odt.contracts import AnswerType, ColumnSpec
from odt.db import repo_fleet, repo_reference, repo_runs
from odt.engine import InvalidRequestError, cell_prompt, create_run, review_cell
from odt.ingest import export_run, read_table
from odt.ingest.reference import remove_reference
from odt.testing import FakeServer, LoggedRequest


def file_of(conn: sqlite3.Connection, file_id: str) -> repo_reference.ReferenceFile:
    found = repo_reference.get_file(conn, file_id)
    assert found is not None
    return found


def ready(conn: sqlite3.Connection, file_id: str) -> bool:
    return file_of(conn, file_id).status == "ready"


def status(conn: sqlite3.Connection, run_id: str) -> tuple[str, str]:
    run = repo_runs.get_run(conn, run_id)
    assert run is not None
    return run.status, run.wait_reason or ""


async def test_the_message_carries_the_closest_passages_before_the_task(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = await fleet.add("local", server(), trusted=True)
    project = make_rows(conn, [looking()])
    attach(conn, data_dir, project)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id)

    [request] = completions(fake)
    assert user_text(request) == (
        "Record:\n  note: fracture of the arm\n\n"
        f"Reference data:\n  {ARM}\n  {LEG}\n\n"
        "Task: Fill in code."
    )
    [view] = cell_views(conn, run.run_id)
    assert view.status == "done"
    sources = ["codes.csv \u2014 row 0", "codes.csv \u2014 row 1"]
    assert repo_reference.cell_sources(conn, view.id) == sources
    # The detail shows the block that was sent, and the export names the sources.
    assert cell_prompt(conn, view.id).messages[1]["content"] == user_text(request)
    exported = read_table(export_run(conn, run.run_id).data)
    assert exported.columns == ("note", "code", "code_sources")
    assert exported.rows[0]["code_sources"] == "; ".join(sources)


async def test_a_check_by_another_model_sees_the_same_passages(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = server(MODEL, "big-model", EMBED)
    fake.context_length = 32768  # room for a verdict that thinks: 8000 tokens (§20)
    fake.script = lambda model, _request: (
        {"ok": True, "reason": "it is so"} if model == "big-model" else {"answer": "S52"}
    )
    await fleet.add("local", fake, trusted=True)
    column = looking(extra={"retrieval": {"top_k": 1}, "quality": {"verify": {"by": ["big-model"]}}})
    project = make_rows(conn, [column])
    attach(conn, data_dir, project)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id)

    answer, check = completions(fake)
    for request in (answer, check):
        assert f"Reference data:\n  {ARM}\n\nTask:" in user_text(request)
    assert counts(conn, run.run_id) == {"done": 1}


async def test_i6_an_interrupted_index_embeds_nothing_twice(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = await fleet.add("local", server(), trusted=True)
    fake.delay_s = 0.2
    project = make_rows(conn, [looking()])
    lines = "".join(f"synthetic passage {i:03d},{i}\n" for i in range(80))
    found = attach(conn, data_dir, project, data=f"term,code\n{lines}".encode())

    def indexed() -> int:
        return file_of(conn, found.id).embedded

    async with running_engine(data_dir):
        await until(lambda: indexed() >= 16)
    stopped_at = indexed()
    assert 16 <= stopped_at < 80
    assert len(embed_inputs(fake)) == stopped_at  # the batch that was out was kept

    fake.delay_s = 0.0
    async with running_engine(data_dir):
        await until(lambda: indexed() == 80)

    sent = embed_inputs(fake)
    assert len(sent) == len(set(sent)) == 80
    assert max(len(r.json_body()["input"]) for r in fake.requests if r.path == "/api/embed") == 16


async def test_i4_vectors_are_made_only_on_allowed_ollama_machines(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    allowed = await fleet.add("allowed", server(), trusted=True)
    other = await fleet.add("other", server(), trusted=True)
    stranger = await fleet.add("stranger", server(), trusted=False)
    project = make_rows(
        conn, [looking()], ["fracture of the arm"] * 6,
        allowed_machines=(fleet.machine("allowed").id,),
    )
    attach(conn, data_dir, project)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 6}
    assert len(embed_inputs(allowed)) == 4 + 6  # the passages, then one query per row
    for untouched in (other, stranger):
        assert not [r for r in untouched.requests if r.method == "POST" and r.path != "/api/show"]


async def test_i4_a_project_with_no_allowed_ollama_machine_waits_and_says_why(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    ollama = await fleet.add("local", server(), trusted=True)
    router = await fleet.add("relay", relayed(), trusted=True)
    relay = tuple(
        m.id for m in (fleet.machine("relay", "alpha"), fleet.machine("relay", "beta"))
    )
    project = make_rows(conn, [looking()], allowed_machines=relay)
    attach(conn, data_dir, project)
    run = create_run(conn, project, models=[MODEL])

    await asyncio.wait_for(
        engine(data_dir).run_until_idle(run_id=run.run_id, return_when_waiting=True), 20
    )

    state, reason = status(conn, run.run_id)
    assert state == "waiting"
    assert "waiting to index reference file 'codes.csv'" in reason
    assert f"no ollama host with {EMBED}" in reason or f"make vectors with {EMBED}" in reason
    assert not embed_inputs(ollama)
    assert not completions(router) and not completions(ollama)


async def test_with_embeddings_down_the_model_is_never_asked(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = await fleet.add("local", server(), trusted=True)
    project = make_rows(conn, [looking()])
    found = attach(conn, data_dir, project)
    async with running_engine(data_dir):
        await until(lambda: ready(conn, found.id))
    fake.fail_embeddings = True
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id)

    assert not completions(fake)  # D10: not without its references
    [view] = cell_views(conn, run.run_id)
    assert view.status == "failed" and view.value is None  # I1
    assert "reference lookup failed" in (view.error or "")
    assert outcomes(conn, run.run_id) == {"server_error": 3}


async def test_an_embedding_server_that_is_gone_leaves_the_run_waiting(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    chat = await fleet.add("chat", server(MODEL), trusted=True)
    await fleet.add("vectors", server(EMBED), trusted=True)
    project = make_rows(conn, [looking()])
    found = attach(conn, data_dir, project)
    async with running_engine(data_dir):
        await until(lambda: ready(conn, found.id))
    fleet.running["vectors"].kill()
    run = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: status(conn, run.run_id)[0] == "waiting")

    assert "cannot look things up" in status(conn, run.run_id)[1]
    assert not completions(chat)
    assert counts(conn, run.run_id) == {"pending": 1}


async def test_i2_a_file_added_or_removed_after_the_start_changes_nothing_of_a_run(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = await fleet.add("local", server(), trusted=True)
    project = make_rows(conn, [looking(top_k=3)])
    first = attach(conn, data_dir, project, "arm.txt", b"arm fractures are coded S52")
    run = create_run(conn, project, models=[MODEL])
    later = attach(conn, data_dir, project, "late.txt", b"fracture of the arm fracture of the arm")
    assert remove_reference(conn, data_dir, first.id)

    await finish(data_dir, run.run_id)

    [request] = completions(fake)
    assert "(arm.txt)" in user_text(request) and "late.txt" not in user_text(request)
    assert [f.filename for f in repo_reference.list_files(conn, project)] == ["late.txt"]
    assert (data_dir / first.file).exists()  # the run keeps what it was started with

    newer = create_run(conn, project, models=[MODEL])
    await finish(data_dir, newer.run_id)
    assert "(late.txt)" in user_text(completions(fake)[-1])
    assert "arm.txt" not in user_text(completions(fake)[-1])
    assert later.id != first.id


async def test_a_file_no_run_used_is_deleted_when_removed(
    conn: sqlite3.Connection, data_dir: Path
) -> None:
    project = make_rows(conn, [looking()])
    found = attach(conn, data_dir, project)
    assert (data_dir / found.file).stat().st_mode & 0o777 == 0o600

    assert remove_reference(conn, data_dir, found.id)

    assert not (data_dir / found.file).exists()
    assert repo_reference.get_file(conn, found.id) is None
    assert not remove_reference(conn, data_dir, found.id)


def test_a_run_that_looks_things_up_needs_a_file(conn: sqlite3.Connection) -> None:
    project = make_rows(conn, [looking()])
    with pytest.raises(InvalidRequestError, match="add a reference file first"):
        create_run(conn, project, models=[MODEL])


async def test_a_refused_index_fails_the_file_until_it_is_added_again(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = await fleet.add("local", server(), trusted=True)
    project = make_rows(conn, [looking()])
    found = attach(conn, data_dir, project)
    run = create_run(conn, project, models=[MODEL])
    fake.fail_embeddings, fake.fail_status = True, 400

    await asyncio.wait_for(
        engine(data_dir).run_until_idle(run_id=run.run_id, return_when_waiting=True), 20
    )

    state, reason = status(conn, run.run_id)
    assert state == "waiting" and "could not be indexed" in reason
    assert file_of(conn, found.id).status == "failed"
    assert not completions(fake)
    with pytest.raises(InvalidRequestError, match="could not be indexed"):
        create_run(conn, project, models=[MODEL])

    fake.fail_embeddings = False
    assert attach(conn, data_dir, project).status == "pending"
    await finish(data_dir, run.run_id)
    assert counts(conn, run.run_id) == {"done": 1}


async def test_an_index_is_given_up_after_failure_upon_failure(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = await fleet.add("local", server(), trusted=True)
    fake.fail_embeddings = True
    project = make_rows(conn, [looking()])
    found = attach(conn, data_dir, project)

    async with running_engine(data_dir):
        await until(lambda: file_of(conn, found.id).status == "failed")

    assert len([r for r in fake.requests if r.path == "/api/embed"]) == 5


def relayed() -> FakeServer:
    """A router whose two machines serve the chat model."""
    router = FakeServer(mode="router")
    for backend in router.backends:
        backend.model = MODEL
    return router


async def test_a_machine_trusted_after_the_start_can_make_the_vectors(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    router = await fleet.add("relay", relayed(), trusted=True)
    await fleet.add("local", server(EMBED), trusted=False)
    project = make_rows(conn, [looking()])
    attach(conn, data_dir, project)
    run = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: status(conn, run.run_id)[0] == "waiting")
        repo_fleet.set_trusted(conn, fleet.machine("local").id, True)
        await until(lambda: status(conn, run.run_id)[0] == "finished")

    assert f"Reference data:\n  {ARM}" in user_text(completions(router)[0])


async def test_a_narrowed_run_keeps_a_machine_that_makes_vectors(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("relay", relayed(), trusted=True)
    await fleet.add("local", server(EMBED), trusted=True)
    project = make_rows(conn, [looking()])
    attach(conn, data_dir, project)
    relay = [fleet.machine("relay", "alpha").id]

    with pytest.raises(InvalidRequestError, match="none of the selected machines can make"):
        create_run(conn, project, models=[MODEL], machine_ids=relay)
    both = [*relay, fleet.machine("local").id]
    run = create_run(conn, project, models=[MODEL], machine_ids=both)
    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 1}


def coded(**extra: object) -> ColumnSpec:
    """A list answered from a table too long to be its options (§23)."""
    retrieval = {"top_k": 2, "options_from": "code"}
    return looking(type=AnswerType.CATEGORY, extra={"retrieval": retrieval, **extra})


def offered(request: LoggedRequest) -> list[str]:
    schema = request.json_body()["response_format"]["json_schema"]["schema"]
    return list(schema["properties"]["answer"]["enum"])


async def test_the_options_of_a_cell_come_from_the_rows_found_for_it(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = await fleet.add("local", server(), trusted=True)
    project = make_rows(conn, [coded()], ["fracture of the arm", "high blood sugar"])
    attach(conn, data_dir, project)
    attach(conn, data_dir, project, "notes.txt", b"fracture of the arm, high blood sugar")
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id)

    arm, sugar = sorted(completions(fake), key=lambda r: "blood" in user_text(r))
    assert offered(arm) == ["S52", "S82"]
    assert offered(sugar)[0] == "E11"
    # Only a table with the column is searched.
    assert "notes.txt" not in user_text(arm) + user_text(sugar)
    for view, request in zip(cell_views(conn, run.run_id), (arm, sugar), strict=True):
        assert view.status == "done" and view.value in offered(request)
        shown = cell_prompt(conn, view.id).schema["properties"]["answer"]["enum"]
        assert shown == offered(request)
    # A person may correct to any code: which ones the row offered is not known.
    first = cell_views(conn, run.run_id)[0]
    assert review_cell(conn, first.id, "edit", " R50 ").effective_value == "R50"
    with pytest.raises(InvalidRequestError, match="empty"):
        review_cell(conn, first.id, "edit", "  ")


async def test_an_answer_that_was_not_offered_is_not_stored(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    fake = server()
    fake.script = lambda _model, _request: {"answer": "E11"}  # not among the two offered
    await fleet.add("local", fake, trusted=True)
    project = make_rows(conn, [coded()])
    attach(conn, data_dir, project)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, run.run_id)

    [view] = cell_views(conn, run.run_id)
    assert view.status == "failed" and view.value is None
    assert outcomes(conn, run.run_id) == {"invalid": 3}


def test_the_reference_table_must_have_the_column(
    conn: sqlite3.Connection, data_dir: Path
) -> None:
    project = make_rows(conn, [coded()])
    attach(conn, data_dir, project, "codes.csv", b"term,icd\nfracture,S52\n")

    with pytest.raises(InvalidRequestError, match="no reference CSV of the project has"):
        create_run(conn, project, models=[MODEL])
