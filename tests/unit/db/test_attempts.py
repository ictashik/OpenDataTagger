"""Attempts repository: record, list, outcome counts; the CHECK constraint."""

from __future__ import annotations

import sqlite3

import pytest

from odt.contracts import Outcome
from odt.db import repo_attempts as attempts
from odt.db import repo_cells as cells


@pytest.fixture
def cell_id(conn: sqlite3.Connection, run_id: str) -> int:
    rows = conn.execute("SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
    return int(rows[0][0])


def test_record_and_list_attempts(conn: sqlite3.Connection, cell_id: int):
    first = attempts.record_attempt(
        conn,
        cell_id=cell_id,
        host_id="host-1",
        served_by="synthetic-1",
        model="synthetic",
        started_at="2026-01-01T00:00:00",
        outcome=Outcome.OK,
        elapsed_ms=5,
        prompt_tokens=10,
        completion_tokens=2,
    )
    attempts.record_attempt(
        conn,
        cell_id=cell_id,
        host_id="host-1",
        model="synthetic",
        started_at="2026-01-01T00:00:01",
        outcome=Outcome.INVALID,
        error="not JSON",
    )
    logged = attempts.list_for_cell(conn, cell_id)
    assert [attempt.id for attempt in logged] == [first.id, first.id + 1]
    assert logged[0].outcome == "ok"
    assert logged[0].served_by == "synthetic-1"
    assert logged[0].elapsed_ms == 5
    assert logged[1].outcome == "invalid"
    assert logged[1].error == "not JSON"
    assert logged[1].served_by is None
    assert attempts.get_attempt(conn, first.id) == first


def test_bad_outcome_raises(conn: sqlite3.Connection, cell_id: int):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        attempts.record_attempt(
            conn,
            cell_id=cell_id,
            host_id="host-1",
            model="synthetic",
            started_at="2026-01-01T00:00:00",
            outcome="whatever",
        )
    assert attempts.list_for_cell(conn, cell_id) == []


def test_count_outcomes_per_run(conn: sqlite3.Connection, run_id: str):
    rows = conn.execute("SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
    cell_ids = [int(row[0]) for row in rows]
    for cell_id in cell_ids:
        attempts.record_attempt(
            conn,
            cell_id=cell_id,
            host_id="host-1",
            model="synthetic",
            started_at="2026-01-01T00:00:00",
            outcome=Outcome.OK,
        )
    attempts.record_attempt(
        conn,
        cell_id=cell_ids[0],
        host_id="host-1",
        model="synthetic",
        started_at="2026-01-01T00:00:01",
        outcome=Outcome.TIMEOUT,
    )
    assert attempts.count_outcomes(conn, run_id) == {"ok": 3, "timeout": 1}


def test_attempts_cascade_with_their_cell(conn: sqlite3.Connection, run_id: str):
    rows = conn.execute("SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
    cell_id = int(rows[0][0])
    attempts.record_attempt(
        conn,
        cell_id=cell_id,
        host_id="host-1",
        model="synthetic",
        started_at="2026-01-01T00:00:00",
        outcome=Outcome.OK,
    )
    cells.rerun_cell(conn, cell_id)  # keeps attempts: a re-run never erases history
    assert len(attempts.list_for_cell(conn, cell_id)) == 1
    conn.execute("DELETE FROM cells WHERE id = ?", (cell_id,))
    assert attempts.list_for_cell(conn, cell_id) == []
