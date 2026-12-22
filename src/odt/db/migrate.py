"""Migration runner: applies ``migrations/NNNN_*.sql`` in order, records versions.

The design is silent on the mechanism, so this is deliberately minimal: a
``schema_migrations(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)`` table
lives in the same database. A migration file is applied exactly once; its file
stem (``0001_init``) is the version.

Each migration file and its bookkeeping row run inside one ``BEGIN IMMEDIATE``
transaction, with the version check inside that transaction (review finding):

- a script that fails halfway rolls back completely — the version stays
  unrecorded and the next open retries the whole file;
- two processes opening a new database at once serialise on the write lock:
  the first migrates, the others see the recorded version and skip. DESIGN §5
  says the CLI and the server both write, so this must hold across processes.

``PRAGMA`` statements are connection- or file-level settings and are no-ops
inside a transaction, so the runner executes them outside it; ``connect``
applies the same PRAGMAs to every connection it opens anyway.

New migrations are new files named ``NNNN_name.sql``; nothing else changes.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from odt.db.connection import write

MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_BOOKKEEPING = """
CREATE TABLE IF NOT EXISTS schema_migrations (
  version TEXT PRIMARY KEY,
  applied_at TEXT NOT NULL
);
"""


def migration_files(directory: Path | None = None) -> list[Path]:
    """Every ``NNNN_*.sql`` migration file, sorted by name (= version order)."""
    directory = directory or MIGRATIONS_DIR
    return sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql"))


def applied_versions(conn: sqlite3.Connection) -> list[str]:
    """Versions already recorded in ``schema_migrations``, in apply order."""
    rows = conn.execute(
        "SELECT version FROM schema_migrations ORDER BY applied_at, version"
    ).fetchall()
    return [str(row[0]) for row in rows]


def _has_bookkeeping(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_migrations'"
    ).fetchone()
    return row is not None


def _is_applied(conn: sqlite3.Connection, version: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
    ).fetchone()
    return row is not None


def _split_statements(sql: str) -> list[str]:
    """Split a migration script into statements.

    Uses ``sqlite3.complete_statement``, which understands string literals and
    comments — a ``;`` inside a literal or comment does not split. A trailing
    fragment that never completes is returned as-is, so SQLite raises its own
    "incomplete input" error and the migration's transaction rolls back.
    """
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        statements.append(buffer.strip())
    return statements


def _is_pragma(statement: str) -> bool:
    """True when the statement's first keyword is ``PRAGMA`` (leading comment
    lines and blank lines skipped)."""
    for line in statement.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        return stripped.upper().startswith("PRAGMA")
    return False


def migrate(conn: sqlite3.Connection, directory: Path | None = None) -> list[str]:
    """Apply every unapplied migration; returns the versions applied, in order.

    Idempotent: calling it again on a migrated database applies nothing. Each
    migration and its bookkeeping row share one ``BEGIN IMMEDIATE`` transaction
    (see the module docstring), so a failed script leaves nothing behind and a
    concurrent opener waits for the lock instead of racing the schema.
    """
    # Opening a migrated database only reads: the CLI and the server open it
    # while the other one is writing.
    if not _has_bookkeeping(conn):
        with write(conn):
            conn.execute(_BOOKKEEPING)
    applied: list[str] = []
    for path in migration_files(directory):
        version = path.stem
        if _is_applied(conn, version):
            continue
        statements = _split_statements(path.read_text(encoding="utf-8"))
        for statement in statements:
            if _is_pragma(statement):
                conn.execute(statement)  # connection/file setting: no-op in a txn
        with write(conn):
            # The version check is inside the transaction: BEGIN IMMEDIATE
            # holds the write lock, so no other process can record this
            # version between the check and the bookkeeping insert.
            if _is_applied(conn, version):
                continue  # another process applied it while we waited
            for statement in statements:
                if not _is_pragma(statement):
                    conn.execute(statement)
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                (version, datetime.now(timezone.utc).isoformat()),
            )
        applied.append(version)
    return applied
