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
context (§7), plus ``condition.field`` when that names an earlier output column,
plus the image columns whose images it sends (§22).
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from odt.contracts import ColumnSpec
from odt.db._common import now
from odt.db.connection import write
from odt.db.repo_counters import CELL_SEQ, next_value
from odt.domain.extra import images_waited_for

#: Cell statuses, in the §6 state machine's order.
STATUSES = ("pending", "leased", "done", "skipped", "failed", "cancelled")

#: The row filters of ``GET /api/runs/{id}/rows`` (§11).
ROW_FILTERS = ("all", "failed", "blocked", "flagged")

#: The UNIQUE (run_id, row_idx, column_id) index of 0001_init.sql. Lookups of
#: one row's cells name it: without statistics SQLite may prefer an index on
#: (run_id, status, ...) and read the whole run for every row.
_ROW_INDEX = "sqlite_autoindex_cells_1"

#: What a cell that goes back to an open state forgets: the answer and its
#: provenance. The attempts table keeps the history.
_CLEAR_ANSWER = (
    "value = NULL, explanation = NULL, machine_id = NULL, machine_name = NULL,"
    " served_model = NULL, prompt_tokens = NULL, completion_tokens = NULL,"
    " elapsed_ms = NULL, flag = NULL, lease_expires_at = NULL"
)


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
    seed: int | None = None
    """The wanted seed of an image cell's next generation (§22)."""


@dataclass(frozen=True)
class RowCell:
    """One output cell of a row, as a prompt for a later column reads it."""

    column_id: str
    status: str
    effective_value: str | None
    explanation: str | None
    review: str | None
    """The action of the latest review (``accept``, ``edit``, ``reject``) or None."""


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


@dataclass(frozen=True)
class MachineActivity:
    """What one machine is doing in a run (§11 RunSummary.machines).

    ``machine_id`` is None for cells leased without a known machine (a router
    host names the machine only in its reply).
    """

    machine_id: str | None
    in_flight: int
    done_in_window: int


_COLUMNS = (
    "c.id, c.run_id, c.row_idx, c.column_id, c.column_version_id, c.status,"
    " c.value, c.explanation, c.tries, c.machine_id, c.machine_name, c.served_model,"
    " c.prompt_tokens, c.completion_tokens, c.elapsed_ms, c.error, c.lease_expires_at,"
    " c.flag, c.seq, c.updated_at, c.seed"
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
        seed=int(row["seed"]) if row["seed"] is not None else None,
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
    lease_seconds: float,
    machine_id: str | None = None,
    machine_name: str | None = None,
) -> Cell | None:
    """Atomically move one ``pending`` cell to ``leased``.

    The cell records the machine that holds it, for in-flight visibility. Leave
    both out for a router host, which names the machine only in its reply.

    Returns None when the cell is not pending in this run (another worker took
    it, or it was cancelled) or the run no longer takes work (paused, stopped or
    finished, possibly by another process since the caller last looked: §6
    "nothing new is leased"). The conditional UPDATE is the arbiter.
    """
    expires_at = time.time() + lease_seconds
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        cur = conn.execute(
            "UPDATE cells SET status = 'leased', machine_id = ?, machine_name = ?,"
            " lease_expires_at = ?, seq = ?, updated_at = ?"
            " WHERE id = ? AND run_id = ? AND status = 'pending'"
            " AND NOT EXISTS (SELECT 1 FROM runs WHERE id = ?"
            " AND status IN ('paused', 'stopped', 'finished', 'finished_with_errors'))",
            (machine_id, machine_name, expires_at, seq, now(), cell_id, run_id, run_id),
        )
        if cur.rowcount == 0:
            return None
        return get_cell(conn, cell_id)


