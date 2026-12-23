"""A reply cut off at the token limit (DESIGN §7, §10): asked once, and the cell
says what to change."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from engine_helpers import (
    MODEL,
    Fleet,
    cell_views,
    completions,
    finish,
    make_project,
    outcomes,
    running_engine,
    spec,
    until,
)

from odt.contracts import Think
from odt.db import repo_attempts
from odt.engine import create_run, run_summary
from odt.engine.runs import CutOffColumn
from odt.testing import FakeServer

THOUGHT_TOO_LONG = (
    "cut off at the token limit (8000 tokens, max_tokens 8000):"
    " raise max_tokens or lower thinking, then start a new run"
)


async def cutting(fleet: Fleet, name: str, *, tokens: int, reason: str = "length") -> FakeServer:
    """A machine whose replies stop before they hold an answer."""
    server = FakeServer(mode="ollama")
    server.context_length = 32_768  # a thinking column asks for 8,000 tokens
    await fleet.add(name, server)
    server.honour_schema = False
    server.reply_content = ""  # all of it went into thinking
    server.thinking_text = "hmm " * 20
    server.finish_reason, server.completion_tokens = reason, tokens
    return server


async def test_i1_a_reply_cut_off_at_the_limit_is_asked_once_and_the_cell_says_why(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await cutting(fleet, "local", tokens=8000)
    project = make_project(conn, [spec("a", think=Think.MEDIUM)], rows=2)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)

    assert len(completions(server)) == 2  # one a cell, never the same request again
    assert outcomes(conn, created.run_id) == {"invalid": 2}
    for view in cell_views(conn, created.run_id):
        assert (view.status, view.value, view.tries) == ("failed", None, 1)
        assert view.error == THOUGHT_TOO_LONG
        assert [a.error for a in repo_attempts.list_for_cell(conn, view.id)] == [THOUGHT_TOO_LONG]
    summary = run_summary(conn, created.run_id)
    assert summary.status == "finished_with_errors"
    assert summary.cut_off == (CutOffColumn("a", 2),)


@pytest.mark.parametrize(
    ("reason", "tokens"),
    [("length", 40), ("stop", 1024)],
    ids=["the server says length", "the tokens reach the limit"],
)
async def test_either_sign_of_the_limit_is_enough(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, reason: str, tokens: int
) -> None:
    server = await cutting(fleet, "local", tokens=tokens, reason=reason)
    project = make_project(conn, [spec("a")], rows=1)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)

    assert len(completions(server)) == 1
    [view] = cell_views(conn, created.run_id)
    # A column that does not think is not told to think less.
    assert view.error == (
        f"cut off at the token limit ({tokens} tokens, max_tokens 1024):"
        " raise max_tokens, then start a new run"
    )


async def test_a_bad_reply_below_the_limit_is_still_asked_again(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await cutting(fleet, "local", tokens=1023, reason="stop")
    project = make_project(conn, [spec("a")], rows=1)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)

    assert len(completions(server)) == 3
    [view] = cell_views(conn, created.run_id)
    assert (view.status, view.tries) == ("failed", 3)
    assert view.error is not None and view.error.startswith("invalid JSON")
    assert run_summary(conn, created.run_id).cut_off == ()


async def test_a_cut_off_reply_is_not_held_against_the_machine(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await cutting(fleet, "local", tokens=8000)
    project = make_project(conn, [spec("a", think=Think.LOW)], rows=4)
    created = create_run(conn, project, models=[MODEL])
    async with running_engine(data_dir) as worker:
        await until(lambda: run_summary(conn, created.run_id).status == "finished_with_errors")
        # Two failures in a row would rest the host; these are not its failures.
        assert (worker._failing, worker._avoid) == ({}, {})
