"""Cells repository: materialise, lease, complete, fail, releases, change feed.

Every write here is one ``BEGIN IMMEDIATE`` transaction and every cell write
stamps a fresh ``seq`` taken from the ``counters`` table inside that
transaction (DESIGN §5) — never computed in Python. The CHECK constraints of
0001_init.sql enforce I1 (a value exists only on done/skipped) and I3 (done
carries machine, model, tokens and time) in the database itself.

The §6 "ready/blocked" dependency rule is queryable from this module
(``ready_pending_cells``, ``blocked_pending_cell_ids``, and the ``blocked``
flag of ``cells_by_row_range``): a pending cell is **ready** when every cell
it depends on in the same row is done, skipped, or has an ``edit`` review, and
**blocked** when one of them is failed without an edit. A cell depends on
earlier output columns of the same row by position: those in its resolved
context (§7), plus ``condition.field`` when that names an earlier output column.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from dataclasses import dataclass

from odt.contracts import ColumnSpec
from odt.db._common import now
from odt.db.connection import write
from odt.db.repo_counters import CELL_SEQ, next_value

#: Cell statuses, in the §6 state machine's order.
STATUSES = ("pending", "leased", "done", "skipped", "failed", "cancelled")


@dataclass(frozen=True)
class Cell:
    id: int
    run_id: str
    row_idx: int
    column_id: str
    column_version_id: str
    status: str
    value: str | None
    explanation: str | None
    tries: int
    machine_id: str | None
    machine_name: str | None
    served_model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    elapsed_ms: int | None
    error: str | None
    lease_expires_at: float | None
    flag: str | None
    seq: int
    updated_at: str


@dataclass(frozen=True)
class CellReview:
    """The latest review of a cell, as ``CellView.review`` of DESIGN §11."""

    action: str
    value: str | None


@dataclass(frozen=True)
class CellView:
    """One grid cell as the API shows it (DESIGN §11 CellView)."""

    id: int
    row_idx: int
    column_id: str
    status: str
    blocked: bool
    value: str | None
    effective_value: str | None
    explanation: str | None
    machine: str | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    elapsed_ms: int | None
    tries: int
    error: str | None
    seq: int
    flag: str | None
    review: CellReview | None


_COLUMNS = (
    "c.id, c.run_id, c.row_idx, c.column_id, c.column_version_id, c.status,"
    " c.value, c.explanation, c.tries, c.machine_id, c.machine_name, c.served_model,"
    " c.prompt_tokens, c.completion_tokens, c.elapsed_ms, c.error, c.lease_expires_at,"
    " c.flag, c.seq, c.updated_at"
)


def _cell_from_row(row: sqlite3.Row) -> Cell:
    return Cell(
        id=int(row["id"]),
        run_id=str(row["run_id"]),
        row_idx=int(row["row_idx"]),
        column_id=str(row["column_id"]),
        column_version_id=str(row["column_version_id"]),
        status=str(row["status"]),
        value=str(row["value"]) if row["value"] is not None else None,
        explanation=str(row["explanation"]) if row["explanation"] is not None else None,
        tries=int(row["tries"]),
        machine_id=str(row["machine_id"]) if row["machine_id"] is not None else None,
        machine_name=str(row["machine_name"]) if row["machine_name"] is not None else None,
        served_model=str(row["served_model"]) if row["served_model"] is not None else None,
        prompt_tokens=int(row["prompt_tokens"]) if row["prompt_tokens"] is not None else None,
        completion_tokens=(
            int(row["completion_tokens"]) if row["completion_tokens"] is not None else None
        ),
        elapsed_ms=int(row["elapsed_ms"]) if row["elapsed_ms"] is not None else None,
        error=str(row["error"]) if row["error"] is not None else None,
        lease_expires_at=(
            float(row["lease_expires_at"]) if row["lease_expires_at"] is not None else None
        ),
        flag=str(row["flag"]) if row["flag"] is not None else None,
        seq=int(row["seq"]),
        updated_at=str(row["updated_at"]),
    )


# --- writes -----------------------------------------------------------------


def materialise(
    conn: sqlite3.Connection, run_id: str, cells: Sequence[tuple[int, str, str]]
) -> int:
    """Bulk-insert ``pending`` cells for a run: ``(row_idx, column_id,
    column_version_id)`` triples, in order.

    One transaction; the global ``cell_seq`` counter is bumped once by the
    number of cells and each cell takes the next value (base + 1, base + 2, …),
    so the change feed stays ordered. Returns how many cells were inserted.
    """
    if not cells:
        return 0
    stamp = now()
    with write(conn):
        top = next_value(conn, CELL_SEQ, len(cells))
        base = top - len(cells)
        payload = [
            (
                run_id,
                row_idx,
                column_id,
                column_version_id,
                base + offset + 1,
                stamp,
            )
            for offset, (row_idx, column_id, column_version_id) in enumerate(cells)
        ]
        conn.executemany(
            "INSERT INTO cells (run_id, row_idx, column_id, column_version_id, status,"
            " seq, updated_at) VALUES (?, ?, ?, ?, 'pending', ?, ?)",
            payload,
        )
    return len(payload)


def lease(
    conn: sqlite3.Connection,
    run_id: str,
    cell_id: int,
    *,
    machine_id: str,
    machine_name: str,
    lease_seconds: float,
) -> Cell | None:
    """Atomically move one ``pending`` cell to ``leased``.

    The cell records the machine that holds it (``machine_id``,
    ``machine_name``): the fields exist for in-flight visibility, and a release
    or re-run clears them again when the cell goes back to an open state.

    Returns None when the cell is not pending in this run (another worker took
    it, or it was cancelled) — the conditional UPDATE is the arbiter, so two
    processes can never lease the same cell.
    """
    expires_at = time.time() + lease_seconds
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        cur = conn.execute(
            "UPDATE cells SET status = 'leased', machine_id = ?, machine_name = ?,"
            " lease_expires_at = ?, seq = ?, updated_at = ?"
            " WHERE id = ? AND run_id = ? AND status = 'pending'",
            (machine_id, machine_name, expires_at, seq, now(), cell_id, run_id),
        )
        if cur.rowcount == 0:
            return None
    return get_cell(conn, cell_id)


def complete_cell(
    conn: sqlite3.Connection,
    cell_id: int,
    *,
    value: str,
    machine_id: str,
    machine_name: str,
    served_model: str,
    prompt_tokens: int,
    completion_tokens: int,
    elapsed_ms: int,
    explanation: str | None = None,
    tries: int | None = None,
) -> Cell | None:
    """Move a ``leased`` cell to ``done`` with full provenance (I3).

    Only a ``leased`` cell is accepted (§6: done comes from leased): a late
    reply after a stop must not turn a cancelled cell into done. Like
    ``lease``, this returns None when the cell is not leased, and the
    conditional UPDATE is the arbiter between processes.

    The CHECK constraint of 0001_init.sql rejects the write when any provenance
    field is missing, so a failure can never be stored as a value (I1): the
    transaction rolls back with ``sqlite3.IntegrityError``.
    """
    stamp = now()
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        if tries is None:
            cur = conn.execute(
                "UPDATE cells SET status = 'done', value = ?, explanation = ?,"
                " machine_id = ?, machine_name = ?, served_model = ?,"
                " prompt_tokens = ?, completion_tokens = ?, elapsed_ms = ?,"
                " error = NULL, lease_expires_at = NULL, seq = ?, updated_at = ?"
                " WHERE id = ? AND status = 'leased'",
                (
                    value,
                    explanation,
                    machine_id,
                    machine_name,
                    served_model,
                    prompt_tokens,
                    completion_tokens,
                    elapsed_ms,
                    seq,
                    stamp,
                    cell_id,
                ),
            )
        else:
            cur = conn.execute(
                "UPDATE cells SET status = 'done', value = ?, explanation = ?,"
                " machine_id = ?, machine_name = ?, served_model = ?,"
                " prompt_tokens = ?, completion_tokens = ?, elapsed_ms = ?, tries = ?,"
                " error = NULL, lease_expires_at = NULL, seq = ?, updated_at = ?"
                " WHERE id = ? AND status = 'leased'",
                (
                    value,
                    explanation,
                    machine_id,
                    machine_name,
                    served_model,
                    prompt_tokens,
                    completion_tokens,
                    elapsed_ms,
                    tries,
                    seq,
                    stamp,
                    cell_id,
                ),
            )
        if cur.rowcount == 0:
            return None
    return get_cell(conn, cell_id)


def fail_cell(
    conn: sqlite3.Connection, cell_id: int, *, error: str, tries: int | None = None
) -> Cell | None:
    """Move a ``leased`` cell to ``failed``: the error is kept, the value
    cleared (I1). Only a leased cell is accepted (§6: failed comes from
    leased); otherwise None, as ``lease`` does."""
    stamp = now()
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        if tries is None:
            cur = conn.execute(
                "UPDATE cells SET status = 'failed', value = NULL, error = ?,"
                " lease_expires_at = NULL, seq = ?, updated_at = ?"
                " WHERE id = ? AND status = 'leased'",
                (error, seq, stamp, cell_id),
            )
        else:
            cur = conn.execute(
                "UPDATE cells SET status = 'failed', value = NULL, error = ?, tries = ?,"
                " lease_expires_at = NULL, seq = ?, updated_at = ?"
                " WHERE id = ? AND status = 'leased'",
                (error, tries, seq, stamp, cell_id),
            )
        if cur.rowcount == 0:
            return None
    return get_cell(conn, cell_id)


def mark_skipped(conn: sqlite3.Connection, cell_id: int, *, value: str) -> Cell | None:
    """Move a ``pending`` cell to ``skipped`` (condition false): value is the
    column's default ("N/A" if unset — the caller decides, §6). Only a pending
    cell is accepted (§6: skipped comes from pending); otherwise None."""
    stamp = now()
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        cur = conn.execute(
            "UPDATE cells SET status = 'skipped', value = ?, error = NULL,"
            " lease_expires_at = NULL, seq = ?, updated_at = ?"
            " WHERE id = ? AND status = 'pending'",
            (value, seq, stamp, cell_id),
        )
        if cur.rowcount == 0:
            return None
    return get_cell(conn, cell_id)


def cancel_cell(conn: sqlite3.Connection, cell_id: int) -> Cell | None:
    """Move a cell to ``cancelled`` (run stop): value cleared, I1, and the
    answer provenance cleared (the cell is open again until resumed). Only a
    ``pending`` or ``leased`` cell is accepted (§6: stop cancels open work);
    otherwise None."""
    stamp = now()
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        cur = conn.execute(
            "UPDATE cells SET status = 'cancelled', value = NULL,"
            " machine_id = NULL, machine_name = NULL, served_model = NULL,"
            " lease_expires_at = NULL, seq = ?, updated_at = ?"
            " WHERE id = ? AND status IN ('pending', 'leased')",
            (seq, stamp, cell_id),
        )
        if cur.rowcount == 0:
            return None
    return get_cell(conn, cell_id)


def rerun_cell(conn: sqlite3.Connection, cell_id: int) -> Cell | None:
    """Manual re-run (§6): done/failed/skipped → pending, value cleared, the
    answer provenance cleared, ``tries`` reset to 0 (the attempts table keeps
    the history), the cell's reviews deleted (§5). A cell that is not done,
    failed or skipped is refused: None, as ``lease`` does."""
    stamp = now()
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        cur = conn.execute(
            "UPDATE cells SET status = 'pending', value = NULL, explanation = NULL,"
            " error = NULL, tries = 0, machine_id = NULL, machine_name = NULL,"
            " served_model = NULL, lease_expires_at = NULL, seq = ?, updated_at = ?"
            " WHERE id = ? AND status IN ('done', 'failed', 'skipped')",
            (seq, stamp, cell_id),
        )
        if cur.rowcount == 0:
            return None
        conn.execute("DELETE FROM reviews WHERE cell_id = ?", (cell_id,))
    return get_cell(conn, cell_id)


def cancel_open_cells(conn: sqlite3.Connection, run_id: str) -> int:
    """Whole-run stop, cell side (§6): every ``pending`` or ``leased`` cell of
    the run becomes ``cancelled`` — value cleared (I1), answer provenance
    cleared. One transaction for the whole run, not one per cell; every cell
    gets its own fresh ``seq`` (§10), in id order. Returns how many cells were
    cancelled."""
    stamp = now()
    with write(conn):
        rows = conn.execute(
            "SELECT id FROM cells WHERE run_id = ? AND status IN ('pending', 'leased')"
            " ORDER BY id",
            (run_id,),
        ).fetchall()
        count = len(rows)
        if count:
            top = next_value(conn, CELL_SEQ, count)
            base = top - count
            conn.executemany(
                "UPDATE cells SET status = 'cancelled', value = NULL,"
                " machine_id = NULL, machine_name = NULL, served_model = NULL,"
                " lease_expires_at = NULL, seq = ?, updated_at = ? WHERE id = ?",
                [
                    (base + offset + 1, stamp, int(row[0]))
                    for offset, row in enumerate(rows)
                ],
            )
        return count


def resume_cancelled_cells(conn: sqlite3.Connection, run_id: str) -> int:
    """Whole-run resume, cell side (§6: cancelled ──resume──▶ pending): every
    ``cancelled`` cell of the run returns to ``pending``. One transaction for
    the whole run, not one per cell; every cell gets its own fresh ``seq``
    (§10), in id order. Returns how many cells were requeued."""
    stamp = now()
    with write(conn):
        rows = conn.execute(
            "SELECT id FROM cells WHERE run_id = ? AND status = 'cancelled' ORDER BY id",
            (run_id,),
        ).fetchall()
        count = len(rows)
        if count:
            top = next_value(conn, CELL_SEQ, count)
            base = top - count
            conn.executemany(
                "UPDATE cells SET status = 'pending', value = NULL, error = NULL,"
                " machine_id = NULL, machine_name = NULL, served_model = NULL,"
                " lease_expires_at = NULL, seq = ?, updated_at = ? WHERE id = ?",
                [
                    (base + offset + 1, stamp, int(row[0]))
                    for offset, row in enumerate(rows)
                ],
            )
        return count


def retry_failed_cells(conn: sqlite3.Connection, run_id: str) -> int:
    """Whole-run retry-failed, cell side (§6: failed ──manual retry──▶
    pending): every ``failed`` cell of the run returns to ``pending`` with
    value and error cleared, ``tries`` reset to 0 and the cell's reviews
    deleted (§5) — the attempts table keeps the history. One transaction for
    the whole run, not one per cell; every cell gets its own fresh ``seq``
    (§10), in id order. Returns how many cells were requeued."""
    stamp = now()
    with write(conn):
        rows = conn.execute(
            "SELECT id FROM cells WHERE run_id = ? AND status = 'failed' ORDER BY id",
            (run_id,),
        ).fetchall()
        count = len(rows)
        if count:
            # The reviews go first, while the cells still read as failed.
            conn.execute(
                "DELETE FROM reviews WHERE cell_id IN"
                " (SELECT id FROM cells WHERE run_id = ? AND status = 'failed')",
                (run_id,),
            )
            top = next_value(conn, CELL_SEQ, count)
            base = top - count
            conn.executemany(
                "UPDATE cells SET status = 'pending', value = NULL, error = NULL,"
                " explanation = NULL, tries = 0, machine_id = NULL,"
                " machine_name = NULL, served_model = NULL,"
                " lease_expires_at = NULL, seq = ?, updated_at = ? WHERE id = ?",
                [
                    (base + offset + 1, stamp, int(row[0]))
                    for offset, row in enumerate(rows)
                ],
            )
        return count


def release_all_leases(conn: sqlite3.Connection, run_id: str | None = None) -> int:
    """Every ``leased`` cell returns to ``pending`` (DESIGN §10 start-up, and
    the I6 reopen path). Returns how many cells were released. §10: every write
    gets a new ``seq`` — each released cell carries its own, in id order, so a
    client paging the change feed by ``seq`` sees every one of them (when they
    shared one seq, 600 released cells yielded 500 pages)."""
    stamp = now()
    with write(conn):
        sql = "SELECT id FROM cells WHERE status = 'leased'"
        params: list[object] = []
        if run_id is not None:
            sql += " AND run_id = ?"
            params.append(run_id)
        sql += " ORDER BY id"
        rows = conn.execute(sql, params).fetchall()
        count = len(rows)
        if count:
            top = next_value(conn, CELL_SEQ, count)
            base = top - count
            conn.executemany(
                "UPDATE cells SET status = 'pending',"
                " machine_id = NULL, machine_name = NULL, served_model = NULL,"
                " lease_expires_at = NULL, seq = ?, updated_at = ? WHERE id = ?",
                [
                    (base + offset + 1, stamp, int(row[0]))
                    for offset, row in enumerate(rows)
                ],
            )
        return count


def release_expired_leases(conn: sqlite3.Connection) -> int:
    """Released cells whose lease has run out (``lease_expires_at`` in the
    past); a dead worker's work returns to ``pending``. Every released cell
    carries its own fresh ``seq`` (§10), in id order."""
    stamp = now()
    with write(conn):
        rows = conn.execute(
            "SELECT id FROM cells WHERE status = 'leased' AND lease_expires_at IS NOT NULL"
            " AND lease_expires_at <= ? ORDER BY id",
            (time.time(),),
        ).fetchall()
        count = len(rows)
        if count:
            top = next_value(conn, CELL_SEQ, count)
            base = top - count
            conn.executemany(
                "UPDATE cells SET status = 'pending',"
                " machine_id = NULL, machine_name = NULL, served_model = NULL,"
                " lease_expires_at = NULL, seq = ?, updated_at = ? WHERE id = ?",
                [
                    (base + offset + 1, stamp, int(row[0]))
                    for offset, row in enumerate(rows)
                ],
            )
        return count


# --- reads --------------------------------------------------------------------


def get_cell(conn: sqlite3.Connection, cell_id: int) -> Cell:
    row = conn.execute(f"SELECT {_COLUMNS} FROM cells c WHERE c.id = ?", (cell_id,)).fetchone()
    if row is None:
        raise KeyError(f"no cell with id {cell_id}")
    return _cell_from_row(row)


def changes_since(
    conn: sqlite3.Connection, run_id: str, since_seq: int, limit: int = 500
) -> list[CellView]:
    """Cells whose ``seq`` is greater than ``since_seq``, oldest first (§11
    change feed; at most ``limit`` per message). Returns §11 ``CellView``s —
    the event stream sends those, and T20 cannot write SQL — each with the
    latest review, the §5 effective value and the §6 ``blocked`` flag."""
    rows = conn.execute(
        f"SELECT {_COLUMNS}, r.action AS review_action, r.value AS review_value"
        " FROM cells c LEFT JOIN reviews r ON r.id = ("
        " SELECT MAX(id) FROM reviews WHERE cell_id = c.id)"
        " WHERE c.run_id = ? AND c.seq > ?"
        " ORDER BY c.seq, c.id LIMIT ?",
        (run_id, since_seq, limit),
    ).fetchall()
    if not rows:
        return []
    cells = [_cell_from_row(row) for row in rows]
    # blocked is computed for the feed's pending cells from their dependencies'
    # state anywhere in the run (§6), never stored.
    blocked: set[int] = set()
    deps_by_column, _ = _run_dependency_context(conn, run_id)
    for column_id in sorted({cell.column_id for cell in cells}):
        deps = deps_by_column.get(column_id)
        if deps:
            blocked.update(_blocked_ids_of_column(conn, run_id, column_id, deps))
    return [_cell_view(row, cell, blocked) for row, cell in zip(rows, cells, strict=True)]


def status_counts(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    """``{status: count}`` for a run; statuses with no cells are absent."""
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM cells WHERE run_id = ? GROUP BY status", (run_id,)
    ).fetchall()
    return {str(row[0]): int(row[1]) for row in rows}


def cells_by_row_range(
    conn: sqlite3.Connection, run_id: str, row_from: int, row_to: int
) -> list[CellView]:
    """Cells of the rows ``row_from..row_to`` (inclusive) as §11 CellViews:
    effective value (§5), latest review, and the computed §6 ``blocked`` flag
    for pending cells."""
    rows = conn.execute(
        f"SELECT {_COLUMNS}, r.action AS review_action, r.value AS review_value"
        " FROM cells c LEFT JOIN reviews r ON r.id = ("
        " SELECT MAX(id) FROM reviews WHERE cell_id = c.id)"
        " WHERE c.run_id = ? AND c.row_idx BETWEEN ? AND ?"
        " ORDER BY c.row_idx, c.id",
        (run_id, row_from, row_to),
    ).fetchall()
    cells = [_cell_from_row(row) for row in rows]
    blocked: set[int] = set()
    if cells:
        deps_by_column, _ = _run_dependency_context(conn, run_id)
        for column_id, deps in deps_by_column.items():
            blocked.update(
                _blocked_ids_of_column(conn, run_id, column_id, deps, row_from, row_to)
            )
    return [_cell_view(row, cell, blocked) for row, cell in zip(rows, cells, strict=True)]


def _cell_view(row: sqlite3.Row, cell: Cell, blocked: set[int]) -> CellView:
    """One joined row (a cell plus its latest review, or nothing) as the §11
    CellView the API and the event stream send."""
    review = (
        CellReview(
            action=str(row["review_action"]),
            # A NULL review value (accept, reject) stays None: str(None)
            # would turn it into the text "None" (review finding).
            value=str(row["review_value"]) if row["review_value"] is not None else None,
        )
        if row["review_action"] is not None
        else None
    )
    return CellView(
        id=cell.id,
        row_idx=cell.row_idx,
        column_id=cell.column_id,
        status=cell.status,
        blocked=cell.id in blocked,
        value=cell.value,
        effective_value=_effective_value(cell.value, review),
        explanation=cell.explanation,
        machine=cell.machine_name,
        model=cell.served_model,
        prompt_tokens=cell.prompt_tokens,
        completion_tokens=cell.completion_tokens,
        elapsed_ms=cell.elapsed_ms,
        tries=cell.tries,
        error=cell.error,
        seq=cell.seq,
        flag=cell.flag,
        review=review,
    )


def effective_value(conn: sqlite3.Connection, cell_id: int) -> str | None:
    """The §5 rule for one cell: ``edit`` → the edited value; ``reject`` →
    empty; ``accept`` or no review → ``cells.value``."""
    cell = get_cell(conn, cell_id)
    review = latest_review_action_value(conn, cell_id)
    return _effective_value(cell.value, review)


def latest_review_action_value(conn: sqlite3.Connection, cell_id: int) -> CellReview | None:
    row = conn.execute(
        "SELECT action, value FROM reviews WHERE cell_id = ? ORDER BY id DESC LIMIT 1",
        (cell_id,),
    ).fetchone()
    if row is None:
        return None
    return CellReview(action=str(row[0]), value=str(row[1]) if row[1] is not None else None)


def _effective_value(value: str | None, review: CellReview | None) -> str | None:
    if review is None:
        return value
    if review.action == "edit":
        return review.value
    if review.action == "reject":
        return ""
    return value


# --- the §6 ready/blocked dependency rule ---------------------------------------


def _dependency_column_ids(
    snapshot_columns: dict[str, tuple[int, ColumnSpec]], input_names: set[str]
) -> dict[str, set[str]]:
    """Map column_id → the set of column_ids it depends on (§6).

    A column depends on earlier output columns only (by position): those in its
    resolved context (§7), plus ``condition.field`` when that names an earlier
    output column.
    """
    by_position = sorted(snapshot_columns.items(), key=lambda item: item[1][0])
    earlier: list[tuple[str, str]] = []  # (column_id, name) of earlier output columns
    result: dict[str, set[str]] = {}
    for column_id, (_position, spec) in by_position:
        deps: set[str] = set()
        names = _resolved_context_names(spec, earlier, input_names)
        for earlier_id, earlier_name in earlier:
            if earlier_name in names:
                deps.add(earlier_id)
        condition = spec.condition
        if condition is not None:
            # A CSV-authored condition can carry whitespace around the field
            # name; the comparison trims. (Canonical validation lives in
            # odt.domain, which waits for PR #29.)
            field = condition.field.strip()
            for earlier_id, earlier_name in earlier:
                if earlier_name == field:
                    deps.add(earlier_id)
        result[column_id] = deps
        earlier.append((column_id, spec.name))
    return result


def _resolved_context_names(
    spec: ColumnSpec, earlier: list[tuple[str, str]], input_names: set[str]
) -> set[str]:
    """The resolved context names of one ColumnSpec (§7), as names that can
    have cells: earlier output columns, plus any input columns it names."""
    context = spec.context
    earlier_names = [name for _, name in earlier]
    if context is None:
        return set(earlier_names)
    if len(context) == 0:
        return set()
    matched = {name for name in context if name in input_names or name in earlier_names}
    if not matched:
        return set(earlier_names)  # a non-empty list that matches nothing: the null rule
    return matched


def _run_dependency_context(
    conn: sqlite3.Connection, run_id: str
) -> tuple[dict[str, set[str]], set[str]]:
    """``(dependency_column_ids, input_column_names)`` for a run, from its
    frozen snapshot (I2) and its dataset's input columns."""
    from odt.db.repo_datasets import get_dataset
    from odt.db.repo_runs import get_run

    run = get_run(conn, run_id)
    if run is None:
        raise KeyError(f"no run with id {run_id}")
    dataset = get_dataset(conn, run.dataset_id)
    input_names = set(dataset.columns) if dataset is not None else set()
    snapshot_columns: dict[str, tuple[int, ColumnSpec]] = {}
    for position, (column_id, _version_id, spec) in enumerate(run.snapshot.columns):
        snapshot_columns[column_id] = (position, spec)
    return _dependency_column_ids(snapshot_columns, input_names), input_names