def requeue_cell(
    conn: sqlite3.Connection,
    cell_id: int,
    *,
    tries: int | None = None,
    error: str | None = None,
) -> Cell | None:
    """Return one ``leased`` cell to ``pending`` after an outcome that allows a
    retry (§10: invalid, timeout, server_error below max_tries; unreachable,
    no_capacity, no_eligible_machine). ``tries`` stays as it is unless given;
    ``error`` is what a person sees while the cell waits. Only a leased cell is
    accepted, so a late reply after a stop changes nothing: None."""
    stamp = now()
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        cur = conn.execute(
            "UPDATE cells SET status = 'pending', tries = COALESCE(?, tries), error = ?,"
            " machine_id = NULL, machine_name = NULL, served_model = NULL,"
            " lease_expires_at = NULL, seq = ?, updated_at = ?"
            " WHERE id = ? AND status = 'leased'",
            (tries, error, seq, stamp, cell_id),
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
        touch_pending_in_row(conn, cell_id)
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
            f"UPDATE cells SET status = 'cancelled', {_CLEAR_ANSWER}, seq = ?, updated_at = ?"
            " WHERE id = ? AND status IN ('pending', 'leased')",
            (seq, stamp, cell_id),
        )
        if cur.rowcount == 0:
            return None
        return get_cell(conn, cell_id)


def rerun_cell(conn: sqlite3.Connection, cell_id: int) -> Cell | None:
    """Manual re-run (§6): done/failed/skipped → pending, value cleared, the
    answer provenance cleared, ``tries`` reset to 0 (the attempts table keeps
    the history), the cell's reviews deleted (§5). A finished run goes back to
    ``running``, or the cell would wait forever. A cell that is not done,
    failed or skipped is refused: None, as ``lease`` does."""
    stamp = now()
    with write(conn):
        seq = next_value(conn, CELL_SEQ)
        cur = conn.execute(
            f"UPDATE cells SET status = 'pending', {_CLEAR_ANSWER}, error = NULL, tries = 0,"
            " seq = ?, updated_at = ?"
            " WHERE id = ? AND status IN ('done', 'failed', 'skipped')",
            (seq, stamp, cell_id),
        )
        if cur.rowcount == 0:
            return None
        conn.execute("DELETE FROM reviews WHERE cell_id = ?", (cell_id,))
        conn.execute(
            "UPDATE runs SET status = 'running', wait_reason = NULL, finished_at = NULL"
            " WHERE id = (SELECT run_id FROM cells WHERE id = ?)"
            " AND status IN ('finished', 'finished_with_errors')",
            (cell_id,),
        )
        touch_pending_in_row(conn, cell_id)
        return get_cell(conn, cell_id)


def touch_pending_in_row(conn: sqlite3.Connection, cell_id: int) -> None:
    """Give the other pending cells of a cell's row a new ``seq``.

    ``blocked`` is computed, not stored (§6): when a cell fails, is edited or is
    run again, the cells that depend on it change what the grid shows without
    being written. This puts them in the change feed.
    """
    rows = conn.execute(
        f"SELECT p.id FROM cells c CROSS JOIN cells p INDEXED BY {_ROW_INDEX}"
        " ON p.run_id = c.run_id AND p.row_idx = c.row_idx AND p.id != c.id"
        " WHERE c.id = ? AND p.status = 'pending' ORDER BY p.id",
        (cell_id,),
    ).fetchall()
    _bump(conn, [int(row[0]) for row in rows], now())


