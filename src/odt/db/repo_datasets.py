"""Datasets and rows repositories.

A dataset is one uploaded CSV, read once into ``datasets`` + ``rows`` (DESIGN
§5: the database is the only state). Rows are stored as JSON objects with all
values as strings; ``idx`` is the 0-based row order assigned at bulk insert.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from odt.db._common import dumps, new_id, now
from odt.db.connection import write


@dataclass(frozen=True)
class Dataset:
    id: str
    project_id: str
    filename: str
    columns: tuple[str, ...]
    row_count: int
    sha256: str
    created_at: str


def _row_to_dataset(row: sqlite3.Row) -> Dataset:
    return Dataset(
        id=str(row["id"]),
        project_id=str(row["project_id"]),
        filename=str(row["filename"]),
        columns=tuple(str(name) for name in json.loads(row["columns"])),
        row_count=int(row["row_count"]),
        sha256=str(row["sha256"]),
        created_at=str(row["created_at"]),
    )


_SELECT = """
SELECT id, project_id, filename, columns, row_count, sha256, created_at
FROM datasets
"""


def create_dataset(
    conn: sqlite3.Connection,
    project_id: str,
    filename: str,
    columns: Sequence[str],
    row_count: int,
    sha256: str,
) -> Dataset:
    """Register an uploaded dataset (the rows arrive via :func:`insert_rows`)."""
    dataset = Dataset(
        id=new_id(),
        project_id=project_id,
        filename=filename,
        columns=tuple(columns),
        row_count=row_count,
        sha256=sha256,
        created_at=now(),
    )
    with write(conn):
        conn.execute(
            "INSERT INTO datasets (id, project_id, filename, columns, row_count, sha256,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                dataset.id,
                dataset.project_id,
                dataset.filename,
                dumps(list(dataset.columns)),
                dataset.row_count,
                dataset.sha256,
                dataset.created_at,
            ),
        )
    return dataset


def get_dataset(conn: sqlite3.Connection, dataset_id: str) -> Dataset | None:
    row = conn.execute(f"{_SELECT} WHERE id = ?", (dataset_id,)).fetchone()
    return _row_to_dataset(row) if row is not None else None


def current_dataset(conn: sqlite3.Connection, project_id: str) -> Dataset | None:
    """A project's current dataset is its newest one (DESIGN §5).

    Newest by ``created_at``, ties broken by insert order (rowid), so two
    datasets created in the same clock tick still resolve deterministically.
    """
    row = conn.execute(
        f"{_SELECT} WHERE project_id = ? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (project_id,),
    ).fetchone()
    return _row_to_dataset(row) if row is not None else None


def make_current(conn: sqlite3.Connection, dataset_id: str) -> None:
    """Make an earlier dataset the project's newest again, when the same data is
    submitted once more. Runs keep pointing at the dataset they started on."""
    with write(conn):
        conn.execute("UPDATE datasets SET created_at = ? WHERE id = ?", (now(), dataset_id))


def list_datasets(conn: sqlite3.Connection, project_id: str) -> list[Dataset]:
    rows = conn.execute(
        f"{_SELECT} WHERE project_id = ? ORDER BY created_at, rowid", (project_id,)
    ).fetchall()
    return [_row_to_dataset(row) for row in rows]


def delete_dataset(conn: sqlite3.Connection, dataset_id: str) -> None:
    """Delete a dataset; its rows cascade."""
    with write(conn):
        conn.execute("DELETE FROM datasets WHERE id = ?", (dataset_id,))


def insert_rows(
    conn: sqlite3.Connection, dataset_id: str, rows: Sequence[Mapping[str, str]]
) -> int:
    """Bulk-insert rows, assigning ``idx`` 0..n-1 in the given order.

    One transaction, one ``executemany``. Values are stored as strings exactly
    as given (DESIGN §7: no type coercion).
    """
    payload = [(dataset_id, idx, dumps(dict(row))) for idx, row in enumerate(rows)]
    with write(conn):
        conn.executemany("INSERT INTO rows (dataset_id, idx, data) VALUES (?, ?, ?)", payload)
    return len(payload)


def get_rows(
    conn: sqlite3.Connection, dataset_id: str, offset: int = 0, limit: int | None = None
) -> list[tuple[int, dict[str, str]]]:
    """Rows as ``(idx, {column: value})`` pairs in ``idx`` order, starting at row
    ``offset``.

    ``idx`` is 0..n-1 (:func:`insert_rows`), so the offset is a primary-key seek,
    not a walk over the skipped rows: the engine reads one row per cell.
    """
    rows = conn.execute(
        "SELECT idx, data FROM rows WHERE dataset_id = ? AND idx >= ? ORDER BY idx LIMIT ?",
        (dataset_id, offset, -1 if limit is None else limit),
    )
    return [
        (int(row[0]), {str(k): str(v) for k, v in json.loads(row[1]).items()}) for row in rows
    ]


def count_rows(conn: sqlite3.Connection, dataset_id: str) -> int:
    row = conn.execute("SELECT COUNT(*) FROM rows WHERE dataset_id = ?", (dataset_id,)).fetchone()
    return int(row[0]) if row is not None else 0
