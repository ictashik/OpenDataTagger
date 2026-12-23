"""Reference files and their passages (DESIGN §23).

A file is ``pending`` until every passage has its vector. A run uses the files
added before it was created and not removed before then (I2), so a removed file
is kept while a run may still ask for it: ``removed_at`` marks it.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from odt.db._common import now
from odt.db.connection import write


@dataclass(frozen=True)
class ReferenceFile:
    id: str
    project_id: str
    filename: str
    """A label, never a path."""
    file: str
    """Where it is, relative to the data directory."""
    sha256: str
    size_bytes: int
    embedding_model: str
    status: str
    """``pending``, ``ready`` or ``failed``."""
    error: str | None
    chunk_count: int
    embedded: int
    """Passages that have their vector."""
    added_at: str
    removed_at: str | None


#: A ready file has all its vectors, so only the others are counted: the count
#: reads every passage, and the engine asks about ready files for every cell.
_SELECT = """
SELECT f.*, CASE WHEN f.status = 'ready' THEN f.chunk_count ELSE (
         SELECT COUNT(*) FROM reference_chunks c
         WHERE c.file_id = f.id AND c.embedding IS NOT NULL) END AS embedded
FROM reference_files f
"""
_ORDER = " ORDER BY f.added_at, f.id"


def _file(row: sqlite3.Row) -> ReferenceFile:
    return ReferenceFile(
        id=str(row["id"]),
        project_id=str(row["project_id"]),
        filename=str(row["filename"]),
        file=str(row["file"]),
        sha256=str(row["sha256"]),
        size_bytes=int(row["size_bytes"]),
        embedding_model=str(row["embedding_model"]),
        status=str(row["status"]),
        error=None if row["error"] is None else str(row["error"]),
        chunk_count=int(row["chunk_count"] or 0),
        embedded=int(row["embedded"]),
        added_at=str(row["added_at"]),
        removed_at=None if row["removed_at"] is None else str(row["removed_at"]),
    )


def add_file(
    conn: sqlite3.Connection,
    *,
    file_id: str,
    project_id: str,
    filename: str,
    file: str,
    sha256: str,
    size_bytes: int,
    embedding_model: str,
    chunks: Sequence[tuple[str, str]],
) -> ReferenceFile:
    """A file and its ``(source, text)`` passages, none with a vector yet."""
    with write(conn):
        conn.execute(
            "INSERT INTO reference_files (id, project_id, filename, file, sha256, size_bytes,"
            " embedding_model, status, chunk_count, added_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (
                file_id,
                project_id,
                filename,
                file,
                sha256,
                size_bytes,
                embedding_model,
                len(chunks),
                now(),  # inside the write: the order of files and runs is that of commits
            ),
        )
        conn.executemany(
            "INSERT INTO reference_chunks (file_id, ord, source, text) VALUES (?, ?, ?, ?)",
            [(file_id, ord_, source, text) for ord_, (source, text) in enumerate(chunks)],
        )
        added = get_file(conn, file_id)
    assert added is not None
    return added


def get_file(conn: sqlite3.Connection, file_id: str) -> ReferenceFile | None:
    row = conn.execute(f"{_SELECT} WHERE f.id = ?", (file_id,)).fetchone()
    return None if row is None else _file(row)


def list_files(conn: sqlite3.Connection, project_id: str) -> list[ReferenceFile]:
    """The project's files that are not removed: those a new run would use."""
    rows = conn.execute(
        f"{_SELECT} WHERE f.project_id = ? AND f.removed_at IS NULL{_ORDER}", (project_id,)
    )
    return [_file(row) for row in rows]


def files_of_run(conn: sqlite3.Connection, project_id: str, created_at: str) -> list[ReferenceFile]:
    """The files of a run created at ``created_at`` (I2)."""
    rows = conn.execute(
        f"{_SELECT} WHERE f.project_id = ? AND f.added_at <= ?"
        f" AND (f.removed_at IS NULL OR f.removed_at > ?){_ORDER}",
        (project_id, created_at, created_at),
    )
    return [_file(row) for row in rows]


def pending_files(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """``(file_id, project_id, embedding_model)`` of what is left to index,
    removed files that a run still waits for included."""
    rows = conn.execute(
        "SELECT f.id, f.project_id, f.embedding_model FROM reference_files f"
        f" WHERE f.status = 'pending'{_ORDER}"
    )
    return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]


