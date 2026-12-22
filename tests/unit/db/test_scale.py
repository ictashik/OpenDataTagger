"""Runs larger than SQLite's bound-variable limit.

Review finding on 4043356: the readiness queries bound one variable per row
and two per cell, so a run of 40,000 cells raised ``too many SQL variables``
in ``ready_pending_cells`` and could never be scheduled (SQLite's default is
32,766 variables; the reviewer's build failed at 16,383 cells). The queries
now size their IN lists by the number of output columns — not by the number
of rows or cells — and load only the cells the §6 rule actually needs.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from odt.contracts import ColumnSpec, RunSnapshot
from odt.db import open_db
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_runs as runs

N_CELLS = 40_000


def _run_with_cells(conn: sqlite3.Connection, n_columns: int) -> tuple[str, list[str]]:
    """A run with ``n_columns`` output columns and N_CELLS rows of cells,
    inserted raw for speed. Returns ``(run_id, column_ids in position order)``."""
    project = projects.create(conn, "synthetic")
    dataset = datasets.create_dataset(
        conn, project.id, "synthetic.csv", ["notes"], N_CELLS, "0" * 64
    )
    spec = ColumnSpec(name="a", prompt="Answer in one word.")
    snapshot_columns = []
    column_ids: list[str] = []
    for position in range(n_columns):
        version = columns.create_column(
            conn, project.id, f"col-{position}", position, spec
        )
        column_ids.append(version.column_id)
        snapshot_columns.append((version.column_id, version.id, version.spec))
    run = runs.create_run(
        conn,
        project.id,
        dataset.id,
        1,
        RunSnapshot(
            columns=tuple(snapshot_columns),
            context_columns=None,
            models=("synthetic",),
            machine_ids=("machine-1",),
        ),
    )
    conn.executemany(
        "INSERT INTO cells (run_id, row_idx, column_id, column_version_id,"
        " status, seq, updated_at) VALUES (?, ?, ?, ?, 'pending', 0,"
        " '2026-01-01T00:00:00')",
        [
            (run.id, row_idx, column_id, snapshot_columns[position][1])
            for row_idx in range(N_CELLS)
            for position, column_id in enumerate(column_ids)
        ],
    )
    return run.id, column_ids


def test_ready_pending_cells_scales_past_the_variable_limit(tmp_path: Path) -> None:
    db_path = tmp_path / "odt.sqlite3"
    connection = open_db(db_path)
    try:
        run_id, column_ids = _run_with_cells(connection, n_columns=1)
        # One dependency-free column: every pending cell is ready.
        ready = cells.ready_pending_cells(connection, run_id)
        assert len(ready) == N_CELLS
        assert all(cell.status == "pending" for cell in ready)
        assert cells.blocked_pending_cell_ids(connection, run_id) == set()
        assert len(cells.ready_pending_cells(connection, run_id, limit=100)) == 100
    finally:
        connection.close()


def test_dependency_queries_scale_past_the_variable_limit(tmp_path: Path) -> None:
    db_path = tmp_path / "odt.sqlite3"
    connection = open_db(db_path)
    try:
        # Two columns: b depends on a (null context = every earlier column).
        run_id, column_ids = _run_with_cells(connection, n_columns=2)
        ready = cells.ready_pending_cells(connection, run_id)
        # Only the first column's cells are ready: b's cells wait for a.
        assert len(ready) == N_CELLS
        assert {cell.column_id for cell in ready} == {column_ids[0]}
        assert cells.blocked_pending_cell_ids(connection, run_id) == set()

        # Completing the first 100 cells of column a readies their b cells.
        connection.execute(
            "UPDATE cells SET status = 'done', value = 'x', machine_id = 'machine-1',"
            " machine_name = 'synthetic-1', served_model = 'synthetic',"
            " prompt_tokens = 1, completion_tokens = 1, elapsed_ms = 1"
            " WHERE run_id = ? AND column_id = ? AND row_idx < 100",
            (run_id, column_ids[0]),
        )
        ready = cells.ready_pending_cells(connection, run_id)
        # a: rows 100.. are pending and ready; rows 0..99 are done, so they
        # left the ready set. b: exactly the 100 rows whose a cell is done.
        assert len([c for c in ready if c.column_id == column_ids[0]]) == N_CELLS - 100
        assert len([c for c in ready if c.column_id == column_ids[1]]) == 100
        assert cells.blocked_pending_cell_ids(connection, run_id) == set()
    finally:
        connection.close()