#: SQL: the latest review of dependency cell ``d`` is an ``edit`` — a human
#: answered a cell whose machine output failed or is still open. Migration
#: 0002 indexes ``reviews(cell_id)`` so this lookup stays O(log n) per cell.
_LATEST_REVIEW_IS_EDIT = (
    "EXISTS (SELECT 1 FROM reviews r WHERE r.cell_id = d.id AND r.action = 'edit'"
    " AND r.id = (SELECT MAX(id) FROM reviews r2 WHERE r2.cell_id = d.id))"
)

#: SQL: dependency cell ``d`` satisfies the §6 rule — done, skipped, or has an
#: ``edit`` review.
_DEPENDENCY_SATISFIED = f"(d.status IN ('done', 'skipped') OR {_LATEST_REVIEW_IS_EDIT})"


def _dependency_marks(deps: set[str]) -> str:
    """The ``?`` placeholders for the dependency columns of one output column.

    The IN list is sized by the project's column count, never by its row or
    cell count — that is what keeps a 40,000-cell run under SQLite's
    bound-variable limit (review finding).
    """
    return ",".join("?" * len(deps))


def _ready_cells_of_column(
    conn: sqlite3.Connection, run_id: str, column_id: str, deps: set[str]
) -> list[Cell]:
    """The §6-ready pending cells of one output column, by row then id.

    A pending cell is ready when every dependency cell of its column in the
    same row satisfies §6. The dependency check is a ``NOT EXISTS`` join over
    the row's own cells: no per-cell bound variables, and only the cells the
    rule needs are loaded.
    """
    if not deps:
        return [
            _cell_from_row(row)
            for row in conn.execute(
                f"SELECT {_COLUMNS} FROM cells c WHERE c.run_id = ?"
                " AND c.status = 'pending' AND c.column_id = ?"
                " ORDER BY c.row_idx, c.id",
                (run_id, column_id),
            ).fetchall()
        ]
    params: list[object] = [run_id, column_id, *sorted(deps)]
    return [
        _cell_from_row(row)
        for row in conn.execute(
            f"SELECT {_COLUMNS} FROM cells c"
            " WHERE c.run_id = ? AND c.status = 'pending' AND c.column_id = ?"
            " AND NOT EXISTS ("
            " SELECT 1 FROM cells d"
            " WHERE d.run_id = c.run_id AND d.row_idx = c.row_idx"
            f" AND d.column_id IN ({_dependency_marks(deps)})"
            f" AND NOT {_DEPENDENCY_SATISFIED}"
            " )"
            " ORDER BY c.row_idx, c.id",
            params,
        ).fetchall()
    ]


