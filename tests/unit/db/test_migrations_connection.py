"""Migration runner and connection factory (DESIGN §5)."""

from __future__ import annotations

import sqlite3

import pytest

from odt.db import BUSY_TIMEOUT_MS, applied_versions, open_db, write
from odt.db.migrate import migration_files


def test_migration_files_finds_0001_init():
    names = [path.name for path in migration_files()]
    assert names == ["0001_init.sql", "0002_reviews_cell_id.sql"]


def test_migrate_applies_and_records_once(conn: sqlite3.Connection):
    # The conn fixture already migrated; a second call applies nothing.
    assert applied_versions(conn) == ["0001_init", "0002_reviews_cell_id"]
    assert applied_versions(conn) == ["0001_init", "0002_reviews_cell_id"]
    tables = {
        str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert {
        "schema_migrations",
        "counters",
        "projects",
        "datasets",
        "rows",
        "columns",
        "column_versions",
        "hosts",
        "machines",
        "runs",
        "cells",
        "attempts",
        "reviews",
    } <= tables


def test_open_db_on_a_new_file_migrates(db_path):
    connection = open_db(db_path)
    try:
        assert applied_versions(connection) == ["0001_init", "0002_reviews_cell_id"]
        # The whole schema of 0001_init.sql is there, indexes included.
        indexes = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert "columns_name" in indexes
        assert "cells_run_status" in indexes
        assert "cells_run_seq" in indexes
    finally:
        connection.close()


def test_connect_sets_the_required_pragmas(conn: sqlite3.Connection):
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode) == "wal"
    foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    assert int(foreign_keys) == 1
    busy = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    assert int(busy) == BUSY_TIMEOUT_MS == 5000


def test_foreign_keys_are_enforced(conn: sqlite3.Connection):
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        conn.execute(
            "INSERT INTO cells (run_id, row_idx, column_id, column_version_id, status, updated_at)"
            " VALUES ('no-such-run', 0, 'no-such-column', 'no-version', 'pending', '2026-01-01T00:00:00')"
        )


def test_write_commits(db_path):
    connection = open_db(db_path)
    try:
        with write(connection):
            connection.execute(
                "INSERT INTO projects (id, name, mode, created_at, updated_at)"
                " VALUES ('p1', 'x', 'text', 't', 't')"
            )
        row = connection.execute("SELECT COUNT(*) FROM projects").fetchone()
        assert int(row[0]) == 1
    finally:
        connection.close()


def test_write_rolls_back_on_error(db_path):
    connection = open_db(db_path)
    try:
        with pytest.raises(RuntimeError):
            with write(connection):
                connection.execute(
                    "INSERT INTO projects (id, name, mode, created_at, updated_at)"
                    " VALUES ('p1', 'x', 'text', 't', 't')"
                )
                raise RuntimeError("boom")
        row = connection.execute("SELECT COUNT(*) FROM projects").fetchone()
        assert int(row[0]) == 0
    finally:
        connection.close()


def test_write_is_nestable(db_path):
    """An inner write() joins the outer transaction: one commit in total."""
    connection = open_db(db_path)
    try:
        with write(connection):
            connection.execute(
                "INSERT INTO projects (id, name, mode, created_at, updated_at)"
                " VALUES ('p1', 'x', 'text', 't', 't')"
            )
            with write(connection):
                connection.execute(
                    "INSERT INTO projects (id, name, mode, created_at, updated_at)"
                    " VALUES ('p2', 'y', 'text', 't', 't')"
                )
        count = connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        assert int(count) == 2
        assert not connection.in_transaction
    finally:
        connection.close()