def _bump(conn: sqlite3.Connection, cell_ids: Sequence[int], stamp: str) -> None:
    """Give each cell its own fresh ``seq``, in the order given. Must run
    inside a write transaction."""
    if not cell_ids:
        return
    base = next_value(conn, CELL_SEQ, len(cell_ids)) - len(cell_ids)
    conn.executemany(
        "UPDATE cells SET seq = ?, updated_at = ? WHERE id = ?",
        [(base + offset + 1, stamp, cell_id) for offset, cell_id in enumerate(cell_ids)],
    )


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
                f"UPDATE cells SET status = 'cancelled', {_CLEAR_ANSWER},"
                " seq = ?, updated_at = ? WHERE id = ?",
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
                f"UPDATE cells SET status = 'pending', {_CLEAR_ANSWER}, error = NULL,"
                " seq = ?, updated_at = ? WHERE id = ?",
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
    deleted (§5) — the attempts table keeps the history.

    A failed cell whose latest review is an ``edit`` is left alone: a person
    answered it, and a bulk retry must not throw that answer away. Re-running
    that one cell (``rerun_cell``) still does.

    One transaction for the whole run; every cell written gets its own fresh
    ``seq`` (§10), including the pending cells of the same rows, which are no
    longer blocked. Returns how many cells were requeued."""
    stamp = now()
    with write(conn):
        failed = conn.execute(
            "SELECT d.id, d.row_idx FROM cells d WHERE d.run_id = ? AND d.status = 'failed'"
            f" AND NOT {_LATEST_REVIEW_IS_EDIT} ORDER BY d.id",
            (run_id,),
        ).fetchall()
        if not failed:
            return 0
        ids = [(int(row[0]),) for row in failed]
        conn.executemany("DELETE FROM reviews WHERE cell_id = ?", ids)
        conn.executemany(
            f"UPDATE cells SET status = 'pending', {_CLEAR_ANSWER}, error = NULL, tries = 0"
            " WHERE id = ?",
            ids,
        )
        row_idxs = {int(row[1]) for row in failed}
        _bump(
            conn,
            [
                int(row[0])
                for row in conn.execute(
                    "SELECT id, row_idx FROM cells WHERE run_id = ? AND status = 'pending'"
                    " ORDER BY id",
                    (run_id,),
                )
                if int(row[1]) in row_idxs
            ],
            stamp,
        )
        return len(failed)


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


def last_seq(conn: sqlite3.Connection, run_id: str) -> int:
    """The newest change of the run, 0 when it has no cells: a change feed that
    starts here misses nothing that happens from now on."""
    row = conn.execute(
        "SELECT COALESCE(MAX(seq), 0) FROM cells INDEXED BY cells_run_seq WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    return int(row[0])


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
    # blocked is computed for the feed's pending cells from their row (§6).
    blocked: set[int] = set()
    pending_rows = [cell.row_idx for cell in cells if cell.status == "pending"]
    if pending_rows:
        deps_by_column, _ = _run_dependency_context(conn, run_id)
        for column_id in sorted({cell.column_id for cell in cells}):
            blocked.update(
                cell_id
                for cell_id, _row in _blocked_of_column(
                    conn,
                    run_id,
                    column_id,
                    deps_by_column.get(column_id, set()),
                    min(pending_rows),
                    max(pending_rows),
                )
            )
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
                cell_id
                for cell_id, _row in _blocked_of_column(
                    conn, run_id, column_id, deps, row_from, row_to
                )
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
    output column, plus those whose images it sends (§22).
    """
    by_position = sorted(snapshot_columns.items(), key=lambda item: item[1][0])
    earlier: list[tuple[str, str]] = []  # (column_id, name) of earlier output columns
    result: dict[str, set[str]] = {}
    for column_id, (_position, spec) in by_position:
        deps: set[str] = set()
        names = _resolved_context_names(spec, earlier, input_names)
        names = names.union(images_waited_for(spec))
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


#: SQL: the latest review of cell ``d`` is an ``edit`` — a human answered a
#: cell whose machine output failed or is still open. Migration 0002 indexes
#: ``reviews(cell_id)`` so this lookup stays O(log n) per cell.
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
    conn: sqlite3.Connection,
    run_id: str,
    column_id: str,
    deps: set[str],
    limit: int | None,
    last_row: int | None,
) -> list[Cell]:
    """The §6-ready pending cells of one output column, by row: at most
    ``limit`` of them, none after row ``last_row``.

    A pending cell is ready when every dependency cell of its column in the
    same row satisfies §6. The dependency check is a ``NOT EXISTS`` join over
    the row's own cells: no per-cell bound variables, and only the cells the
    rule needs are loaded.
    """
    sql = (
        f"SELECT {_COLUMNS} FROM cells c"
        " WHERE c.run_id = ? AND c.status = 'pending' AND c.column_id = ?"
    )
    params: list[object] = [run_id, column_id]
    if last_row is not None:
        sql += " AND c.row_idx <= ?"
        params.append(last_row)
    if deps:
        sql += (
            " AND NOT EXISTS ("
            f" SELECT 1 FROM cells d INDEXED BY {_ROW_INDEX}"
            " WHERE d.run_id = c.run_id AND d.row_idx = c.row_idx"
            f" AND d.column_id IN ({_dependency_marks(deps)})"
            f" AND NOT {_DEPENDENCY_SATISFIED}"
            " )"
        )
        params.extend(sorted(deps))
    sql += " ORDER BY c.row_idx, c.id"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return [_cell_from_row(row) for row in conn.execute(sql, params).fetchall()]


