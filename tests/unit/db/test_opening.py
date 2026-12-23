"""Opening the database while another process uses it, and leaving it usable
after an error (DESIGN §5: the CLI and the server both write)."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

import pytest

from odt.db import connect, open_db, write
from odt.db import repo_projects as projects


def test_connect_waits_for_a_lock_instead_of_failing_on_the_journal_mode(tmp_path: Path) -> None:
    """Two processes opening a new database at once: the mode change reports
    "locked" without calling the busy handler, and one of them crashed."""
    path = tmp_path / "odt.sqlite3"
    holder = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("CREATE TABLE other (x)")

    def release() -> None:
        time.sleep(0.3)
        holder.execute("COMMIT")

    thread = threading.Thread(target=release)
    thread.start()
    try:
        conn = connect(path)
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]) == "wal"
        conn.close()
    finally:
        thread.join()
        holder.close()


def test_a_failed_commit_leaves_no_transaction_open(db_path: Path) -> None:
    """An open transaction would swallow every later write() without a commit."""
    conn = open_db(db_path)
    with pytest.raises(sqlite3.IntegrityError):
        with write(conn):
            conn.execute("PRAGMA defer_foreign_keys=ON")
            conn.execute(
                "INSERT INTO datasets VALUES ('d', 'no-such-project', 'f', '[]', 0, 's', 't')"
            )
    assert not conn.in_transaction
    created = projects.create(conn, "after")
    other = open_db(db_path)
    assert projects.get(other, created.id) is not None
    other.close()
    conn.close()


def test_opening_a_migrated_database_does_not_wait_for_a_writer(db_path: Path) -> None:
    conn = open_db(db_path)
    with write(conn):
        projects.create(conn, "busy")
        started = time.monotonic()
        other = open_db(db_path)
        assert time.monotonic() - started < 1.0
        assert projects.list_projects(other) == []  # not committed yet
        other.close()
    conn.close()
