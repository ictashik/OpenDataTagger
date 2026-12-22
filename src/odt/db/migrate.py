"""Migration runner: applies ``migrations/NNNN_*.sql`` in order, records versions.

The design is silent on the mechanism, so this is deliberately minimal: a
``schema_migrations(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)`` table
lives in the same database. A migration file is applied exactly once; its file
stem (``0001_init``) is the version. Each file runs via ``executescript`` in
autocommit mode — 0001_init.sql contains ``PRAGMA`` statements, and
``journal_mode=WAL`` cannot change inside a transaction.

New migrations are new files named ``NNNN_name.sql``; nothing else changes.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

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


def migrate(conn: sqlite3.Connection, directory: Path | None = None) -> list[str]:
    """Apply every unapplied migration; returns the versions applied, in order.

    Idempotent: calling it again on a migrated database applies nothing. A
    migration is recorded after its script runs, so a crash mid-file leaves it
    unapplied and it will be retried on the next open.
    """
    conn.execute(_BOOKKEEPING)
    done = set(applied_versions(conn))
    applied: list[str] = []
    for path in migration_files(directory):
        version = path.stem
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        conn.executescript(sql)
        conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (version, datetime.now(timezone.utc).isoformat()),
        )
        applied.append(version)
    return applied
