"""What the dispatcher (§10) and the API (§11) read, and that it stays cheap on
a large run. Synthetic data only."""

from __future__ import annotations

import random
import sqlite3

import pytest

from odt.contracts import ColumnSpec, Condition, RunSnapshot
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_reviews as reviews
from odt.db import repo_runs as runs
from odt.db import write

#: Column ``a`` and ``b`` need nothing, ``c`` needs ``a``, ``d`` needs ``a`` and
#: ``b`` (through its condition): every shape the §6 rule has.
SPECS = (
    ColumnSpec(name="a", prompt="?", context=()),
    ColumnSpec(name="b", prompt="?", context=()),
    ColumnSpec(name="c", prompt="?", context=("a",)),
    ColumnSpec(name="d", prompt="?", context=("a",), condition=Condition(field="b", op="==")),
)
DEPENDS = {0: (), 1: (), 2: (0,), 3: (0, 1)}


def build(conn: sqlite3.Connection, n_rows: int) -> tuple[str, list[str]]:
    """A running run over ``n_rows`` synthetic rows; ``(run_id, column_ids)``."""
    project = projects.create(conn, "synthetic")
    dataset = datasets.create_dataset(conn, project.id, "s.csv", ["notes"], n_rows, "0" * 64)
    datasets.insert_rows(conn, dataset.id, [{"notes": f"note {i}"} for i in range(n_rows)])
    versions = [
        columns.create_column(conn, project.id, spec.name, position, spec)
        for position, spec in enumerate(SPECS)
    ]
    run = runs.create_run(
        conn,
        project.id,
        dataset.id,
        1,
        RunSnapshot(
            columns=tuple((v.column_id, v.id, v.spec) for v in versions),
            context_columns=None,
            models=("synthetic",),
            machine_ids=("machine-1",),
        ),
    )
    cells.materialise(
        conn, run.id, [(i, v.column_id, v.id) for i in range(n_rows) for v in versions]
    )
    runs.set_status(conn, run.id, "running")
    return run.id, [v.column_id for v in versions]


def put(conn: sqlite3.Connection, cell_id: int, status: str) -> None:
    """Force a cell into a state (the transitions themselves are tested elsewhere)."""
    done = status == "done"
    conn.execute(
        "UPDATE cells SET status = ?, value = ?, machine_id = ?, machine_name = ?,"
        " served_model = ?, prompt_tokens = ?, completion_tokens = ?, elapsed_ms = ?"
        " WHERE id = ?",
        (
            status,
            "v" if done or status == "skipped" else None,
            *(("m", "n", "synthetic", 1, 1, 1) if done else (None,) * 6),
            cell_id,
        ),
    )


