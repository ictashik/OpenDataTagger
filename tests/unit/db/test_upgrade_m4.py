"""Upgrading a database that is in use to the M4 schema (0005 to 0007), and on.

0005 drops and rebuilds ``hosts``, which ``machines`` references with ``ON
DELETE CASCADE``. So a database at the previous schema is filled in every table,
upgraded, and compared row by row; and the upgrade is broken after each of its
statements, to prove that nothing of it is left behind. Synthetic data only.
"""

from __future__ import annotations

import shutil
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from odt.db import applied_versions, connect, migrate, open_db, repo_cells, repo_fleet, repo_runs
from odt.db.migrate import _split_statements, migration_files

_OLD = ["0001_init", "0002_reviews_cell_id", "0003_query_indexes", "0004_trust"]
_NEW = ["0005_images", "0006_reference", "0007_schedule", "0008_thinking", "0009_sample_seed"]
_AT = "2026-01-02T03:04:05+00:00"
#: What each upgraded table gains; the rows that were there hold NULL in it.
_ADDED = {
    "cells": {"seed", "sources"},
    "runs": {"seeds_from", "start_after", "sample_seed"},
    "machines": {"hours"},
    "attempts": {"thinking", "thinking_chars"},
}


def _scripts(directory: Path, versions: list[str]) -> Path:
    directory.mkdir()
    for path in migration_files():
        if path.stem in versions:
            shutil.copy(path, directory / path.name)
    return directory


def _insert(conn: sqlite3.Connection, table: str, **values: object) -> int:
    names, marks = ", ".join(values), ", ".join("?" * len(values))
    found = conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(values.values()))
    assert found.lastrowid is not None
    return found.lastrowid


def _fill(conn: sqlite3.Connection) -> None:
    """At least two rows in every table of the previous schema, with the links
    between them: hosts to machines, cells to attempts, votes and reviews."""
    _insert(conn, "counters", name="cell_seq", value=42)
    _insert(conn, "counters", name="other", value=7)
    for host, kind in (("h1", "ollama"), ("h2", "router"), ("h3", "ollama")):
        _insert(
            conn,
            "hosts",
            id=host,
            name=f"host-{host}",
            kind=kind,
            base_url="http://127.0.0.1:1",
            settings='{"max_concurrency": 3}',
            enabled=0 if host == "h3" else 1,
            created_at=_AT,
        )
    for machine, host, trusted, drained in (
        ("m1", "h1", 1, 0),
        ("m2", "h2", 1, 1),
        ("m3", "h2", 0, 0),
    ):
        _insert(
            conn,
            "machines",
            id=machine,
            host_id=host,
            name=f"box-{machine}",
            trusted=trusted,
            drained=drained,
            healthy=1,
            slots=4,
            models='["synthetic:1b"]',
            context_length=None if machine == "m3" else 8192,
            version="0.1",
            seen_at=_AT,
        )
    for project in ("p1", "p2"):
        _insert(
            conn,
            "projects",
            id=project,
            name=f"project {project}",
            mode="image" if project == "p2" else "text",
            context_columns='["note"]',
            allowed_machines='["m1", "m2"]',
            created_at=_AT,
            updated_at=_AT,
        )
        data, column = f"d-{project}", f"c-{project}"
        _insert(
            conn,
            "datasets",
            id=data,
            project_id=project,
            filename="synthetic.csv",
            columns='["note"]',
            row_count=6,
            sha256="0" * 64,
            created_at=_AT,
        )
        for idx in range(6):
            _insert(conn, "rows", dataset_id=data, idx=idx, data=f'{{"note": "{idx}"}}')
        _insert(conn, "columns", id=column, project_id=project, name="mood", position=0)
        _insert(
            conn,
            "column_versions",
            id=f"v-{project}",
            column_id=column,
            version=1,
            spec='{"name": "mood", "prompt": "Mood?", "extra": {"NodeX": "1", "NodeY": "2"}}',
            created_at=_AT,
        )
        arena = f"a-{project}"
        _insert(
            conn,
            "arenas",
            id=arena,
            project_id=project,
            column_id=column,
            dataset_id=data,
            rows="[0, 1]",
            gold="{}",
            created_at=_AT,
        )
        for number, in_arena in ((1, None), (2, arena)):
            _fill_run(conn, project, data, column, number, in_arena)
        for idx, source in ((0, "human"), (1, "agent")):
            _insert(
                conn,
                "gold",
                column_id=column,
                dataset_id=data,
                row_idx=idx,
                value="calm",
                source=source,
                updated_at=_AT,
            )


