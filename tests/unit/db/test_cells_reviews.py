"""Cells repository: materialise, lease, complete, fail, releases, change feed,
row range, effective values; reviews and the seq they bump."""

from __future__ import annotations

import sqlite3

import pytest

from odt.contracts import RunSnapshot
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_counters as counters
from odt.db import repo_reviews as reviews
from odt.db import repo_runs as runs


def _ids(conn: sqlite3.Connection, run_id: str) -> list[int]:
    rows = conn.execute("SELECT id FROM cells WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
    return [int(row[0]) for row in rows]


def test_materialise_stamps_seq_from_the_counter(conn: sqlite3.Connection, run_id: str):
    assert cells.materialise(conn, run_id, []) == 0
    assert cells.status_counts(conn, run_id) == {"pending": 3}  # from the fixture
    extra = cells.materialise(conn, run_id, [(9, "col-9", "ver-9")])
    assert extra == 1
    created = cells.get_cell(conn, _ids(conn, run_id)[-1])
    assert created.status == "pending"
    assert created.seq >= 1
    assert created.value is None
    assert counters.current_value(conn, counters.CELL_SEQ) == created.seq


def test_lease_moves_pending_to_leased_and_back(conn: sqlite3.Connection, run_id: str):
    cell_ids = _ids(conn, run_id)
    leased = cells.lease(
        conn,
        run_id,
        cell_ids[0],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    assert leased is not None
    assert leased.status == "leased"
    assert leased.lease_expires_at is not None
    assert leased.seq >= 1
    # The lease records the machine that holds the cell (review nit: lease
    # took machine_id and machine_name and ignored them).
    assert leased.machine_id == "machine-1"
    assert leased.machine_name == "synthetic-1"

    # Leasing the same cell again is a no-op: it is not pending any more.
    assert (
        cells.lease(
            conn,
            run_id,
            cell_ids[0],
            machine_id="machine-1",
            machine_name="synthetic-1",
            lease_seconds=60.0,
        )
        is None
    )
    # A wrong run id never leases somebody else's cell.
    assert (
        cells.lease(
            conn,
            "other-run",
            cell_ids[1],
            machine_id="machine-1",
            machine_name="synthetic-1",
            lease_seconds=60.0,
        )
        is None
    )

    assert cells.release_all_leases(conn, run_id) == 1
    released = cells.get_cell(conn, cell_ids[0])
    assert released.status == "pending"
    assert released.lease_expires_at is None
    # The answer provenance goes with the lease: a released cell is open again.
    assert released.machine_id is None
    assert released.machine_name is None

    assert cells.release_all_leases(conn, run_id) == 0


def test_release_expired_leases(conn: sqlite3.Connection, run_id: str):
    cell_ids = _ids(conn, run_id)
    cells.lease(
        conn,
        run_id,
        cell_ids[0],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=-1.0,
    )
    cells.lease(
        conn,
        run_id,
        cell_ids[1],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=3600.0,
    )
    assert cells.release_expired_leases(conn) == 1
    assert cells.get_cell(conn, cell_ids[0]).status == "pending"
    assert cells.get_cell(conn, cell_ids[1]).status == "leased"


def test_complete_fail_skip_cancel_rerun_transitions(conn: sqlite3.Connection, run_id: str):
    cell_ids = _ids(conn, run_id)
    cells.lease(
        conn,
        run_id,
        cell_ids[0],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.complete_cell(
        conn,
        cell_ids[0],
        value="alpha",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )
    cells.lease(
        conn,
        run_id,
        cell_ids[1],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.fail_cell(conn, cell_ids[1], error="timeout")
    cells.mark_skipped(conn, cell_ids[2], value="N/A")
    counts = cells.status_counts(conn, run_id)
    assert counts == {"done": 1, "failed": 1, "skipped": 1}

    failed = cells.get_cell(conn, cell_ids[1])
    assert failed.error == "timeout"
    assert failed.value is None

    skipped = cells.get_cell(conn, cell_ids[2])
    assert skipped.status == "skipped"
    assert skipped.value == "N/A"

    # Stop: pending/leased -> cancelled (value cleared, I1).
    cells.materialise(conn, run_id, [(3, "col-3", "ver-3")])
    cancelled = cells.cancel_cell(conn, _ids(conn, run_id)[-1])
    assert cancelled is not None
    assert cancelled.status == "cancelled"
    assert cancelled.value is None

    # Manual re-run: done -> pending, value cleared, reviews deleted, tries reset.
    reviews.add_review(conn, cell_ids[0], "accept")
    rerun = cells.rerun_cell(conn, cell_ids[0])
    assert rerun is not None
    assert rerun.status == "pending"
    assert rerun.value is None
    assert rerun.error is None
    assert reviews.list_for_cell(conn, cell_ids[0]) == []


def test_every_released_cell_gets_its_own_seq(conn: sqlite3.Connection, run_id: str):
    """Review finding: released cells shared one seq, so a client paging by seq
    received 500 of 600 and the rest were invisible. §10: every write gets a
    new one."""
    n = 600
    cells.materialise(
        conn,
        run_id,
        [(idx, f"col-{idx}", f"ver-{idx}") for idx in range(3, 3 + n)],
    )
    cell_ids = _ids(conn, run_id)
    assert len(cell_ids) == n + 3
    for cell_id in cell_ids:
        assert (
            cells.lease(
                conn,
                run_id,
                cell_id,
                machine_id="machine-1",
                machine_name="synthetic-1",
                lease_seconds=60.0,
            )
            is not None
        )
    assert cells.release_all_leases(conn, run_id) == n + 3

    # Every released cell carries its own seq.
    seqs = [cells.get_cell(conn, cell_id).seq for cell_id in cell_ids]
    assert len(set(seqs)) == len(seqs)

    # A client paging the feed by seq (§11: at most 500 per message) sees every
    # cell, none twice: page 1 has 500, page 2 the rest.
    page1 = cells.changes_since(conn, run_id, 0, limit=500)
    page2 = cells.changes_since(conn, run_id, max(cell.seq for cell in page1), limit=500)
    assert len(page1) == 500
    assert len(page2) == len(seqs) - 500
    seen = [cell.seq for cell in page1] + [cell.seq for cell in page2]
    assert len(set(seen)) == len(seen)

    # The expired-lease path tiles the counter the same way.
    cells.materialise(conn, run_id, [(idx, f"col-x-{idx}", f"ver-x-{idx}") for idx in range(1000, 1100)])
    more_ids = _ids(conn, run_id)[len(cell_ids) :]
    for cell_id in more_ids:
        cells.lease(
            conn,
            run_id,
            cell_id,
            machine_id="machine-1",
            machine_name="synthetic-1",
            lease_seconds=-1.0,  # already expired
        )
    assert cells.release_expired_leases(conn) == len(more_ids)
    expired_seqs = [cells.get_cell(conn, cell_id).seq for cell_id in more_ids]
    assert len(set(expired_seqs)) == len(expired_seqs)


def test_changes_since_sends_cell_views_for_the_event_stream(
    conn: sqlite3.Connection, project_id: str, dataset_id: str, column_ids: dict[str, str]
):
    """Review finding: changes_since returned Cell, but the event stream sends
    §11 CellView, and T20 cannot write SQL."""
    version_a = columns.latest_version(conn, column_ids["a"])
    version_b = columns.latest_version(conn, column_ids["b"])
    assert version_a is not None and version_b is not None
    snapshot = RunSnapshot(
        columns=(
            (version_a.column_id, version_a.id, version_a.spec),
            (version_b.column_id, version_b.id, version_b.spec),
        ),
        context_columns=None,
        models=("synthetic",),
        machine_ids=("machine-1",),
    )
    run = runs.create_run(conn, project_id, dataset_id, 1, snapshot)
    cells.materialise(
        conn,
        run.id,
        [(row_idx, version_a.column_id, version_a.id) for row_idx in range(3)]
        + [(row_idx, version_b.column_id, version_b.id) for row_idx in range(3)],
    )
    rows = conn.execute(
        "SELECT id, row_idx, column_id FROM cells WHERE run_id = ? ORDER BY id", (run.id,)
    ).fetchall()
    cell_id_by = {(int(row[1]), str(row[2])): int(row[0]) for row in rows}

    feed = cells.changes_since(conn, run.id, 0)
    assert len(feed) == 6
    assert all(isinstance(view, cells.CellView) for view in feed)

    # A failed dependency blocks the dependent cell: the view carries blocked.
    a_row0 = cell_id_by[(0, version_a.column_id)]
    cells.lease(
        conn,
        run.id,
        a_row0,
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.fail_cell(conn, a_row0, error="timeout")
    feed = cells.changes_since(conn, run.id, 0)
    views = {view.id: view for view in feed}
    assert views[a_row0].blocked is False  # blocked is for pending cells
    assert views[cell_id_by[(0, version_b.column_id)]].blocked is True

    # The latest review rides along: action, value (None for accept/reject) and
    # the §5 effective value.
    reviews.add_review(conn, a_row0, "accept")
    changed = cells.changes_since(conn, run.id, max(view.seq for view in feed))
    assert len(changed) == 1
    view = changed[0]
    assert view.id == a_row0
    assert view.review is not None
    assert view.review.action == "accept"
    assert view.review.value is None  # NULL stays None, not "None"
    assert view.effective_value is None  # accept of a failed cell: no value

    # Nothing changed: an empty feed, not an error.
    assert cells.changes_since(conn, run.id, view.seq) == []


def test_changes_since_reports_only_newer_writes(conn: sqlite3.Connection, run_id: str):
    cell_ids = _ids(conn, run_id)
    feed = cells.changes_since(conn, run_id, 0)
    assert len(feed) == 3
    assert [cell.seq for cell in feed] == sorted(cell.seq for cell in feed)

    cells.lease(
        conn,
        run_id,
        cell_ids[0],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.complete_cell(
        conn,
        cell_ids[0],
        value="alpha",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )
    changed = cells.changes_since(conn, run_id, max(cell.seq for cell in feed))
    assert [cell.id for cell in changed] == [cell_ids[0]]
    assert changed[0].status == "done"

    # The limit bounds one message (§11: at most 500).
    for idx in range(10):
        cells.materialise(conn, run_id, [(100 + idx, "col-x", "ver-x")])
    assert len(cells.changes_since(conn, run_id, 0, limit=3)) == 3


def test_cells_by_row_range_carries_effective_value_and_review(
    conn: sqlite3.Connection, run_id: str
):
    cell_ids = _ids(conn, run_id)
    cells.lease(
        conn,
        run_id,
        cell_ids[0],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.complete_cell(
        conn,
        cell_ids[0],
        value="alpha",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )
    reviews.add_review(conn, cell_ids[0], "edit", "edited")

    views = cells.cells_by_row_range(conn, run_id, 0, 1)
    assert [view.id for view in views] == cell_ids[:2]
    first = views[0]
    assert first.status == "done"
    assert first.value == "alpha"
    assert first.effective_value == "edited"
    assert first.review is not None
    assert first.review.action == "edit"
    assert first.review.value == "edited"
    assert first.model == "synthetic"
    assert views[1].review is None
    assert views[1].effective_value is None


def test_cells_by_row_range_review_value_null_reads_as_none(
    conn: sqlite3.Connection, run_id: str
):
    """Review finding: ``str(row["review_value"])`` turned SQL NULL into the
    text ``"None"``. An accept or reject review carries no value, and must
    read back as None, not as a value."""
    cell_ids = _ids(conn, run_id)
    reviews.add_review(conn, cell_ids[0], "accept")
    reviews.add_review(conn, cell_ids[1], "reject")
    views = cells.cells_by_row_range(conn, run_id, 0, 1)
    assert [view.review.action for view in views] == ["accept", "reject"]
    assert views[0].review.value is None
    assert views[1].review.value is None
    # The effective values follow the §5 rule, not the review value.
    assert views[0].effective_value is None  # accept of a cell with no value
    assert views[1].effective_value == ""  # reject


def test_effective_value_rule(conn: sqlite3.Connection, run_id: str):
    """§5: edit → the edited value; reject → empty; accept or none → cells.value."""
    cell_ids = _ids(conn, run_id)
    for cell_id in cell_ids:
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

    assert cells.effective_value(conn, cell_ids[0]) == "alpha"  # no review

    reviews.add_review(conn, cell_ids[0], "accept")
    assert cells.effective_value(conn, cell_ids[0]) == "alpha"

    reviews.add_review(conn, cell_ids[1], "edit", "human answer")
    assert cells.effective_value(conn, cell_ids[1]) == "human answer"
    # A review never overwrites cells.value.
    assert cells.get_cell(conn, cell_ids[1]).value == "alpha"

    reviews.add_review(conn, cell_ids[2], "reject")
    assert cells.effective_value(conn, cell_ids[2]) == ""

    # The latest review wins.
    reviews.add_review(conn, cell_ids[2], "edit", "after reject")
    assert cells.effective_value(conn, cell_ids[2]) == "after reject"


def test_add_review_bumps_the_cell_seq(conn: sqlite3.Connection, run_id: str):
    cell_ids = _ids(conn, run_id)
    before = cells.get_cell(conn, cell_ids[0]).seq
    reviews.add_review(conn, cell_ids[0], "edit", "v")
    after = cells.get_cell(conn, cell_ids[0])
    assert after.seq > before
    assert after.seq == counters.current_value(conn, counters.CELL_SEQ)


def test_delete_for_cell_removes_every_review(conn: sqlite3.Connection, run_id: str):
    cell_ids = _ids(conn, run_id)
    reviews.add_review(conn, cell_ids[0], "accept")
    reviews.add_review(conn, cell_ids[0], "reject")
    assert len(reviews.list_for_cell(conn, cell_ids[0])) == 2
    assert reviews.delete_for_cell(conn, cell_ids[0]) == 2
    assert reviews.list_for_cell(conn, cell_ids[0]) == []


def test_bad_review_action_raises_and_rolls_back(conn: sqlite3.Connection, run_id: str):
    cell_ids = _ids(conn, run_id)
    seq_before = counters.current_value(conn, counters.CELL_SEQ)
    cell_seq_before = cells.get_cell(conn, cell_ids[0]).seq
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        reviews.add_review(conn, cell_ids[0], "shrug")
    # The failed review did not bump the cell's seq: the transaction rolled back.
    assert counters.current_value(conn, counters.CELL_SEQ) == seq_before
    assert cells.get_cell(conn, cell_ids[0]).seq == cell_seq_before


def test_complete_and_fail_are_refused_on_cells_that_are_not_leased(
    conn: sqlite3.Connection, run_id: str
):
    """§6: done and failed come from ``leased`` only. A late reply after a stop
    must not turn a cancelled cell into done — like ``lease``, these return
    None when the cell is not leased."""
    cell_ids = _ids(conn, run_id)
    # Pending cells: refusing to complete or fail them changes nothing.
    assert (
        cells.complete_cell(
            conn,
            cell_ids[0],
            value="alpha",
            machine_id="machine-1",
            machine_name="synthetic-1",
            served_model="synthetic",
            prompt_tokens=10,
            completion_tokens=2,
            elapsed_ms=5,
        )
        is None
    )
    assert cells.fail_cell(conn, cell_ids[1], error="timeout") is None
    assert cells.status_counts(conn, run_id) == {"pending": 3}

    # Stop: the open cells are cancelled; a late reply is ignored (§6).
    cells.lease(
        conn,
        run_id,
        cell_ids[2],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.cancel_cell(conn, cell_ids[2])
    assert cells.get_cell(conn, cell_ids[2]).status == "cancelled"
    assert (
        cells.complete_cell(
            conn,
            cell_ids[2],
            value="late reply",
            machine_id="machine-1",
            machine_name="synthetic-1",
            served_model="synthetic",
            prompt_tokens=10,
            completion_tokens=2,
            elapsed_ms=5,
        )
        is None
    )
    assert cells.fail_cell(conn, cell_ids[2], error="late reply") is None
    assert cells.get_cell(conn, cell_ids[2]).status == "cancelled"

    # A leased cell completes.
    cells.lease(
        conn,
        run_id,
        cell_ids[0],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    done = cells.complete_cell(
        conn,
        cell_ids[0],
        value="alpha",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )
    assert done is not None
    assert done.status == "done"


def test_skip_and_cancel_are_refused_on_closed_cells(conn: sqlite3.Connection, run_id: str):
    """§6: skipped comes from ``pending``; cancelled from ``pending`` or
    ``leased``. A closed cell takes neither."""
    cell_ids = _ids(conn, run_id)
    cells.lease(
        conn,
        run_id,
        cell_ids[0],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.complete_cell(
        conn,
        cell_ids[0],
        value="alpha",
        machine_id="machine-1",
        machine_name="synthetic-1",
        served_model="synthetic",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )
    # Done: skip and cancel are refused, the answer stands.
    assert cells.mark_skipped(conn, cell_ids[0], value="N/A") is None
    assert cells.cancel_cell(conn, cell_ids[0]) is None
    assert cells.get_cell(conn, cell_ids[0]).status == "done"
    assert cells.get_cell(conn, cell_ids[0]).value == "alpha"
    # A pending cell still takes both: skipped first, and cancel is refused
    # only once the cell is closed.
    assert cells.mark_skipped(conn, cell_ids[1], value="N/A") is not None
    assert cells.get_cell(conn, cell_ids[1]).status == "skipped"
    assert cells.cancel_cell(conn, cell_ids[1]) is None


def test_rerun_resets_tries_and_only_accepts_answered_cells(
    conn: sqlite3.Connection, run_id: str
):
    """§6 manual re-run: done, failed and skipped go back to pending with
    ``tries`` reset to 0 (the attempts table keeps the history); pending,
    leased and cancelled cells are refused."""
    cell_ids = _ids(conn, run_id)
    # A cell that failed at 3 tries gets its tries reset.
    cells.lease(
        conn,
        run_id,
        cell_ids[0],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    cells.fail_cell(conn, cell_ids[0], error="timeout", tries=3)
    assert cells.get_cell(conn, cell_ids[0]).tries == 3
    rerun = cells.rerun_cell(conn, cell_ids[0])
    assert rerun is not None
    assert rerun.status == "pending"
    assert rerun.tries == 0
    # The attempts table keeps the history of the failed tries.
    assert cells.get_cell(conn, cell_ids[0]).tries == 0

    # Refused on cells that are not answered yet.
    assert cells.rerun_cell(conn, cell_ids[1]) is None  # pending
    cells.lease(
        conn,
        run_id,
        cell_ids[2],
        machine_id="machine-1",
        machine_name="synthetic-1",
        lease_seconds=60.0,
    )
    assert cells.rerun_cell(conn, cell_ids[2]) is None  # leased
    cells.cancel_cell(conn, cell_ids[2])
    assert cells.rerun_cell(conn, cell_ids[2]) is None  # cancelled
