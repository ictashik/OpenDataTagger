"""The §6 ready/blocked dependency rule, queryable from the repositories.

A pending cell is **ready** when every cell it depends on in the same row is
done, skipped, or has an ``edit`` review; **blocked** when one of them is
failed without an edit. A column depends on earlier output columns only (by
position): those in its resolved context (§7), plus ``condition.field``.
"""

from __future__ import annotations

import sqlite3

import pytest

from odt.contracts import ColumnSpec, Condition, RunSnapshot
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_reviews as reviews
from odt.db import repo_runs as runs


class Setup:
    """A project with N output columns (positions 0..N-1) and a run whose
    cells are materialised for rows 0..ROWS-1."""

    ROWS = 2

    def __init__(self, conn: sqlite3.Connection, specs: list[ColumnSpec]) -> None:
        self.conn = conn
        project = projects.create(conn, "synthetic")
        dataset = datasets.create_dataset(
            conn, project.id, "synthetic.csv", ["notes"], self.ROWS, "0" * 64
        )
        datasets.insert_rows(conn, dataset.id, [{"notes": "one"}, {"notes": "two"}])
        snapshot_columns = []
        self.column_ids: list[str] = []
        self.version_ids: list[str] = []
        for position, spec in enumerate(specs):
            version = columns.create_column(conn, project.id, spec.name, position, spec)
            self.column_ids.append(version.column_id)
            self.version_ids.append(version.id)
            snapshot_columns.append((version.column_id, version.id, version.spec))
        snapshot = RunSnapshot(
            columns=tuple(snapshot_columns),
            context_columns=None,
            models=("synthetic",),
            machine_ids=("machine-1",),
        )
        run = runs.create_run(conn, project.id, dataset.id, 1, snapshot)
        payload = [
            (row_idx, column_id, version_id)
            for row_idx in range(self.ROWS)
            for column_id, version_id in zip(self.column_ids, self.version_ids, strict=True)
        ]
        cells.materialise(conn, run.id, payload)
        self.run_id = run.id
        # cell ids grouped by row, columns in position order
        rows = conn.execute(
            "SELECT id, row_idx FROM cells WHERE run_id = ? ORDER BY row_idx, id", (run.id,)
        ).fetchall()
        self.cells_by_row: dict[int, list[int]] = {}
        for row_id, row_idx in rows:
            self.cells_by_row.setdefault(int(row_idx), []).append(int(row_id))

    def cell(self, row_idx: int, position: int) -> int:
        return self.cells_by_row[row_idx][position]

    def lease(self, row_idx: int, position: int) -> None:
        """§6: done and failed come from leased only, so complete/fail tests
        lease the cell first."""
        cells.lease(
            self.conn,
            self.run_id,
            self.cell(row_idx, position),
            machine_id="machine-1",
            machine_name="synthetic-1",
            lease_seconds=60.0,
        )


def ready_positions(setup: Setup, conn: sqlite3.Connection) -> dict[int, list[int]]:
    """{row_idx: [positions of the ready pending cells]} per row."""
    ready = cells.ready_pending_cells(conn, setup.run_id)
    positions: dict[int, list[int]] = {row_idx: [] for row_idx in range(Setup.ROWS)}
    for cell in ready:
        positions[cell.row_idx].append(setup.column_ids.index(cell.column_id))
    return positions


def spec(name: str, **kwargs) -> ColumnSpec:
    return ColumnSpec(name=name, prompt="Answer.", **kwargs)


