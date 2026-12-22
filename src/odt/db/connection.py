"""Connection factory: WAL, foreign keys, busy_timeout, BEGIN IMMEDIATE writes.

DESIGN §5 ("Access"): repositories are synchronous functions; async callers wrap
them in ``asyncio.to_thread`` (T15+, not this task). Every write is one
``BEGIN IMMEDIATE`` transaction with ``busy_timeout`` 5 s. ``seq`` values are
taken from the ``counters`` table inside the write transaction, never from
Python (see ``repo_counters``).
"""

from __future__ import annotations

import sqlite3
import time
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
    try:
        conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        _enter_wal(conn)
        conn.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        conn.close()
        raise
    return conn


def _enter_wal(conn: sqlite3.Connection) -> None:
    """``PRAGMA journal_mode=WAL``, waiting out another opener.

    Changing the journal mode of a file that is not yet in WAL mode reports
    "database is locked" at once, without calling the busy handler, when another
    connection holds a lock: two processes opening a new database at the same
    moment (the CLI and the server, §5) would crash one of them. So wait here,
    for as long as ``busy_timeout`` would. On a WAL database it is a no-op.
    """
    deadline = time.monotonic() + BUSY_TIMEOUT_MS / 1000
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as error:
            if "locked" not in str(error) or time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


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
        conn.execute("COMMIT")
    except BaseException:
        # A failed COMMIT can leave the transaction open. Without this rollback
        # every later write() on the connection would join it and never commit.
        # SQLite may also have rolled back already (disk full), hence the test.
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def open_db(path: str | Path) -> sqlite3.Connection:
    """Connect to ``path`` and apply every pending migration (idempotent)."""
    from odt.db.migrate import migrate

    conn = connect(path)
    migrate(conn)
    return conn


def row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    """A sqlite3.Row as a plain dict (for tests and debugging)."""
    return {key: row[key] for key in row.keys()}
