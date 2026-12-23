"""Migration runner and connection factory (DESIGN §5)."""

from __future__ import annotations

import multiprocessing
import sqlite3

import pytest

from odt.db import BUSY_TIMEOUT_MS, applied_versions, connect, migrate, open_db, write
from odt.db.migrate import migration_files

_VERSIONS = [
    "0001_init",
    "0002_reviews_cell_id",
    "0003_query_indexes",
    "0004_trust",
    "0005_images",
    "0006_reference",
    "0007_schedule",
    "0008_thinking",
    "0009_sample_seed",
]


def test_migration_files_finds_0001_init():
    names = [path.name for path in migration_files()]
    assert names == [
        "0001_init.sql",
        "0002_reviews_cell_id.sql",
        "0003_query_indexes.sql",
        "0004_trust.sql",
        "0005_images.sql",
        "0006_reference.sql",
        "0007_schedule.sql",
        "0008_thinking.sql",
        "0009_sample_seed.sql",
    ]


def test_migrate_applies_and_records_once(conn: sqlite3.Connection):
    # The conn fixture already migrated; a second call applies nothing.
    assert applied_versions(conn) == _VERSIONS
    assert applied_versions(conn) == _VERSIONS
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
        "votes",
        "gold",
        "arenas",
        "images",
        "node_positions",
        "reference_files",
        "reference_chunks",
    } <= tables


def test_open_db_on_a_new_file_migrates(db_path):
    connection = open_db(db_path)
    try:
        assert applied_versions(connection) == _VERSIONS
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


def test_a_migration_that_fails_halfway_rolls_back_and_is_retried(tmp_path):
    """Review finding: the script ran in autocommit, so a failure halfway left
    a half-applied schema behind and every later open raised ``table ...
    already exists``, although the docstring says it is retried. Each migration
    and its bookkeeping row now share one BEGIN IMMEDIATE."""
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    broken = migrations / "0001_broken.sql"
    broken.write_text(
        "CREATE TABLE good (id TEXT PRIMARY KEY);\n"
        "\n"
        "CREATE TABLE bad (\n",  # unterminated: the script fails halfway
        encoding="utf-8",
    )
    connection = connect(tmp_path / "odt.sqlite3")
    try:
        with pytest.raises(sqlite3.OperationalError, match="incomplete input"):
            migrate(connection, migrations)
        # The half-applied script rolled back completely: nothing recorded,
        # nothing created.
        assert applied_versions(connection) == []
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "good" not in tables
        # Fix the file: the next open retries and succeeds.
        broken.write_text("CREATE TABLE good (id TEXT PRIMARY KEY);\n", encoding="utf-8")
        assert migrate(connection, migrations) == ["0001_broken"]
        tables = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "good" in tables
        assert applied_versions(connection) == ["0001_broken"]
    finally:
        connection.close()


def _open_and_record(db_path: str, index: int, queue: object) -> None:
    """One process: open the database, prove it is usable with a write, report.

    Module-level and picklable by reference, like the seq-concurrency test: the
    spawn child imports this module by name.
    """
    try:
        connection = open_db(db_path)
        try:
            versions = applied_versions(connection)
            with write(connection):
                connection.execute(
                    "INSERT INTO projects (id, name, mode, created_at, updated_at)"
                    " VALUES (?, 'x', 'text', 't', 't')",
                    (f"p-{index}",),
                )
            queue.put((versions, index))  # type: ignore[attr-defined]
        finally:
            connection.close()
    except BaseException as exc:  # pragma: no cover — surfaced in the parent
        queue.put(exc)  # type: ignore[attr-defined]
        raise


def test_twenty_processes_opening_a_new_database_at_once(tmp_path):
    """Review finding: two processes opening a new database at once — one
    crashed in 19 of 20 tries. §5 says the CLI and the server both write, so
    the version check must hold across processes: they serialise on the write
    lock, and exactly one migration run lands."""
    db_path = tmp_path / "odt.sqlite3"
    n = 20
    ctx = multiprocessing.get_context("spawn")  # never fork: CI and macOS alike
    queue: multiprocessing.Queue = ctx.Queue()
    processes = [
        ctx.Process(target=_open_and_record, args=(str(db_path), index, queue))
        for index in range(n)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=120)
        assert not process.is_alive(), "opener process hung"
    assert [process.exitcode for process in processes] == [0] * n, "an opener failed"

    results = []
    for _ in range(n):
        item = queue.get(timeout=30)
        if isinstance(item, BaseException):  # pragma: no cover — from a worker
            raise item
        results.append(item)
    # Every opener saw the same, fully applied schema.
    assert all(versions == _VERSIONS for versions, _ in results)
    # And every write landed: the bookkeeping table holds one row per version.
    connection = open_db(db_path)
    try:
        assert applied_versions(connection) == _VERSIONS
        count = connection.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
        assert int(count) == n
    finally:
        connection.close()
