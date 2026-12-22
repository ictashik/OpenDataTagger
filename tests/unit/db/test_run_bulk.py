"""Whole-run lifecycle operations for T15: stop, resume, retry-failed.

Review finding: T15 will need stop, resume and retry-failed for a whole run —
the db layer offers them here, as bulk operations: one transaction per
operation, not one per cell. Every cell write still carries its own fresh seq
(§10), so the change feed pages without losing cells.
"""

from __future__ import annotations

import sqlite3
import time

import pytest

from odt.contracts import ColumnSpec, RunSnapshot
from odt.db import repo_attempts as attempts
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_counters as counters
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_reviews as reviews
from odt.db import repo_runs as runs


class Setup:
    """A run with ``n_rows`` rows and one output column, cells pending."""

    def __init__(self, conn: sqlite3.Connection, n_rows: int = 5) -> None:
        self.conn = conn
        project = projects.create(conn, "synthetic")
        dataset = datasets.create_dataset(
            conn, project.id, "synthetic.csv", ["notes"], n_rows, "0" * 64
        )
        spec = ColumnSpec(name="a", prompt="Answer in one word.")
        version = columns.create_column(conn, project.id, "a", 0, spec)
        run = runs.create_run(
            conn,
            project.id,
            dataset.id,
            1,
            RunSnapshot(
                columns=((version.column_id, version.id, version.spec),),
                context_columns=None,
                models=("synthetic",),
                machine_ids=("machine-1",),
            ),
        )
        cells.materialise(
            conn, run.id, [(idx, version.column_id, version.id) for idx in range(n_rows)]
        )
        rows = conn.execute(
            "SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run.id,)
        ).fetchall()
        self.run_id = run.id
        self.cell_ids = [int(row[0]) for row in rows]

    def lease(self, cell_id: int) -> None:
        cells.lease(
            self.conn,
            self.run_id,
            cell_id,
            machine_id="machine-1",
            machine_name="synthetic-1",
            lease_seconds=60.0,
        )

    def complete(self, cell_id: int) -> None:
        self.lease(cell_id)
        done = cells.complete_cell(
            self.conn,
            cell_id,
            value="alpha",
            machine_id="machine-1",
            machine_name="synthetic-1",
            served_model="synthetic",
            prompt_tokens=10,
            completion_tokens=2,
            elapsed_ms=5,
        )
        assert done is not None

    def fail(self, cell_id: int) -> None:
        self.lease(cell_id)
        failed = cells.fail_cell(self.conn, cell_id, error="timeout", tries=3)
        assert failed is not None

    def seqs(self, cell_ids: list[int]) -> list[int]:
        return [cells.get_cell(self.conn, cell_id).seq for cell_id in cell_ids]


@pytest.fixture
def setup(conn: sqlite3.Connection) -> Setup:
    return Setup(conn)


def test_stop_run_cancels_open_cells_in_one_transaction(setup: Setup) -> None:
    # One cell done, one leased, three pending.
    setup.complete(setup.cell_ids[0])
    setup.lease(setup.cell_ids[1])

    stopped = runs.stop_run(setup.conn, setup.run_id)
    assert stopped is not None
    assert stopped.status == "stopped"
    assert cells.status_counts(setup.conn, setup.run_id) == {"done": 1, "cancelled": 4}

    # The done cell is untouched; the cancelled ones carry their own seqs (§10).
    assert cells.get_cell(setup.conn, setup.cell_ids[0]).status == "done"
    seqs = setup.seqs(setup.cell_ids[1:])
    assert len(set(seqs)) == len(seqs)

    # An unknown run: None, nothing cancelled.
    assert runs.stop_run(setup.conn, "no-such-run") is None