def _blocked_ids_of_column(
    conn: sqlite3.Connection,
    run_id: str,
    column_id: str,
    deps: set[str],
    row_from: int | None = None,
    row_to: int | None = None,
) -> set[int]:
    """Ids of the §6-blocked pending cells of one output column (optionally a
    row range): a dependency cell is ``failed`` without an ``edit`` review."""
    if not deps:
        return set()
    sql = (
        "SELECT c.id FROM cells c"
        " WHERE c.run_id = ? AND c.status = 'pending' AND c.column_id = ?"
    )
    params: list[object] = [run_id, column_id]
    if row_from is not None:
        sql += " AND c.row_idx >= ?"
        params.append(row_from)
    if row_to is not None:
        sql += " AND c.row_idx <= ?"
        params.append(row_to)
    params.extend(sorted(deps))
    sql += (
        " AND EXISTS ("
        " SELECT 1 FROM cells d"
        " WHERE d.run_id = c.run_id AND d.row_idx = c.row_idx"
        f" AND d.column_id IN ({_dependency_marks(deps)})"
        " AND d.status = 'failed'"
        f" AND NOT {_LATEST_REVIEW_IS_EDIT}"
        " )"
    )
    return {int(row[0]) for row in conn.execute(sql, params).fetchall()}


def blocked_pending_cell_ids(conn: sqlite3.Connection, run_id: str) -> set[int]:
    """Ids of the §6-blocked pending cells of a run: one dependency failed
    without an edit review. Blocked is computed, never stored."""
    deps_by_column, _ = _run_dependency_context(conn, run_id)
    blocked: set[int] = set()
    for column_id, deps in deps_by_column.items():
        blocked.update(_blocked_ids_of_column(conn, run_id, column_id, deps))
    return blocked


def ready_pending_cells(
    conn: sqlite3.Connection, run_id: str, limit: int | None = None
) -> list[Cell]:
    """Pending cells whose §6 dependencies are all satisfied (ready), ordered
    by row then id. Blocked and in-progress dependencies exclude a cell."""
    deps_by_column, _ = _run_dependency_context(conn, run_id)
    ready: list[Cell] = []
    for column_id in sorted(deps_by_column):
        ready.extend(_ready_cells_of_column(conn, run_id, column_id, deps_by_column[column_id]))
    ready.sort(key=lambda cell: (cell.row_idx, cell.id))
    if limit is not None:
        return ready[:limit]
    return ready