def _blocked_of_column(
    conn: sqlite3.Connection,
    run_id: str,
    column_id: str,
    deps: set[str],
    row_from: int | None = None,
    row_to: int | None = None,
) -> list[tuple[int, int]]:
    """``(cell_id, row_idx)`` of the §6-blocked pending cells of one output
    column (optionally a row range): a dependency cell is ``failed`` without an
    ``edit`` review. A cell with two failed dependencies appears twice.

    Driven by the failed cells, which are few, not by the pending ones, which
    can be hundreds of thousands (``CROSS JOIN`` fixes that order).
    """
    if not deps:
        return []
    sql = (
        f"SELECT c.id, c.row_idx FROM cells d CROSS JOIN cells c INDEXED BY {_ROW_INDEX}"
        " ON c.run_id = d.run_id AND c.row_idx = d.row_idx"
        " AND c.column_id = ? AND c.status = 'pending'"
        " WHERE d.run_id = ? AND d.status = 'failed'"
        f" AND d.column_id IN ({_dependency_marks(deps)})"
        f" AND NOT {_LATEST_REVIEW_IS_EDIT}"
    )
    params: list[object] = [column_id, run_id, *sorted(deps)]
    if row_from is not None:
        sql += " AND d.row_idx >= ?"
        params.append(row_from)
    if row_to is not None:
        sql += " AND d.row_idx <= ?"
        params.append(row_to)
    return [(int(row[0]), int(row[1])) for row in conn.execute(sql, params).fetchall()]


def blocked_pending_cell_ids(conn: sqlite3.Connection, run_id: str) -> set[int]:
    """Ids of the §6-blocked pending cells of a run: one dependency failed
    without an edit review. Blocked is computed, never stored."""
    deps_by_column, _ = _run_dependency_context(conn, run_id)
    return {
        cell_id
        for column_id, deps in deps_by_column.items()
        for cell_id, _row in _blocked_of_column(conn, run_id, column_id, deps)
    }


def ready_pending_cells(
    conn: sqlite3.Connection,
    run_id: str,
    limit: int | None = None,
    column_ids: Collection[str] | None = None,
) -> list[Cell]:
    """Pending cells whose §6 dependencies are all satisfied (ready), ordered
    by row then column position (§10 rule 1). Blocked and in-progress
    dependencies exclude a cell.

    Pass ``limit`` (the free slots) on every tick: only about that many cells
    are then read, however large the run is. ``column_ids`` narrows the answer
    to those columns: the engine asks once per kind of call (§22).
    """
    deps_by_column, _ = _run_dependency_context(conn, run_id)
    if limit is not None and limit <= 0:
        return []
    found: list[tuple[int, int, Cell]] = []  # (row, position, cell)
    last_row: int | None = None
    for position, (column_id, deps) in enumerate(deps_by_column.items()):
        if column_ids is not None and column_id not in column_ids:
            continue
        for cell in _ready_cells_of_column(conn, run_id, column_id, deps, limit, last_row):
            found.append((cell.row_idx, position, cell))
        found.sort(key=lambda item: (item[0], item[1]))
        if limit is not None and len(found) >= limit:
            del found[limit:]
            last_row = found[-1][0]  # a later column can only matter up to here
    return [cell for _row, _position, cell in found]


# --- reads for the engine (T15) ---------------------------------------------------


def cell_ids_in_rows(
    conn: sqlite3.Connection, run_id: str, row_from: int, row_to: int
) -> dict[tuple[int, str], int]:
    """``{(row_idx, column_id): cell_id}`` of the rows ``row_from..row_to``
    (inclusive): what is already materialised."""
    rows = conn.execute(
        f"SELECT id, row_idx, column_id FROM cells INDEXED BY {_ROW_INDEX}"
        " WHERE run_id = ? AND row_idx BETWEEN ? AND ?",
        (run_id, row_from, row_to),
    )
    return {(int(row[1]), str(row[2])): int(row[0]) for row in rows}