def test_first_column_has_no_dependencies_so_its_cells_are_ready(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b")])
    assert ready_positions(setup, conn) == {0: [0], 1: [0]}


def test_null_context_depends_on_every_earlier_column(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b", context=None)])
    # Both pending: only the first column's cells are ready.
    assert ready_positions(setup, conn) == {0: [0], 1: [0]}
    # Done dependency satisfies.
    setup.lease(0, 0)
    cells.complete_cell(
        conn,
        setup.cell(0, 0),
        value="alpha",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )
    # Row 0's b is now ready; row 1 still waits for its own a.
    assert ready_positions(setup, conn) == {0: [1], 1: [0]}


def test_failed_dependency_blocks_until_edited(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b")])
    setup.lease(0, 0)
    cells.fail_cell(conn, setup.cell(0, 0), error="timeout")
    assert ready_positions(setup, conn) == {0: [], 1: [0]}
    assert cells.blocked_pending_cell_ids(conn, setup.run_id) == {setup.cell(0, 1)}

    # An edit review on the failed cell un-blocks it (§6).
    reviews.add_review(conn, setup.cell(0, 0), "edit", "human")
    assert ready_positions(setup, conn) == {0: [1], 1: [0]}
    assert cells.blocked_pending_cell_ids(conn, setup.run_id) == set()

    # A reject review does not: it is a failure without an edit.
    reviews.add_review(conn, setup.cell(0, 0), "reject")
    assert ready_positions(setup, conn) == {0: [], 1: [0]}
    assert cells.blocked_pending_cell_ids(conn, setup.run_id) == {setup.cell(0, 1)}


def test_skipped_dependency_satisfies(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b")])
    cells.mark_skipped(conn, setup.cell(0, 0), value="N/A")
    assert ready_positions(setup, conn) == {0: [1], 1: [0]}


def test_empty_context_means_no_dependencies(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b", context=())])
    setup.lease(0, 0)
    cells.fail_cell(conn, setup.cell(0, 0), error="timeout")
    # Row 0: a failed, b ignores it and is ready. Row 1: both pending and
    # dependency-free, so both are ready.
    assert ready_positions(setup, conn) == {0: [1], 1: [0, 1]}
    assert cells.blocked_pending_cell_ids(conn, setup.run_id) == set()


def test_context_naming_input_columns_adds_no_cell_dependencies(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b", context=("notes",))])
    # b's context names an input column, which has no cells: b waits for nothing.
    assert ready_positions(setup, conn) == {0: [0, 1], 1: [0, 1]}


def test_context_naming_an_earlier_output_column_creates_the_dependency(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b", context=("a",))])
    assert ready_positions(setup, conn) == {0: [0], 1: [0]}


def test_context_naming_only_unknown_columns_falls_back_to_the_null_rule(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b", context=("nowhere",))])
    # §7: a non-empty list that matches nothing behaves like null → all earlier.
    assert ready_positions(setup, conn) == {0: [0], 1: [0]}


def test_condition_field_names_an_earlier_column(conn: sqlite3.Connection):
    setup = Setup(
        conn,
        [spec("a"), spec("b", context=(), condition=Condition(field="a", op="is_empty"))],
    )
    assert ready_positions(setup, conn) == {0: [0], 1: [0]}
    setup.lease(0, 0)
    cells.fail_cell(conn, setup.cell(0, 0), error="timeout")
    assert cells.blocked_pending_cell_ids(conn, setup.run_id) == {setup.cell(0, 1)}


def test_condition_field_is_trimmed_before_matching_a_column(conn: sqlite3.Connection):
    """Review finding: a CSV-authored condition can carry whitespace around
    ``field``; ``" a "`` still names column a. (The canonical trim lives in
    odt.domain, which waits for PR #29.)"""
    setup = Setup(
        conn,
        [spec("a"), spec("b", context=(), condition=Condition(field=" a ", op="is_empty"))],
    )
    assert ready_positions(setup, conn) == {0: [0], 1: [0]}
    setup.lease(0, 0)
    cells.fail_cell(conn, setup.cell(0, 0), error="timeout")
    assert cells.blocked_pending_cell_ids(conn, setup.run_id) == {setup.cell(0, 1)}


def test_condition_field_naming_a_later_column_adds_no_dependency(conn: sqlite3.Connection):
    setup = Setup(
        conn,
        [
            spec("a", context=(), condition=Condition(field="b", op="is_empty")),
            spec("b", context=()),
        ],
    )
    # a's condition names b, which is later: §6 says a column depends on earlier
    # output columns only, so neither cell waits for anything.
    assert ready_positions(setup, conn) == {0: [0, 1], 1: [0, 1]}


def test_three_columns_chain_dependencies_by_position(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b"), spec("c")])
    assert ready_positions(setup, conn) == {0: [0], 1: [0]}
    setup.lease(0, 0)
    cells.complete_cell(
        conn,
        setup.cell(0, 0),
        value="alpha",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )
    assert ready_positions(setup, conn) == {0: [1], 1: [0]}
    setup.lease(0, 1)
    cells.fail_cell(conn, setup.cell(0, 1), error="timeout")
    assert cells.blocked_pending_cell_ids(conn, setup.run_id) == {setup.cell(0, 2)}


def test_cells_by_row_range_reports_blocked_for_pending_cells(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b")])
    setup.lease(0, 0)
    cells.fail_cell(conn, setup.cell(0, 0), error="timeout")
    views = cells.cells_by_row_range(conn, setup.run_id, 0, 0)
    by_position = {view.column_id: view for view in views}
    assert by_position[setup.column_ids[0]].status == "failed"
    assert by_position[setup.column_ids[0]].blocked is False  # blocked is for pending cells
    assert by_position[setup.column_ids[1]].blocked is True


def test_ready_pending_cells_limit_and_order(conn: sqlite3.Connection):
    setup = Setup(conn, [spec("a"), spec("b")])
    ready = cells.ready_pending_cells(conn, setup.run_id)
    assert [(cell.row_idx, cell.id) for cell in ready] == [
        (cell.row_idx, cell.id) for cell in sorted(ready, key=lambda c: (c.row_idx, c.id))
    ]
    assert len(cells.ready_pending_cells(conn, setup.run_id, limit=1)) == 1


def test_run_with_no_cells_has_nothing_ready(
    conn: sqlite3.Connection, project_id: str, dataset_id: str
):
    run = runs.create_run(
        conn,
        project_id,
        dataset_id,
        7,
        RunSnapshot(columns=(), context_columns=None, models=(), machine_ids=()),
    )
    assert cells.ready_pending_cells(conn, run.id) == []
    assert cells.blocked_pending_cell_ids(conn, run.id) == set()
    with pytest.raises(KeyError):
        cells.ready_pending_cells(conn, "no-such-run")