def unembedded(
    conn: sqlite3.Connection, file_id: str, limit: int, after: int = -1
) -> list[tuple[int, str]]:
    """``(ord, text)`` of the next passages past ``after`` without a vector."""
    rows = conn.execute(
        "SELECT ord, text FROM reference_chunks"
        " WHERE file_id = ? AND ord > ? AND embedding IS NULL ORDER BY ord LIMIT ?",
        (file_id, after, limit),
    )
    return [(int(row[0]), str(row[1])) for row in rows]


def store_embeddings(
    conn: sqlite3.Connection, file_id: str, vectors: Sequence[tuple[int, bytes]]
) -> None:
    """``(ord, vector)`` pairs; the file is ``ready`` once none is missing."""
    with write(conn):
        conn.executemany(
            "UPDATE reference_chunks SET embedding = ? WHERE file_id = ? AND ord = ?",
            [(vector, file_id, ord_) for ord_, vector in vectors],
        )
        conn.execute(
            "UPDATE reference_files SET error = NULL, status = CASE WHEN EXISTS"
            " (SELECT 1 FROM reference_chunks WHERE file_id = ? AND embedding IS NULL)"
            " THEN 'pending' ELSE 'ready' END WHERE id = ?",
            (file_id, file_id),
        )


def set_status(
    conn: sqlite3.Connection, file_id: str, status: str, error: str | None = None
) -> None:
    with write(conn):
        conn.execute(
            "UPDATE reference_files SET status = ?, error = ? WHERE id = ?",
            (status, error, file_id),
        )


def mark_removed(conn: sqlite3.Connection, file_id: str) -> None:
    with write(conn):
        conn.execute("UPDATE reference_files SET removed_at = ? WHERE id = ?", (now(), file_id))


def delete_file(conn: sqlite3.Connection, file_id: str) -> None:
    """The row and, by the foreign key, its passages."""
    with write(conn):
        conn.execute("DELETE FROM reference_files WHERE id = ?", (file_id,))


def _marks(values: Sequence[str]) -> str:
    return ",".join("?" * len(values))


def vectors_of(
    conn: sqlite3.Connection, file_ids: Sequence[str]
) -> Iterator[tuple[str, int, str, str, bytes]]:
    """``(file_id, ord, source, text, vector)`` of every indexed passage of the
    files, in the order the ids are given."""
    for file_id in file_ids:
        rows = conn.execute(
            "SELECT ord, source, text, embedding FROM reference_chunks"
            " WHERE file_id = ? AND embedding IS NOT NULL ORDER BY ord",
            (file_id,),
        )
        for row in rows:
            yield file_id, int(row[0]), str(row[1]), str(row[2]), bytes(row[3])


def longest(conn: sqlite3.Connection, file_ids: Sequence[str], limit: int) -> list[int]:
    """The lengths, source included, of the ``limit`` longest passages."""
    rows = conn.execute(
        "SELECT length(source) + length(text) AS size FROM reference_chunks"
        f" WHERE file_id IN ({_marks(file_ids)}) ORDER BY size DESC LIMIT ?",
        (*file_ids, limit),
    )
    return [int(row[0]) for row in rows]


def first_texts(conn: sqlite3.Connection, file_ids: Sequence[str]) -> dict[str, str]:
    """The text of the first passage of each file."""
    rows = conn.execute(
        "SELECT file_id, text FROM reference_chunks"
        f" WHERE ord = 0 AND file_id IN ({_marks(file_ids)})",
        tuple(file_ids),
    )
    return {str(row[0]): str(row[1]) for row in rows}


def cell_sources(conn: sqlite3.Connection, cell_id: int) -> list[str]:
    """The sources the cell's model saw, empty when it looked nothing up."""
    row = conn.execute("SELECT sources FROM cells WHERE id = ?", (cell_id,)).fetchone()
    if row is None or row[0] is None:
        return []
    return [str(source) for source in json.loads(row[0])]


def passages(
    conn: sqlite3.Connection, file_ids: Sequence[str], sources: Sequence[str]
) -> list[tuple[str, str]]:
    """``(source, text)`` of the named passages, in the order named. A name is
    unique among a run's files: their labels differ."""
    if not file_ids or not sources:
        return []
    rows = conn.execute(
        "SELECT source, text FROM reference_chunks"
        f" WHERE file_id IN ({_marks(file_ids)}) AND source IN ({_marks(sources)})",
        (*file_ids, *sources),
    )
    found = {str(row[0]): str(row[1]) for row in rows}
    return [(source, found[source]) for source in sources if source in found]