@pytest.mark.parametrize("seed", range(8))
def test_ready_and_blocked_agree_with_the_rule_for_random_states(conn, seed: int) -> None:
    rng = random.Random(seed)
    n_rows = 40
    run_id, _ = build(conn, n_rows)
    ids = [int(row[0]) for row in conn.execute("SELECT id FROM cells ORDER BY id")]
    status: dict[tuple[int, int], str] = {}
    edited: set[tuple[int, int]] = set()
    with write(conn):
        for index, cell_id in enumerate(ids):
            key = divmod(index, len(SPECS))  # (row, position)
            status[key] = rng.choice(["pending"] * 4 + ["done", "skipped", "failed", "leased"])
            put(conn, cell_id, status[key])
            if status[key] in ("failed", "pending") and rng.random() < 0.15:
                reviews.add_review(conn, cell_id, "edit", "human")
                edited.add(key)

    def satisfied(row: int, position: int) -> bool:
        return status[row, position] in ("done", "skipped") or (row, position) in edited

    pending = [key for key in sorted(status) if status[key] == "pending"]
    ready = [
        ids[row * len(SPECS) + position]
        for row, position in pending
        if all(satisfied(row, dep) for dep in DEPENDS[position])
    ]
    blocked = {
        ids[row * len(SPECS) + position]
        for row, position in pending
        if any(status[row, d] == "failed" and (row, d) not in edited for d in DEPENDS[position])
    }
    assert [cell.id for cell in cells.ready_pending_cells(conn, run_id)] == ready
    for limit in (0, 1, 3, 17, len(ids)):
        found = cells.ready_pending_cells(conn, run_id, limit=limit)
        assert [cell.id for cell in found] == ready[:limit]
    assert cells.blocked_pending_cell_ids(conn, run_id) == blocked
    assert {
        view.id for view in cells.cells_by_row_range(conn, run_id, 5, 24) if view.blocked
    } == {cell_id for cell_id in blocked if cell_id in ids[5 * len(SPECS) : 25 * len(SPECS)]}

    blocked_rows = sorted({ids.index(cell_id) // len(SPECS) for cell_id in blocked})
    assert cells.row_indices(conn, run_id, "blocked") == (len(blocked_rows), blocked_rows)
    failed_rows = sorted({row for (row, _), value in status.items() if value == "failed"})
    assert cells.row_indices(conn, run_id, "failed") == (len(failed_rows), failed_rows)
    assert cells.row_indices(conn, run_id, "failed", offset=2, limit=3) == (
        len(failed_rows),
        failed_rows[2:5],
    )


def test_one_rows_cells_are_looked_up_by_row_not_by_scanning_the_run(conn) -> None:
    """Without statistics SQLite chose a (run_id, status) index for the row
    lookup inside the ready query, which reads the whole run for every cell."""
    run_id, _ = build(conn, 20)
    put(conn, 1, "failed")
    seen: list[str] = []
    conn.set_trace_callback(seen.append)
    cells.ready_pending_cells(conn, run_id, limit=5)
    cells.blocked_pending_cell_ids(conn, run_id)
    conn.set_trace_callback(None)
    plans = [
        str(row[3])
        for sql in seen
        if "EXISTS (" in sql or "CROSS JOIN" in sql
        for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}")
        if str(row[3]).startswith(("SEARCH c ", "SEARCH d ", "SCAN c", "SCAN d"))
    ]
    assert plans
    for plan in plans:
        assert plan.startswith("SEARCH") and ("row_idx" in plan or "column_id" in plan), plan


def test_deleting_cells_finds_their_attempts_by_index(conn) -> None:
    """ON DELETE CASCADE searches attempts by cell_id for every deleted cell."""
    plan = conn.execute("EXPLAIN QUERY PLAN SELECT id FROM attempts WHERE cell_id = 1").fetchall()
    assert "attempts_cell_id" in str(plan[0][3])


def test_get_cell_view(conn) -> None:
    run_id, _ = build(conn, 2)
    ids = [int(row[0]) for row in conn.execute("SELECT id FROM cells ORDER BY id")]
    put(conn, ids[0], "failed")
    by_range = cells.cells_by_row_range(conn, run_id, 0, 0)
    assert [cells.get_cell_view(conn, view.id) for view in by_range] == by_range
    assert cells.get_cell_view(conn, ids[2]).blocked is True
    assert cells.get_cell_view(conn, 10_000) is None


def test_row_indices_all_and_flagged_and_needs_review(conn) -> None:
    run_id, _ = build(conn, 5)
    conn.execute("UPDATE cells SET flag = 'look' WHERE row_idx IN (1, 3)")
    assert cells.row_indices(conn, run_id) == (5, [0, 1, 2, 3, 4])
    assert cells.row_indices(conn, run_id, "all", offset=3, limit=10) == (5, [3, 4])
    assert cells.row_indices(conn, run_id, "flagged") == (2, [1, 3])
    assert cells.count_needs_review(conn, run_id) == 8
    first = conn.execute("SELECT MIN(id) FROM cells WHERE flag IS NOT NULL").fetchone()[0]
    reviews.add_review(conn, int(first), "accept")
    assert cells.count_needs_review(conn, run_id) == 7
    with pytest.raises(ValueError):
        cells.row_indices(conn, run_id, "nonsense")


def test_machine_activity_counts_leases_and_recent_answers(conn) -> None:
    run_id, _ = build(conn, 3)
    ids = [int(row[0]) for row in conn.execute("SELECT id FROM cells ORDER BY id")]
    answer = dict(value="v", served_model="s", prompt_tokens=1, completion_tokens=1, elapsed_ms=1)
    for cell_id in ids[:3]:
        cells.lease(conn, run_id, cell_id, machine_id="m1", machine_name="n", lease_seconds=60)
    cells.complete_cell(conn, ids[0], machine_id="m1", machine_name="n", **answer)
    cells.complete_cell(conn, ids[1], machine_id="m2", machine_name="n", **answer)
    cells.lease(conn, run_id, ids[3], lease_seconds=60)  # router: machine not yet known

    assert cells.machine_activity(conn, run_id) == [
        cells.MachineActivity(None, in_flight=1, done_in_window=0),
        cells.MachineActivity("m1", in_flight=1, done_in_window=1),
        cells.MachineActivity("m2", in_flight=0, done_in_window=1),
    ]
    reviews.add_review(conn, ids[0], "accept")  # reviewing is not progress
    conn.execute("UPDATE cells SET updated_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (ids[1],))
    assert [m.done_in_window for m in cells.machine_activity(conn, run_id)] == [0, 0]


def test_get_rows_from_an_offset(conn) -> None:
    run_id, _ = build(conn, 6)
    dataset_id = runs.get_run(conn, run_id).dataset_id
    assert datasets.get_rows(conn, dataset_id, offset=4, limit=1) == [(4, {"notes": "note 4"})]
    assert [idx for idx, _ in datasets.get_rows(conn, dataset_id, offset=4)] == [4, 5]
    assert datasets.get_rows(conn, dataset_id, offset=6) == []