def _fill_run(
    conn: sqlite3.Connection,
    project: str,
    data: str,
    column: str,
    number: int,
    arena: str | None,
) -> None:
    run = f"r{number}-{project}"
    _insert(
        conn,
        "runs",
        id=run,
        project_id=project,
        dataset_id=data,
        number=number,
        status="waiting",
        wait_reason="synthetic reason",
        snapshot="{}",
        priority=3,
        sample_rows=None,
        created_at=_AT,
        started_at=_AT,
        arena_id=arena,
        arena_label="one" if arena else None,
    )
    answered = {
        "machine_id": "m1",
        "machine_name": "box-m1",
        "served_model": "synthetic:1b",
        "prompt_tokens": 11,
        "completion_tokens": 7,
        "elapsed_ms": 123,
    }
    for idx, status in enumerate(("pending", "leased", "done", "skipped", "failed", "cancelled")):
        cell = _insert(
            conn,
            "cells",
            run_id=run,
            row_idx=idx,
            column_id=column,
            column_version_id=f"v-{project}",
            status="leased" if status == "done" else status,
            value="N/A" if status == "skipped" else None,
            tries=1,
            error="synthetic error" if status == "failed" else None,
            lease_expires_at=1.5 if status == "leased" else None,
            seq=idx,
            updated_at=_AT,
        )
        _insert(
            conn,
            "attempts",
            cell_id=cell,
            host_id="h1",
            served_by="box-m1",
            model="synthetic:1b",
            started_at=_AT,
            elapsed_ms=9,
            outcome="ok" if status == "done" else "timeout",
            prompt_tokens=11,
            completion_tokens=7,
        )
        if status == "done":  # a vote needs a leased cell
            _insert(
                conn,
                "votes",
                cell_id=cell,
                role="answer",
                value="calm",
                explanation="because",
                sure=1,
                created_at=_AT,
                **answered,
            )
            names = ", ".join(f"{name} = ?" for name in answered)
            conn.execute(
                f"UPDATE cells SET status = 'done', value = 'calm', explanation = 'because',"
                f" flag = 'look', escalated = 1, {names} WHERE id = ?",
                (*answered.values(), cell),
            )
            _insert(conn, "reviews", cell_id=cell, action="edit", value="glad", created_at=_AT)
        if status == "skipped":
            _insert(conn, "reviews", cell_id=cell, action="accept", created_at=_AT)


def _tables(conn: sqlite3.Connection) -> list[str]:
    found = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
    return [str(row[0]) for row in found if row[0] != "schema_migrations"]


