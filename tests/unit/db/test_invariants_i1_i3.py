"""Invariants I1 and I3, enforced by the CHECK constraints of 0001_init.sql.

DESIGN §5: "The CHECK constraints enforce I1 and I3 in the database itself. Do
not weaken them." These tests prove the constraints bite: bad writes raise
``sqlite3.IntegrityError`` and nothing is stored.
"""

from __future__ import annotations

import sqlite3

import pytest

from odt.db import repo_cells as cells

_INSERT = (
    "INSERT INTO cells (run_id, row_idx, column_id, column_version_id, status,"
    " value, machine_id, machine_name, served_model, prompt_tokens, completion_tokens,"
    " elapsed_ms, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def _raw_cell(conn: sqlite3.Connection, run_id: str, **overrides: object) -> None:
    """One raw cells insert; every column defaults to the cheapest valid shape
    for ``overrides['status']`` unless overridden."""
    status = str(overrides.get("status", "pending"))
    done = status == "done"
    params = (
        run_id,
        overrides.get("row_idx", 0),
        overrides.get("column_id", "col-1"),
        overrides.get("column_version_id", "ver-1"),
        status,
        overrides.get("value", "some value" if done else None),
        overrides.get("machine_id", "machine-1" if done else None),
        overrides.get("machine_name", "synthetic-1" if done else None),
        overrides.get("served_model", "synthetic" if done else None),
        overrides.get("prompt_tokens", 10 if done else None),
        overrides.get("completion_tokens", 2 if done else None),
        overrides.get("elapsed_ms", 5 if done else None),
        overrides.get("updated_at", "2026-01-01T00:00:00"),
    )
    conn.execute(_INSERT, params)


@pytest.fixture
def bare_run(conn: sqlite3.Connection, project_id: str, dataset_id: str) -> str:
    from odt.contracts import RunSnapshot
    from odt.db import repo_runs as runs

    run = runs.create_run(
        conn,
        project_id,
        dataset_id,
        1,
        RunSnapshot(columns=(), context_columns=None, models=(), machine_ids=()),
    )
    return run.id


# --- I1: a failure is never stored as a value ---------------------------------


@pytest.mark.parametrize("status", ["pending", "failed", "cancelled", "leased"])
def test_i1_value_on_a_non_answered_status_is_rejected(
    conn: sqlite3.Connection, bare_run: str, status: str
):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        _raw_cell(conn, bare_run, status=status, value="not allowed")
    assert cells.status_counts(conn, bare_run) == {}


def test_i1_fail_cell_is_refused_on_a_cell_that_is_not_leased(
    conn: sqlite3.Connection, run_id: str
):
    """§6: failed comes from ``leased`` only. A done cell keeps its answer —
    failing it is refused (and a failed cell never stores a value)."""
    rows = conn.execute("SELECT id FROM cells WHERE run_id = ?", (run_id,)).fetchall()
    cell_id = int(rows[0][0])
    cells.lease(
        conn,
        run_id,
        cell_id,
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.complete_cell(
        conn,
        cell_id,
        value="alpha",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )
    assert cells.fail_cell(conn, cell_id, error="timeout") is None
    done = cells.get_cell(conn, cell_id)
    assert done.status == "done"
    assert done.value == "alpha"


def test_i1_bad_status_is_rejected(conn: sqlite3.Connection, bare_run: str):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        _raw_cell(conn, bare_run, status="exploded")


def test_i1_bad_attempt_outcome_and_review_action_are_rejected(conn: sqlite3.Connection):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        conn.execute(
            "INSERT INTO attempts (cell_id, host_id, served_by, model, started_at, outcome)"
            " VALUES (1, 'host-1', NULL, 'synthetic', 't', 'vibes')"
        )
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        conn.execute(
            "INSERT INTO reviews (cell_id, action, value, created_at)"
            " VALUES (1, 'approve', NULL, 't')"
        )


# --- I3: every answered cell records machine, model, tokens and time -------------


@pytest.mark.parametrize(
    "missing",
    [
        "machine_id",
        "machine_name",
        "served_model",
        "prompt_tokens",
        "completion_tokens",
        "elapsed_ms",
    ],
)
def test_i3_done_without_full_provenance_is_rejected(
    conn: sqlite3.Connection, bare_run: str, missing: str
):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        _raw_cell(conn, bare_run, status="done", **{missing: None})
    assert cells.status_counts(conn, bare_run) == {}


def test_i3_done_with_full_provenance_round_trips(conn: sqlite3.Connection, bare_run: str):
    _raw_cell(conn, bare_run, status="done")
    counts = cells.status_counts(conn, bare_run)
    assert counts == {"done": 1}


def test_i3_complete_cell_records_every_provenance_field(conn: sqlite3.Connection, run_id: str):
    rows = conn.execute("SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
    cell_id = int(rows[0][0])
    cells.lease(
        conn,
        run_id,
        cell_id,
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    done = cells.complete_cell(
        conn,
        cell_id,
        value="alpha",
        explanation="because",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
        tries=1,
    )
    assert done.status == "done"
    assert done.value == "alpha"
    assert done.explanation == "because"
    assert done.machine_id == "machine-1"
    assert done.machine_name == "synthetic-1"
    assert done.served_model == "synthetic"
    assert done.prompt_tokens == 10
    assert done.completion_tokens == 2
    assert done.elapsed_ms == 5
    assert done.tries == 1
    assert done.error is None