def sources_by_row_range(
    conn: sqlite3.Connection, run_id: str, row_from: int, row_to: int
) -> dict[tuple[int, str], tuple[str, ...]]:
    """``{(row_idx, column_id): sources}`` of the answered cells of these rows
    that used reference data (§23)."""
    rows = conn.execute(
        f"SELECT row_idx, column_id, sources FROM cells INDEXED BY {_ROW_INDEX}"
        " WHERE run_id = ? AND row_idx BETWEEN ? AND ? AND sources IS NOT NULL",
        (run_id, row_from, row_to),
    )
    return {
        (int(row[0]), str(row[1])): tuple(str(s) for s in json.loads(row[2])) for row in rows
    }


def set_sources(conn: sqlite3.Connection, cell_id: int, sources: Sequence[str]) -> None:
    """What the model was shown for this answer (§23). Part of the write that
    records the answer, so it has no ``seq`` of its own."""
    with write(conn):
        conn.execute(
            "UPDATE cells SET sources = ? WHERE id = ?",
            (json.dumps(list(sources), ensure_ascii=False), cell_id),
        )


def row_cells(conn: sqlite3.Connection, run_id: str, row_idx: int) -> list[RowCell]:
    """The cells of one row with their effective values (§5), for prompts."""
    rows = conn.execute(
        "SELECT c.column_id, c.status, c.value, c.explanation, r.action, r.value"
        f" FROM cells c INDEXED BY {_ROW_INDEX}"
        " LEFT JOIN reviews r ON r.id = (SELECT MAX(id) FROM reviews WHERE cell_id = c.id)"
        " WHERE c.run_id = ? AND c.row_idx = ?",
        (run_id, row_idx),
    )
    found: list[RowCell] = []
    for row in rows:
        review = (
            CellReview(str(row[4]), str(row[5]) if row[5] is not None else None)
            if row[4] is not None
            else None
        )
        value = str(row[2]) if row[2] is not None else None
        found.append(
            RowCell(
                column_id=str(row[0]),
                status=str(row[1]),
                effective_value=_effective_value(value, review),
                explanation=str(row[3]) if row[3] is not None else None,
                review=review.action if review is not None else None,
            )
        )
    return found


def leased_cell_ids(conn: sqlite3.Connection, run_id: str) -> set[int]:
    """Ids of the run's ``leased`` cells: the work that is out right now."""
    rows = conn.execute("SELECT id FROM cells WHERE run_id = ? AND status = 'leased'", (run_id,))
    return {int(row[0]) for row in rows}


def has_status(conn: sqlite3.Connection, run_id: str, status: str) -> bool:
    """Whether any cell of the run has ``status``: an index lookup, not a count."""
    row = conn.execute(
        "SELECT 1 FROM cells WHERE run_id = ? AND status = ? LIMIT 1", (run_id, status)
    ).fetchone()
    return row is not None


# --- reads for the API (§11) ----------------------------------------------------


def get_cell_view(conn: sqlite3.Connection, cell_id: int) -> CellView | None:
    """One cell as a §11 CellView (``GET /api/cells/{id}``); None when unknown."""
    row = conn.execute(
        f"SELECT {_COLUMNS}, r.action AS review_action, r.value AS review_value"
        " FROM cells c LEFT JOIN reviews r ON r.id = ("
        " SELECT MAX(id) FROM reviews WHERE cell_id = c.id)"
        " WHERE c.id = ?",
        (cell_id,),
    ).fetchone()
    if row is None:
        return None
    cell = _cell_from_row(row)
    blocked: set[int] = set()
    if cell.status == "pending":
        deps_by_column, _ = _run_dependency_context(conn, cell.run_id)
        blocked = {
            found
            for found, _row in _blocked_of_column(
                conn,
                cell.run_id,
                cell.column_id,
                deps_by_column.get(cell.column_id, set()),
                cell.row_idx,
                cell.row_idx,
            )
        }
    return _cell_view(row, cell, blocked)