def _rows(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    found = [dict(row) for row in conn.execute(f"SELECT * FROM {table}")]
    return sorted(found, key=repr)


def _snapshot(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    return {table: _rows(conn, table) for table in _tables(conn)}


def _schema(conn: sqlite3.Connection) -> list[tuple[str, str, str | None]]:
    found = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name")
    return [(str(row[0]), str(row[1]), row[2]) for row in found]


def _assert_kept(conn: sqlite3.Connection, before: dict[str, list[dict[str, Any]]]) -> None:
    """Every row of every table is there, with every value it had."""
    for table, rows in before.items():
        added = _ADDED.get(table, set())
        now = _rows(conn, table)
        assert all(row[name] is None for row in now for name in added if name in row), table
        kept = sorted(({k: v for k, v in row.items() if k not in added} for row in now), key=repr)
        assert kept == rows, table


@pytest.fixture
def old(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """A database as M3 left it, in use."""
    conn = connect(tmp_path / "odt.sqlite3")
    try:
        assert migrate(conn, _scripts(tmp_path / "old", _OLD)) == _OLD
        _fill(conn)
        assert all(len(rows) >= 2 for rows in _snapshot(conn).values())
        yield conn
    finally:
        conn.close()


def test_upgrading_keeps_every_row_of_every_table(old: sqlite3.Connection) -> None:
    before = _snapshot(old)

    assert migrate(old) == _NEW

    _assert_kept(old, before)
    assert {"images", "node_positions", "reference_files", "reference_chunks"} <= set(_tables(old))
    assert not {"hosts_keep", "machines_keep"} & set(_tables(old))
    assert old.execute("PRAGMA foreign_key_check").fetchall() == []
    assert [tuple(row) for row in old.execute("PRAGMA integrity_check")] == [("ok",)]
    # The repositories read what was there.
    assert [m.trusted for m in repo_fleet.list_machines(old)] == [True, True, False]
    assert [h.kind for h in repo_fleet.list_hosts(old)] == ["ollama", "router", "ollama"]
    run = old.execute("SELECT id FROM runs WHERE arena_id IS NULL ORDER BY id").fetchone()
    assert repo_cells.status_counts(old, str(run[0]))["done"] == 1


def test_the_rebuilt_hosts_table_takes_sd_and_keeps_its_rules(old: sqlite3.Connection) -> None:
    migrate(old)

    repo_fleet.add_host(old, "pictures", "sd", "http://127.0.0.1:1")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        repo_fleet.add_host(old, "other", "vllm", "http://127.0.0.1:1")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        repo_fleet.add_host(old, "host-h1", "ollama", "http://127.0.0.1:1")
    [target] = [row["table"] for row in old.execute("PRAGMA foreign_key_list(machines)")]
    assert target == "hosts"
    repo_fleet.delete_host(old, "h2")  # its machines still go with it
    assert [machine.id for machine in repo_fleet.list_machines(old)] == ["m1"]


def test_the_new_triggers_and_the_old_one_act_on_a_re_run(old: sqlite3.Connection) -> None:
    migrate(old)
    cell = old.execute("SELECT id FROM cells WHERE status = 'done' LIMIT 1").fetchone()[0]
    old.execute("UPDATE cells SET sources = '[\"a\"]' WHERE id = ?", (cell,))
    _insert(
        old,
        "images",
        id="i1",
        cell_id=cell,
        file="files/p1/images/i1.png",
        seed=5,
        params="{}",
        machine_id="m1",
        machine_name="box-m1",
        served_model="synthetic",
        elapsed_ms=1,
        created_at=_AT,
    )

    assert repo_cells.rerun_cell(old, cell) is not None

    row = old.execute("SELECT sources, flag, escalated FROM cells WHERE id = ?", (cell,))
    assert tuple(row.fetchone()) == (None, None, 0)
    assert old.execute("SELECT current FROM images").fetchone()[0] == 0
    assert old.execute("SELECT COUNT(*) FROM votes WHERE cell_id = ?", (cell,)).fetchone()[0] == 0


def _breaks() -> list[tuple[str, int]]:
    """``(version, n)``: fail after the n-th statement of that migration."""
    return [
        (path.stem, n)
        for path in migration_files()
        if path.stem in _NEW
        for n in range(1, len(_split_statements(path.read_text(encoding="utf-8"))) + 1)
    ]


@pytest.mark.parametrize("version,after", _breaks())
def test_a_migration_that_fails_part_way_leaves_the_database_as_it_was(
    old: sqlite3.Connection, tmp_path: Path, version: str, after: int
) -> None:
    broken = _scripts(tmp_path / "broken", _OLD + _NEW)
    [script] = broken.glob(f"{version}.sql")
    statements = _split_statements(script.read_text(encoding="utf-8"))
    statements.insert(after, "INSERT INTO no_such_table VALUES (1);")
    script.write_text("\n".join(statements) + "\n", encoding="utf-8")
    before, schema = _snapshot(old), _schema(old)
    earlier = _NEW[: _NEW.index(version)]

    with pytest.raises(sqlite3.OperationalError, match="no_such_table"):
        migrate(old, broken)

    assert applied_versions(old) == _OLD + earlier
    assert not old.in_transaction
    _assert_kept(old, before)
    if not earlier:  # the old database, to the letter
        assert _snapshot(old) == before
        assert _schema(old) == schema
    assert old.execute("PRAGMA foreign_key_check").fetchall() == []
    # The next start finishes the job, with the data.
    assert migrate(old) == _NEW[len(earlier) :]
    _assert_kept(old, before)


_DIE = """
import os, signal, sys
from pathlib import Path
from odt.db import connect
from odt.db.migrate import _split_statements

conn = connect(sys.argv[1])
conn.execute("BEGIN IMMEDIATE")
for statement in _split_statements(Path(sys.argv[2]).read_text(encoding="utf-8")):
    conn.execute(statement)
    if statement.rstrip().endswith("DROP TABLE hosts;"):
        os.kill(os.getpid(), signal.SIGKILL)
"""


def test_i6_a_process_killed_with_hosts_dropped_loses_nothing(
    old: sqlite3.Connection, tmp_path: Path
) -> None:
    before = _snapshot(old)
    [script] = [path for path in migration_files() if path.stem == "0005_images"]

    died = subprocess.run(
        [sys.executable, "-c", _DIE, str(tmp_path / "odt.sqlite3"), str(script)],
        capture_output=True,
        timeout=60,
    )

    assert died.returncode == -signal.SIGKILL, died.stderr
    again = open_db(tmp_path / "odt.sqlite3")  # as the next start does
    try:
        assert applied_versions(again) == _OLD + _NEW
        _assert_kept(again, before)
    finally:
        again.close()


def test_a_run_saved_before_the_upgrade_reads_after_it(tmp_path: Path) -> None:
    """The new columns of ``runs`` and ``machines`` read as unset."""
    conn = connect(tmp_path / "odt.sqlite3")
    try:
        migrate(conn, _scripts(tmp_path / "old", _OLD))
        _fill(conn)
        conn.execute(
            "UPDATE runs SET snapshot = ? WHERE id = 'r1-p1'",
            (
                '{"columns": [], "context_columns": null, "models": ["a"], "machine_ids": ["m1"],'
                ' "timeout_s": 300.0, "max_tries": 3, "prompt_format": 2}',
            ),
        )
        migrate(conn)
        run = repo_runs.get_run(conn, "r1-p1")
        assert run is not None and (run.seeds_from, run.start_after) == (None, None)
        assert [machine.hours for machine in repo_fleet.list_machines(conn)] == [None] * 3
    finally:
        conn.close()
