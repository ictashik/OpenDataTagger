"""Reviews repository.

A review never overwrites ``cells.value`` (DESIGN §5): the effective value is
computed from the latest review (``repo_cells.effective_value``). Adding a
review bumps the cell's ``seq`` inside the same transaction, so the live feed
shows it. A re-run deletes the cell's reviews
(``repo_cells.rerun_cell``).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from odt.db._common import now
from odt.db.connection import write
from odt.db.repo_cells import touch_pending_in_row
from odt.db.repo_counters import CELL_SEQ, next_value

ACTIONS = ("accept", "edit", "reject")


@dataclass(frozen=True)
class Review:
    id: int
    cell_id: int
    action: str
    value: str | None
    created_at: str


def _row_to_review(row: sqlite3.Row) -> Review:
    return Review(
        id=int(row["id"]),
        cell_id=int(row["cell_id"]),
        action=str(row["action"]),
        value=str(row["value"]) if row["value"] is not None else None,
        created_at=str(row["created_at"]),
    )


_SELECT = "SELECT id, cell_id, action, value, created_at FROM reviews"


def add_review(
    conn: sqlite3.Connection, cell_id: int, action: str, value: str | None = None
) -> Review:
    """Record a review and bump the cell's ``seq`` in one transaction.

    An ``action`` outside ('accept','edit','reject') raises
    ``sqlite3.IntegrityError`` (CHECK constraint) and rolls back. ``value`` is
    kept as given: the effective-value rule interprets it (``edit`` → the value,
    ``reject`` → empty, ``accept`` → ``cells.value``).
    """
    stamp = now()
    with write(conn):
        was_edited = _latest_is_edit(conn, cell_id)
        cur = conn.execute(
            "INSERT INTO reviews (cell_id, action, value, created_at) VALUES (?, ?, ?, ?)",
            (cell_id, action, value, stamp),
        )
        if cur.lastrowid is None:  # pragma: no cover — an INSERT always sets lastrowid
            raise RuntimeError("review insert returned no row id")
        review_id = int(cur.lastrowid)
        seq = next_value(conn, CELL_SEQ)
        conn.execute("UPDATE cells SET seq = ?, updated_at = ? WHERE id = ?", (seq, stamp, cell_id))
        if action == "edit" or was_edited:  # dependents unblock, or block again
            touch_pending_in_row(conn, cell_id)
    return get_review(conn, review_id)


def _latest_is_edit(conn: sqlite3.Connection, cell_id: int) -> bool:
    row = conn.execute(
        "SELECT action FROM reviews WHERE cell_id = ? ORDER BY id DESC LIMIT 1", (cell_id,)
    ).fetchone()
    return row is not None and str(row[0]) == "edit"


def get_review(conn: sqlite3.Connection, review_id: int) -> Review:
    row = conn.execute(f"{_SELECT} WHERE id = ?", (review_id,)).fetchone()
    if row is None:
        raise KeyError(f"no review with id {review_id}")
    return _row_to_review(row)


def list_for_cell(conn: sqlite3.Connection, cell_id: int) -> list[Review]:
    rows = conn.execute(f"{_SELECT} WHERE cell_id = ? ORDER BY id", (cell_id,)).fetchall()
    return [_row_to_review(row) for row in rows]


def delete_for_cell(conn: sqlite3.Connection, cell_id: int) -> int:
    """Delete every review of a cell, bumping its ``seq`` when one was there:
    the effective value changed, so the change feed must say so."""
    with write(conn):
        was_edited = _latest_is_edit(conn, cell_id)
        cur = conn.execute("DELETE FROM reviews WHERE cell_id = ?", (cell_id,))
        if cur.rowcount:
            seq = next_value(conn, CELL_SEQ)
            conn.execute(
                "UPDATE cells SET seq = ?, updated_at = ? WHERE id = ?", (seq, now(), cell_id)
            )
            if was_edited:
                touch_pending_in_row(conn, cell_id)
        return cur.rowcount
