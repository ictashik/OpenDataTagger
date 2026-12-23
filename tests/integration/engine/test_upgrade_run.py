"""A run in progress on a database at 0004 goes on after the upgrade.

The database is written here as the 0004 build left it, row by row, so that no
newer code has a hand in it; the snapshot has the shape that build stored.
Synthetic data only.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import MODEL, cell_views, completions, finish

from odt.db import applied_versions, connect, migrate, repo_runs, repo_votes
from odt.db.migrate import migration_files
from odt.engine import open_database, run_summary
from odt.testing import FakeServer, LoopbackServer

CHECKER = "checker-model"
_AT = "2026-01-02T03:04:05+00:00"
_OLD = ("0001", "0002", "0003", "0004")
_ROWS = 3
_COLUMNS: list[dict[str, Any]] = [
    {"name": "kind", "prompt": "Kind of {note}?", "type": "category", "options": ["x", "y"]},
    {"name": "short", "prompt": "Summarise, given {kind}.", "type": "text", "options": []},
    {
        "name": "checked",
        "prompt": "Is it fine?",
        "type": "bool",
        "options": [],
        "extra": {"quality": {"verify": {"by": [CHECKER]}}},
    },
]


def _spec(column: dict[str, Any]) -> dict[str, Any]:
    unset = dict.fromkeys(
        ("minimum", "maximum", "json_schema", "context", "condition", "max_tokens")
    )
    return {**unset, "explain": True, "think": "off", "temperature": 0.0, "extra": {}, **column}


def _insert(conn: sqlite3.Connection, table: str, **values: object) -> int:
    names, marks = ", ".join(values), ", ".join("?" * len(values))
    found = conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", tuple(values.values()))
    assert found.lastrowid is not None
    return found.lastrowid


def _answered(model: str) -> dict[str, Any]:
    return {
        "machine_id": "m1",
        "machine_name": "local",
        "served_model": model,
        "prompt_tokens": 11,
        "completion_tokens": 7,
        "elapsed_ms": 123,
    }


def _old_database(path: Path, scripts: Path, url: str) -> dict[tuple[int, str], str]:
    """A full run part way: row 0 done, row 1 with one cell done, one leased by
    the engine that was stopped and one answered but not yet verified, row 2 not
    begun. Returns the values the old build stored."""
    scripts.mkdir()
    for script in migration_files():
        if script.name.startswith(_OLD):
            shutil.copy(script, scripts / script.name)
    conn = connect(path)
    try:
        migrate(conn, scripts)
        _insert(conn, "hosts", id="h1", name="local", kind="ollama", base_url=url,
                settings='{"max_concurrency": 1}', enabled=1, created_at=_AT)  # fmt: skip
        _insert(conn, "machines", id="m1", host_id="h1", name="local", trusted=1, drained=0,
                healthy=1, slots=1, models=json.dumps([MODEL, CHECKER]), context_length=32768,
                version="0", seen_at=_AT)  # fmt: skip
        _insert(conn, "projects", id="p1", name="synthetic", mode="text", created_at=_AT,
                updated_at=_AT)  # fmt: skip
        _insert(conn, "datasets", id="d1", project_id="p1", filename="synthetic.csv",
                columns='["note"]', row_count=_ROWS, sha256="0" * 64, created_at=_AT)  # fmt: skip
        for idx in range(_ROWS):
            data = json.dumps({"note": f"synthetic note {idx}"})
            _insert(conn, "rows", dataset_id="d1", idx=idx, data=data)
        frozen = []
        for position, column in enumerate(_COLUMNS):
            column_id, version_id = f"c{position}", f"v{position}"
            _insert(conn, "columns", id=column_id, project_id="p1", name=column["name"],
                    position=position)  # fmt: skip
            _insert(conn, "column_versions", id=version_id, column_id=column_id, version=1,
                    spec=json.dumps(_spec(column)), created_at=_AT)  # fmt: skip
            frozen.append(
                {"column_id": column_id, "column_version_id": version_id, "spec": _spec(column)}
            )
        snapshot = {
            "columns": frozen,
            "context_columns": None,
            "models": [MODEL],
            "machine_ids": ["m1"],
            "timeout_s": 300.0,
            "max_tries": 3,
            "prompt_format": 2,
        }
        _insert(conn, "runs", id="r1", project_id="p1", dataset_id="d1", number=1,
                status="running", snapshot=json.dumps(snapshot), created_at=_AT,
                started_at=_AT)  # fmt: skip

        done = {(0, "c0"): "x", (0, "c1"): "kept text", (0, "c2"): "yes", (1, "c0"): "y"}
        for idx in range(_ROWS):
            for position in range(len(_COLUMNS)):
                column_id = f"c{position}"
                value = done.get((idx, column_id))
                leased = idx == 1 and value is None
                cell = _insert(
                    conn,
                    "cells",
                    run_id="r1",
                    row_idx=idx,
                    column_id=column_id,
                    column_version_id=f"v{position}",
                    status="done" if value else "leased" if leased else "pending",
                    value=value,
                    lease_expires_at=1.0 if leased else None,
                    seq=idx * len(_COLUMNS) + position + 1,
                    updated_at=_AT,
                    **(_answered(MODEL) if value else {}),
                )
                if (idx, column_id) == (1, "c2"):  # answered, the verdict still to come
                    _insert(conn, "votes", cell_id=cell, role="answer", value="no",
                            explanation="because", created_at=_AT, **_answered(MODEL))  # fmt: skip
        _insert(conn, "counters", name="cell_seq", value=_ROWS * len(_COLUMNS))
        return done
    finally:
        conn.close()


@pytest.fixture
def server() -> Iterator[tuple[FakeServer, str]]:
    fake = FakeServer(mode="ollama")
    fake.model_tags = [MODEL, CHECKER]
    fake.context_length = 32768
    fake.honour_schema = True
    running = LoopbackServer(fake)
    url = running.start()
    try:
        yield fake, url
    finally:
        running.kill()


async def test_a_run_in_progress_at_0004_finishes_after_the_upgrade(
    tmp_path: Path, data_dir: Path, server: tuple[FakeServer, str]
) -> None:
    fake, url = server
    data_dir.mkdir()
    done = _old_database(data_dir / "odt.sqlite3", tmp_path / "old", url)

    conn = open_database(data_dir)  # as the next start does
    try:
        assert applied_versions(conn) == [script.stem for script in migration_files()]
        run = repo_runs.get_run(conn, "r1")
        assert run is not None
        assert (run.sample_rows, run.sample_seed, run.seeds_from, run.start_after) == (None,) * 4

        await finish(data_dir, "r1")

        assert run_summary(conn, "r1").status == "finished"
        views = cell_views(conn, "r1")
        assert [view.status for view in views] == ["done"] * (_ROWS * len(_COLUMNS))
        values = {(view.row_idx, view.column_id): view.value for view in views}
        assert {key: values[key] for key in done} == done
        assert values[(1, "c2")] == "no"  # the old build's answer, now verified
        [half] = [v for v in views if (v.row_idx, v.column_id) == (1, "c2")]
        assert [vote.role for vote in repo_votes.list_for_cell(conn, half.id)] == [
            "answer",
            "verdict",
        ]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()

    # Only what was open is asked for. A verdict now thinks at "low" whatever
    # the column says, unless the verify setting says otherwise (§20).
    sent = [request.json_body() for request in completions(fake)]
    asked = sorted((body["model"], body["reasoning_effort"], body["max_tokens"]) for body in sent)
    assert asked == [(CHECKER, "low", 8000)] * 2 + [(MODEL, "none", 1024)] * 4
