"""Invariant I6: a process restart loses no finished work and fakes none."""

from __future__ import annotations

from pathlib import Path

from odt.contracts import ColumnSpec, RunSnapshot
from odt.db import connect, open_db
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_counters as counters
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_reviews as reviews
from odt.db import repo_runs as runs


def _build_mid_run(db_path: Path) -> tuple[str, list[int], int]:
    """Open the database, do half a run, and close it — mid-run."""
    connection = open_db(db_path)
    try:
        project = projects.create(connection, "synthetic")
        dataset = datasets.create_dataset(
            connection, project.id, "synthetic.csv", ["notes"], 3, "0" * 64
        )
        datasets.insert_rows(
            connection, dataset.id, [{"notes": "one"}, {"notes": "two"}, {"notes": "three"}]
        )
        spec = ColumnSpec(name="a", prompt="Answer in one word.")
        version = columns.create_column(connection, project.id, "a", 0, spec)
        run = runs.create_run(
            connection,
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
            connection, run.id, [(idx, version.column_id, version.id) for idx in range(3)]
        )
        rows = connection.execute(
            "SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run.id,)
        ).fetchall()
        cell_ids = [int(row[0]) for row in rows]
        # Two answers recorded, one lease held, one review made, one attempt logged.
        # §6: done comes from leased, so the engine leases before it records.
        for cell_id in cell_ids[:2]:
            leased = cells.lease(
                connection,
                run.id,
                cell_id,
                machine_id="machine-1",
                machine_name="synthetic-1",
                lease_seconds=60.0,
            )
            assert leased is not None and leased.status == "leased"
        cells.complete_cell(
            connection,
            cell_ids[0],
            value="alpha",
            machine_id="machine-1",
            machine_name="synthetic-1",
            served_model="synthetic",
            prompt_tokens=10,
            completion_tokens=2,
            elapsed_ms=5,
        )
        cells.complete_cell(
            connection,
            cell_ids[1],
            value="beta",
            machine_id="machine-1",
            machine_name="synthetic-1",
            served_model="synthetic",
            prompt_tokens=10,
            completion_tokens=2,
            elapsed_ms=6,
        )
        leased = cells.lease(
            connection,
            run.id,
            cell_ids[2],
            machine_id="machine-1",
            machine_name="synthetic-1",
            lease_seconds=60.0,
        )
        assert leased is not None and leased.status == "leased"
        reviews.add_review(connection, cell_ids[0], "edit", "edited-alpha")
        connection.execute(
            "INSERT INTO attempts (cell_id, host_id, served_by, model, started_at, elapsed_ms, outcome)"
            " VALUES (?, 'host-1', 'synthetic-1', 'synthetic', 't', 5, 'ok')",
            (cell_ids[0],),
        )
        seq_before = counters.current_value(connection, counters.CELL_SEQ)
        return run.id, cell_ids, seq_before
    finally:
        connection.close()  # the process dies here: the lease is orphaned


def test_i6_reopen_after_close_keeps_everything_and_releases_leases(tmp_path: Path) -> None:
    db_path = tmp_path / "odt.sqlite3"
    run_id, cell_ids, seq_before = _build_mid_run(db_path)

    connection = connect(db_path)  # a fresh process: no migration needed, but open_db is idempotent
    try:
        # Everything committed before the close is kept.
        assert cells.status_counts(connection, run_id) == {"done": 2, "leased": 1}
        done_cells = [cells.get_cell(connection, cell_id) for cell_id in cell_ids[:2]]
        assert [cell.value for cell in done_cells] == ["alpha", "beta"]
        assert all(cell.machine_name == "synthetic-1" for cell in done_cells)
        attempts = connection.execute(
            "SELECT COUNT(*) FROM attempts WHERE cell_id = ?", (cell_ids[0],)
        ).fetchone()
        assert int(attempts[0]) == 1
        assert [review.action for review in reviews.list_for_cell(connection, cell_ids[0])] == [
            "edit"
        ]
        # The effective value follows the review, not cells.value (§5).
        assert cells.effective_value(connection, cell_ids[0]) == "edited-alpha"
        # seq continued from the counter, not restarted in Python.
        assert counters.current_value(connection, counters.CELL_SEQ) >= seq_before

        # The orphaned lease is released: every leased cell returns to pending.
        assert cells.release_all_leases(connection, run_id) == 1
        reopened = cells.get_cell(connection, cell_ids[2])
        assert reopened.status == "pending"
        assert reopened.lease_expires_at is None
        assert counters.current_value(connection, counters.CELL_SEQ) > seq_before
    finally:
        connection.close()


def test_i6_reopen_with_open_db_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "odt.sqlite3"
    first = open_db(db_path)
    first.close()
    second = open_db(db_path)  # must not re-apply or fail
    try:
        row = second.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()
        assert int(row[0]) == 2  # 0001_init and 0002_reviews_cell_id, each once
    finally:
        second.close()
