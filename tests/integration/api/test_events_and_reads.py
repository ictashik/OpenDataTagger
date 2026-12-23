"""Live events (§11), I5 over every GET, and the size the grid has to cope with."""

from __future__ import annotations

import re
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from api_helpers import ADMIN, Api, live_server, read_events
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odt.api.state import DB_FILENAME
from odt.contracts import ColumnSpec
from odt.db import (
    connect,
    repo_cells,
    repo_columns,
    repo_datasets,
    repo_images,
    repo_projects,
    write,
)
from odt.engine import create_run

BEARER = {"Authorization": f"Bearer {ADMIN}"}


def paused_or_waiting_run(api: Api, rows: int) -> tuple[str, str]:
    """A run with every cell pending; no engine is running to move it."""
    data = b"text\n" + b"".join(b"note %d\n" % i for i in range(rows))
    project_id = api.project(data=data)
    api.column(project_id, "topic")
    run = api.ok("POST", f"/api/projects/{project_id}/runs", json={"models": ["m"]})
    return project_id, run["id"]


def cell_events(url: str, run_id: str, count: int, **kwargs: Any) -> list[tuple[int, list[Any]]]:
    """Read the stream until ``count`` cells have come, then hang up."""
    found: list[tuple[int, list[Any]]] = []
    path = f"{url}/api/runs/{run_id}/events"
    headers = {**BEARER, **kwargs.pop("headers", {})}
    with httpx.stream("GET", path, headers=headers, timeout=10, **kwargs) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "content-encoding" not in response.headers
        for name, event_id, data in read_events(response):
            if name == "cells":
                assert event_id == str(data["seq"]) == str(data["cells"][-1]["seq"])
                found.append((data["seq"], data["cells"]))
                if sum(len(cells) for _, cells in found) >= count:
                    break
    return found


def test_events_resume_from_last_event_id_without_gaps(app: FastAPI, api: Api) -> None:
    _, run_id = paused_or_waiting_run(api, 1200)
    with live_server(app) as url:
        first = cell_events(url, run_id, 500)
        assert [len(cells) for _, cells in first] == [500]  # at most 500 a message
        cursor = first[-1][0]
        # The header wins over ?since=: a browser reconnects with the old URL.
        rest = cell_events(
            url, run_id, 700, params={"since": 0}, headers={"Last-Event-ID": str(cursor)}
        )
        assert [len(cells) for _, cells in rest] == [500, 200]
        ids = [cell["id"] for _, cells in first + rest for cell in cells]
        assert len(ids) == len(set(ids)) == 1200

        api.ok("POST", f"/api/runs/{run_id}/stop")  # changes made while away
        changed = cell_events(url, run_id, 1200, params={"since": rest[-1][0]})
        cells = [cell for _, batch in changed for cell in batch]
        assert {cell["id"] for cell in cells} == set(ids)
        assert {cell["status"] for cell in cells} == {"cancelled"}


def test_a_summary_comes_every_second_and_new_changes_follow(app: FastAPI, api: Api) -> None:
    _, run_id = paused_or_waiting_run(api, 3)
    with live_server(app) as url:
        path = f"{url}/api/runs/{run_id}/events"
        with httpx.stream("GET", path, headers=BEARER, timeout=10) as response:
            events = read_events(response)
            summaries: list[float] = []
            for name, event_id, data in events:
                if name == "summary":
                    assert event_id is None or event_id.isdigit()
                    assert data["id"] == run_id and data["counts"]["total"] == 3
                    summaries.append(time.monotonic())
                    if len(summaries) == 2:
                        break
            assert 0.5 < summaries[1] - summaries[0] < 3
            api.ok("POST", f"/api/runs/{run_id}/stop")
            batch = next(data for name, _, data in events if name == "cells")
            assert {cell["status"] for cell in batch["cells"]} == {"cancelled"}


