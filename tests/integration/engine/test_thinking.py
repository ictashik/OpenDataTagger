"""Thinking text is kept per attempt when the call asked for it (DESIGN §27)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from engine_helpers import MODEL, Fleet, cell_views, finish, make_project, spec

from odt.contracts import Think
from odt.db import repo_attempts
from odt.engine import create_run
from odt.testing import FakeServer

REASONING = "synthetic reasoning about the note"


def thinker(text: str | None = REASONING) -> FakeServer:
    server = FakeServer(mode="ollama")
    server.context_length = 32_768  # room for a thinking call's 8000 output tokens
    server.thinking_text = text
    return server


async def attempts_of_one_cell(
    conn: sqlite3.Connection, data_dir: Path, think: Think
) -> list[repo_attempts.Attempt]:
    project = make_project(conn, [spec("mood", think=think)], rows=1)
    run = create_run(conn, project, models=[MODEL])
    await finish(data_dir, run.run_id)
    [cell] = cell_views(conn, run.run_id)
    return repo_attempts.list_for_cell(conn, cell.id)


async def test_a_thinking_column_keeps_the_reasoning_and_its_length(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("alpha", thinker("z" * 20_000))

    [attempt] = await attempts_of_one_cell(conn, data_dir, Think.LOW)

    assert attempt.outcome == "ok"
    assert attempt.thinking == "z" * 16_384
    assert attempt.thinking_chars == 20_000


async def test_with_thinking_off_nothing_is_kept_even_if_the_model_reasons(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("alpha", thinker())

    [attempt] = await attempts_of_one_cell(conn, data_dir, Think.OFF)

    assert attempt.outcome == "ok"
    assert attempt.thinking is None and attempt.thinking_chars is None


async def test_a_reply_without_reasoning_keeps_nothing(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("alpha", thinker(None))

    [attempt] = await attempts_of_one_cell(conn, data_dir, Think.HIGH)

    assert attempt.thinking is None and attempt.thinking_chars is None


async def test_i1_a_failed_cell_keeps_each_attempts_thinking_and_no_value(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = thinker()
    server.invalid_nth = 1
    await fleet.add("alpha", server)

    attempts = await attempts_of_one_cell(conn, data_dir, Think.MEDIUM)

    assert [a.outcome for a in attempts] == ["invalid"] * 3
    assert [a.thinking for a in attempts] == [REASONING] * 3
    row = conn.execute("SELECT status, value, explanation FROM cells").fetchone()
    assert tuple(row) == ("failed", None, None)