def test_resume_run_returns_cancelled_cells_to_pending(setup: Setup) -> None:
    setup.complete(setup.cell_ids[0])
    runs.stop_run(setup.conn, setup.run_id)
    assert cells.status_counts(setup.conn, setup.run_id) == {"done": 1, "cancelled": 4}

    resumed = runs.resume_run(setup.conn, setup.run_id)
    assert resumed is not None
    assert resumed.status == "running"
    assert resumed.wait_reason is None
    assert cells.status_counts(setup.conn, setup.run_id) == {"done": 1, "pending": 4}

    # Every requeued cell carries its own seq.
    seqs = setup.seqs(setup.cell_ids[1:])
    assert len(set(seqs)) == len(seqs)


def test_retry_failed_run_requeues_failed_cells(setup: Setup) -> None:
    # Two cells failed at 3 tries, with a review and an attempt each.
    for cell_id in setup.cell_ids[:2]:
        setup.fail(cell_id)
        reviews.add_review(setup.conn, cell_id, "accept")
        attempts.record_attempt(
            setup.conn,
            cell_id=cell_id,
            host_id="host-1",
            served_by="synthetic-1",
            model="synthetic",
            started_at="2026-01-01T00:00:00",
            outcome="timeout",
        )
    runs.set_status(setup.conn, setup.run_id, "finished_with_errors")

    retried = runs.retry_failed_run(setup.conn, setup.run_id)
    assert retried is not None
    assert retried.status == "running"
    assert retried.wait_reason is None
    assert retried.finished_at is None
    assert cells.status_counts(setup.conn, setup.run_id) == {"pending": 5}

    # tries reset, value and error cleared, reviews deleted, attempts kept.
    for cell_id in setup.cell_ids[:2]:
        cell = cells.get_cell(setup.conn, cell_id)
        assert cell.status == "pending"
        assert cell.tries == 0
        assert cell.value is None
        assert cell.error is None
        assert reviews.list_for_cell(setup.conn, cell_id) == []
        assert len(attempts.list_for_cell(setup.conn, cell_id)) == 1

    # Every cell write carries its own seq; the counter never goes backwards.
    seqs = setup.seqs(setup.cell_ids)
    assert len(set(seqs)) == len(seqs)
    assert counters.current_value(setup.conn, counters.CELL_SEQ) >= max(seqs)


def test_stop_then_retry_failed_finishes_the_lifecycle(setup: Setup) -> None:
    """§6: stopped → running (resume); finished_with_errors → running (retry
    failed). The two bulk paths compose with set_status as the engine needs."""
    setup.fail(setup.cell_ids[0])
    setup.complete(setup.cell_ids[1])
    runs.stop_run(setup.conn, setup.run_id)
    # A failed cell is not open work: stop cancels pending and leased only.
    assert cells.status_counts(setup.conn, setup.run_id) == {
        "done": 1,
        "failed": 1,
        "cancelled": 3,
    }
    runs.retry_failed_run(setup.conn, setup.run_id)
    # The cancelled cells stay cancelled: retry-failed only requeues failed
    # ones. Resume is the path back for cancelled cells.
    assert cells.status_counts(setup.conn, setup.run_id) == {"done": 1, "pending": 1, "cancelled": 3}
    resumed = runs.resume_run(setup.conn, setup.run_id)
    assert resumed is not None and resumed.status == "running"
    assert cells.status_counts(setup.conn, setup.run_id) == {"done": 1, "pending": 4}


def test_bulk_operations_scale_to_a_whole_run(conn: sqlite3.Connection) -> None:
    """The operations are bulk: a 40,000-cell run stops and resumes in one
    transaction each, without touching the variable limit."""
    setup = Setup(conn, n_rows=40_000)
    started = time.perf_counter()
    runs.stop_run(conn, setup.run_id)
    stop_seconds = time.perf_counter() - started
    assert cells.status_counts(conn, setup.run_id) == {"cancelled": 40_000}

    started = time.perf_counter()
    runs.resume_run(conn, setup.run_id)
    resume_seconds = time.perf_counter() - started
    assert cells.status_counts(conn, setup.run_id) == {"pending": 40_000}

    print(f"TIMING stop 40,000 cells: {stop_seconds:.3f} s")
    print(f"TIMING resume 40,000 cells: {resume_seconds:.3f} s")
    assert stop_seconds < 30.0
    assert resume_seconds < 30.0
