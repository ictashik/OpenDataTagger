"""Gold repository: the right answer for one row and column (DESIGN §21).

Values arrive here already canonical for the column's type; checking them is the
caller's. An agent's label never replaces a person's: the write is left out, and
the trigger of 0004 refuses it should another path try.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from odt.db._common import now
from odt.db.connection import write

SOURCES = ("human", "agent")


@dataclass(frozen=True)
class Label:
    column_id: str
    dataset_id: str
    row_idx: int
    value: str
    source: str
    updated_at: str


_SELECT = "SELECT column_id, dataset_id, row_idx, value, source, updated_at FROM gold"


def _label(row: sqlite3.Row) -> Label:
    return Label(
        column_id=str(row["column_id"]),
        dataset_id=str(row["dataset_id"]),
        row_idx=int(row["row_idx"]),
        value=str(row["value"]),
        source=str(row["source"]),
        updated_at=str(row["updated_at"]),
    )


def put(
    conn: sqlite3.Connection,
    column_id: str,
    dataset_id: str,
    row_idx: int,
    value: str,
    source: str,
) -> bool:
    """Set a label. False, and nothing written, when an agent's label meets a
    person's. A row that the dataset does not have raises
    ``sqlite3.IntegrityError``."""
    with write(conn):
        cursor = conn.execute(
            "INSERT INTO gold (column_id, dataset_id, row_idx, value, source, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (column_id, dataset_id, row_idx) DO UPDATE SET"
            " value = excluded.value, source = excluded.source, updated_at = excluded.updated_at"
            " WHERE NOT (gold.source = 'human' AND excluded.source = 'agent')",
            (column_id, dataset_id, row_idx, value, source, now()),
        )
        return cursor.rowcount > 0


def remove(conn: sqlite3.Connection, column_id: str, dataset_id: str, row_idx: int) -> bool:
    with write(conn):
        cursor = conn.execute(
            "DELETE FROM gold WHERE column_id = ? AND dataset_id = ? AND row_idx = ?",
            (column_id, dataset_id, row_idx),
        )
        return cursor.rowcount > 0


def get(conn: sqlite3.Connection, column_id: str, dataset_id: str, row_idx: int) -> Label | None:
    row = conn.execute(
        f"{_SELECT} WHERE column_id = ? AND dataset_id = ? AND row_idx = ?",
        (column_id, dataset_id, row_idx),
    ).fetchone()
    return _label(row) if row is not None else None


def list_labels(conn: sqlite3.Connection, column_id: str, dataset_id: str) -> list[Label]:
    """The labels of one column on one dataset, by row."""
    rows = conn.execute(
        f"{_SELECT} WHERE column_id = ? AND dataset_id = ? ORDER BY row_idx",
        (column_id, dataset_id),
    )
    return [_label(row) for row in rows]


def newest_dataset(conn: sqlite3.Connection, column_id: str) -> str | None:
    """The newest dataset that has gold for the column."""
    row = conn.execute(
        "SELECT d.id FROM datasets d WHERE EXISTS"
        " (SELECT 1 FROM gold g WHERE g.dataset_id = d.id AND g.column_id = ?)"
        " ORDER BY d.created_at DESC, d.rowid DESC LIMIT 1",
        (column_id,),
    ).fetchone()
    return str(row[0]) if row is not None else None