def row_indices(
    conn: sqlite3.Connection,
    run_id: str,
    row_filter: str = "all",
    offset: int = 0,
    limit: int | None = None,
) -> tuple[int, list[int]]:
    """``(total, row_idx[])`` of the run's rows that match ``row_filter`` (one of
    :data:`ROW_FILTERS`), in row order, one page of them (§11 ``/rows``)."""
    if row_filter not in ROW_FILTERS:
        raise ValueError(f"unknown row filter {row_filter!r}")
    page_size = -1 if limit is None else limit
    if row_filter == "blocked":
        deps_by_column, _ = _run_dependency_context(conn, run_id)
        rows = sorted(
            {
                row_idx
                for column_id, deps in deps_by_column.items()
                for _cell, row_idx in _blocked_of_column(conn, run_id, column_id, deps)
            }
        )
        return len(rows), rows[offset:] if limit is None else rows[offset : offset + limit]
    where = {"all": "", "failed": " AND status = 'failed'", "flagged": " AND flag IS NOT NULL"}
    sql = f"SELECT DISTINCT row_idx FROM cells WHERE run_id = ?{where[row_filter]}"
    total = conn.execute(f"SELECT COUNT(*) FROM ({sql})", (run_id,)).fetchone()[0]
    page = conn.execute(f"{sql} ORDER BY row_idx LIMIT ? OFFSET ?", (run_id, page_size, offset))
    return int(total), [int(row[0]) for row in page]


def count_needs_review(conn: sqlite3.Connection, run_id: str) -> int:
    """``RunSummary.needs_review``: cells with a ``flag`` and no review (§11)."""
    row = conn.execute(
        "SELECT COUNT(*) FROM cells c WHERE c.run_id = ? AND c.flag IS NOT NULL"
        " AND NOT EXISTS (SELECT 1 FROM reviews r WHERE r.cell_id = c.id)",
        (run_id,),
    ).fetchone()
    return int(row[0])


def count_by_reason(conn: sqlite3.Connection, run_id: str, reason: str) -> dict[str, int]:
    """``{column id: cells}`` with no review that are ``failed`` with an error
    beginning with ``reason``, or ``done`` with a flag that holds it
    (``RunSummary.cut_off``, §11).

    Two selects, so that each reads only the failed or the flagged cells: the
    summary is made every second. The ``+`` keeps the second off the status
    index, which would walk every answered cell."""
    rows = conn.execute(
        "SELECT column_id, COUNT(*) FROM ("
        " SELECT c.id, c.column_id FROM cells c"
        " WHERE c.run_id = ? AND c.status = 'failed' AND instr(c.error, ?) = 1"
        " UNION ALL"
        " SELECT c.id, c.column_id FROM cells c"
        " WHERE c.run_id = ? AND c.flag IS NOT NULL AND +c.status = 'done'"
        " AND instr(c.flag, ?) > 0"
        ") AS found"
        " WHERE NOT EXISTS (SELECT 1 FROM reviews r WHERE r.cell_id = found.id)"
        " GROUP BY column_id",
        (run_id, reason, run_id, reason),
    ).fetchall()
    return {str(row[0]): int(row[1]) for row in rows}


def machine_activity(
    conn: sqlite3.Connection, run_id: str, window_s: float = 60.0
) -> list[MachineActivity]:
    """Per machine: cells leased now, and cells finished in the last
    ``window_s`` seconds (for ``rate_per_min``, §11). A cell reviewed within the
    window is left out, so reviewing does not look like progress."""
    since = (datetime.now(timezone.utc) - timedelta(seconds=window_s)).isoformat()
    in_flight = {
        row[0]: int(row[1])
        for row in conn.execute(
            "SELECT machine_id, COUNT(*) FROM cells WHERE run_id = ? AND status = 'leased'"
            " GROUP BY machine_id",
            (run_id,),
        )
    }
    done = {
        row[0]: int(row[1])
        for row in conn.execute(
            "SELECT c.machine_id, COUNT(*) FROM cells c"
            " WHERE c.run_id = ? AND c.status = 'done' AND c.updated_at >= ?"
            " AND NOT EXISTS (SELECT 1 FROM reviews r"
            " WHERE r.cell_id = c.id AND r.created_at >= ?)"
            " GROUP BY c.machine_id",
            (run_id, since, since),
        )
    }
    return [
        MachineActivity(machine_id, in_flight.get(machine_id, 0), done.get(machine_id, 0))
        for machine_id in sorted(in_flight.keys() | done.keys(), key=lambda key: key or "")
    ]