def test_the_server_stops_while_a_page_is_listening(data_dir: Path) -> None:
    """``odt serve`` for real: starts, serves, and Ctrl-C ends it."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    script = (
        "import argparse, sys\n"
        "from odt.api import serve\n"
        "parser = argparse.ArgumentParser()\n"
        "serve.add_parser(parser.add_subparsers())\n"
        "args = parser.parse_args(sys.argv[1:])\n"
        "sys.exit(args.func(args))\n"
    )
    server = subprocess.Popen(
        [sys.executable, "-c", script, "serve", "--port", str(port)],
        stderr=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while True:
            try:
                httpx.get(f"{url}/api/status", headers=BEARER, timeout=1)
                break
            except httpx.TransportError:
                assert server.poll() is None and time.monotonic() < deadline
                time.sleep(0.05)
        with httpx.Client(base_url=url, headers=BEARER, timeout=10) as client:
            api = Api(client)  # type: ignore[arg-type]
            _, run_id = paused_or_waiting_run(api, 3)
            assert api.ok("GET", "/api/status")["engine_running"] is True
            with client.stream("GET", f"/api/runs/{run_id}/events") as response:
                events = read_events(response)
                next(events)
                server.send_signal(signal.SIGINT)
                list(events)  # the stream ends by itself
        _, errors = server.communicate(timeout=15)
    finally:
        if server.poll() is None:
            server.kill()
            server.communicate()
    assert server.returncode == 0, errors
    assert f"OpenDataTagger on {url}" in errors
    assert "Traceback" not in errors


# --- I5 ----------------------------------------------------------------------------


def everything(database: Path) -> dict[str, list[tuple[Any, ...]]]:
    conn = sqlite3.connect(database)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}
    finally:
        conn.close()


def test_i5_no_get_changes_anything(app: FastAPI, api: Api, data_dir: Path) -> None:
    host = api.ok(
        "POST",
        "/api/hosts",
        json={"name": "h", "kind": "ollama", "base_url": "http://127.0.0.1:1"},
    )
    project_id, run_id = paused_or_waiting_run(api, 4)
    conn = connect(data_dir / DB_FILENAME)
    try:
        first, second = repo_cells.ready_pending_cells(conn, run_id, limit=2)
        repo_cells.lease(conn, run_id, first.id, lease_seconds=60)
        repo_cells.lease(conn, run_id, second.id, lease_seconds=-60)  # an expired lease
        picture = data_dir / "files" / project_id / "images" / "synthetic.png"
        picture.parent.mkdir(parents=True)
        picture.write_bytes(b"synthetic")
        repo_images.add(  # something for the file route to serve
            conn,
            image_id="synthetic",
            cell_id=first.id,
            file=picture.relative_to(data_dir).as_posix(),
            seed=1,
            params={},
            machine_id="m",
            machine_name="m",
            served_model="m",
            elapsed_ms=1,
        )
    finally:
        conn.close()
    assert api.ok("POST", f"/api/runs/{run_id}/pause")["status"] == "paused"
    [column] = api.ok("GET", f"/api/projects/{project_id}/columns")
    api.ok(
        "POST",
        f"/api/projects/{project_id}/gold",
        json={"column_id": column["id"], "labels": [{"row": 0, "value": "a"}]},
    )
    arena = api.ok(
        "POST",
        f"/api/projects/{project_id}/arenas",
        json={"column_id": column["id"], "contenders": [{"models": ["m"]}]},
    )
    # A pull for the job route to report: it fails at once, nothing listening there.
    pull = api.ok("POST", f"/api/hosts/{host['id']}/models/pull", json={"name": "m"})
    before = everything(data_dir / DB_FILENAME)

    ids = {"project_id": project_id, "run_id": run_id, "cell_id": str(first.id)}
    ids["arena_id"] = arena["id"]
    ids["job"] = pull["id"]
    ids["image_id"] = "synthetic"
    queries = {
        "/api/projects/{project_id}/gold": f"?column_id={column['id']}",
        "/api/projects/{project_id}/gold/queue": f"?column_id={column['id']}",
        "/api/runs/{run_id}/cells": "?row_from=0&row_to=99",
        "/api/runs/{run_id}/export": "?format=csv&provenance=1",
    }
    paths = [path for path, ops in app.openapi()["paths"].items() if "get" in ops]
    assert "/api/runs/{run_id}/events" in paths and len(paths) >= 11
    with live_server(app) as url, httpx.Client(base_url=url, headers=BEARER, timeout=10) as http:
        for path in paths:
            target = re.sub(r"\{(\w+)\}", lambda m: ids.get(m[1], host["id"]), path)
            target += queries.get(path, "")
            if path.endswith("/events"):
                with http.stream("GET", target) as response:
                    events = read_events(response)
                    assert {next(events)[0], next(events)[0]} == {"cells", "summary"}
            else:
                response = http.get(target)
                assert response.status_code == 200, (target, response.text)
        http.get("/")
    assert everything(data_dir / DB_FILENAME) == before


def test_i5_a_get_cannot_write(app: FastAPI, client: TestClient) -> None:
    with app.state.odt.db(readonly=True) as conn:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            repo_projects.create(conn, "never")


# --- size ---------------------------------------------------------------------------


def test_200_rows_of_a_100000_row_run_come_quickly(
    client: TestClient, data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    conn = connect(data_dir / DB_FILENAME)
    try:
        with write(conn):
            project = repo_projects.create(conn, "large")
            dataset = repo_datasets.create_dataset(
                conn, project.id, "large.csv", ["note"], 100_000, "0" * 64
            )
            repo_datasets.insert_rows(
                conn, dataset.id, [{"note": f"synthetic {i}"} for i in range(100_000)]
            )
            for position, name in enumerate(("first", "second")):
                spec = ColumnSpec(name=name, prompt="p")
                repo_columns.create_column(conn, project.id, name, position, spec)
        run_id = create_run(conn, project.id, models=["m"]).run_id
        # Some failures, so that "blocked" has work to do.
        for cell in repo_cells.ready_pending_cells(conn, run_id, limit=100):
            repo_cells.lease(conn, run_id, cell.id, lease_seconds=60)
            repo_cells.fail_cell(conn, cell.id, error="synthetic")
    finally:
        conn.close()
    timings = {}
    for first in (0, 50_000, 99_800):
        started = time.perf_counter()
        response = client.get(f"/api/runs/{run_id}/cells?row_from={first}&row_to={first + 199}")
        timings[first] = time.perf_counter() - started
        assert response.status_code == 200 and len(response.json()) == 400
    started = time.perf_counter()
    assert client.get(f"/api/runs/{run_id}").status_code == 200
    summary_s = time.perf_counter() - started
    with capsys.disabled():
        shown = ", ".join(f"rows {k}+: {v * 1000:.0f} ms" for k, v in timings.items())
        print(f"\nGET cells, 200 rows of 100,000 x 2: {shown}; summary {summary_s * 1000:.0f} ms")
    assert max(timings.values()) < 2.0
