"""Connection factory: WAL, foreign keys, busy_timeout, BEGIN IMMEDIATE writes.

DESIGN §5 ("Access"): repositories are synchronous functions; async callers wrap
them in ``asyncio.to_thread`` (T15+, not this task). Every write is one
``BEGIN IMMEDIATE`` transaction with ``busy_timeout`` 5 s. ``seq`` values are
taken from the ``counters`` table inside the write transaction, never from
Python (see ``repo_counters``).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

#: WAL lets readers run while a writer holds the lock; foreign keys enforce the
#: REFERENCES clauses of 0001_init.sql; busy_timeout 5 s waits out the other
#: writer instead of failing with "database is locked".
BUSY_TIMEOUT_MS = 5000


def connect(path: str | Path) -> sqlite3.Connection:
    """Open ``path`` with the PRAGMAs DESIGN §5 requires.

    ``isolation_level=None`` puts sqlite3 in autocommit mode so that this module
    controls transactions explicitly with ``BEGIN IMMEDIATE`` (the default
    deferred mode would silently downgrade a write lock).

    A connection belongs to one thread: sqlite3 binds it to the creating thread
    (``check_same_thread``), so T15 opens one connection per worker thread and
    never shares it across threads.
    """
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return conn


@contextmanager
def write(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """One ``BEGIN IMMEDIATE`` transaction; commit on success, rollback on error.

    Re-entrant: if a transaction is already open (the caller composed several
    repository calls inside one ``write`` block), the block joins it and commits
    only at the outermost level.
    """
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def open_db(path: str | Path) -> sqlite3.Connection:
    """Connect to ``path`` and apply every pending migration (idempotent)."""
    from odt.db.migrate import migrate

    conn = connect(path)
    migrate(conn)
    return conn


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    """A sqlite3.Row as a plain dict (for tests and debugging)."""
    return {key: row[key] for key in row.keys()}
