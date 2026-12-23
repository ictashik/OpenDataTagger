"""Runs from the API to the fake server and back (§6, §11). Loopback only."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from api_helpers import ADMIN, BASE_URL, Api
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odt.testing import FakeServer, serve

MODEL = "fake-model"


@pytest.fixture
def fake() -> Iterator[tuple[FakeServer, str]]:
    server = FakeServer(mode="ollama")
    server.honour_schema = True
    with serve(server) as url:
        yield server, url


@pytest.fixture
def working(app: FastAPI) -> Iterator[Api]:
    """A server with its engine, as ``odt serve`` runs it."""
    app.state.run_engine = True
    with TestClient(app, base_url=BASE_URL) as client:
        client.headers["Authorization"] = f"Bearer {ADMIN}"
        yield Api(client)


def add_host(api: Api, url: str, name: str = "local") -> dict[str, Any]:
    host = api.ok("POST", "/api/hosts", json={"name": name, "kind": "ollama", "base_url": url})
    probe = api.ok("POST", f"/api/hosts/{host['id']}/probe")
    assert probe["ok"], probe
    return probe["host"]


def two_columns(api: Api) -> tuple[str, str, str]:
    project_id = api.project()
    topic = api.column(project_id, "topic", type="category", options=["a", "b"])
    detail = api.column(project_id, "detail", prompt="Say more about {topic}.", context=["topic"])
    return project_id, topic["id"], detail["id"]


def start(api: Api, project_id: str, **body: Any) -> dict[str, Any]:
    body.setdefault("models", [MODEL])
    return api.ok("POST", f"/api/projects/{project_id}/runs", json=body)


def wait_for(api: Api, run_id: str, done: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
    deadline = time.monotonic() + 20
    while True:
        summary = api.ok("GET", f"/api/runs/{run_id}")
        if done(summary):
            return summary
        assert time.monotonic() < deadline, summary
        time.sleep(0.05)


def finished(summary: dict[str, Any]) -> bool:
    return summary["status"].startswith("finished")


def cells(api: Api, run_id: str) -> list[dict[str, Any]]:
    return api.ok("GET", f"/api/runs/{run_id}/cells?row_from=0&row_to=999")


def test_a_run_from_start_to_export(working: Api, fake: tuple[FakeServer, str]) -> None:
    api, client = working, working.client
    host = add_host(api, fake[1])
    assert [m["trusted"] for m in host["machines"]] == [True]  # loopback
    project_id, topic_id, detail_id = two_columns(api)

    run = start(api, project_id)
    assert (run["number"], run["counts"]["total"]) == (1, 6)
    run = wait_for(api, run["id"], finished)
    assert run["status"] == "finished" and run["counts"]["done"] == 6
    assert run["machines"][0]["name"] == "local"

    grid = cells(api, run["id"])
    assert len(grid) == 6
    assert all(c["machine"] == "local" and c["model"] == MODEL for c in grid)
    listed = api.ok("GET", f"/api/projects/{project_id}/runs")
    assert listed[0]["models"] == [MODEL] and listed[0]["counts"] == run["counts"]
    status = api.ok("GET", "/api/status")
    assert status["engine_running"] is True
    assert [(r["id"], r["attention"]) for r in status["runs"]] == [(run["id"], False)]
    assert api.ok("GET", f"/api/projects/{project_id}")["latest_run"]["status"] == "finished"

    cell = next(c for c in grid if c["column_id"] == topic_id and c["row_idx"] == 0)
    detail = api.ok("GET", f"/api/cells/{cell['id']}")
    assert detail["run_id"] == run["id"]
    assert [a["outcome"] for a in detail["attempts"]] == ["ok"]
    assert "Give the topic of first synthetic note." in detail["prompt"]["messages"][1]["content"]
    assert detail["prompt"]["schema"]["properties"]["answer"]["enum"] == ["a", "b"]

    preview = api.ok(
        "POST",
        f"/api/projects/{project_id}/preview",
        json={"column_id": detail_id, "row_idx": 0},
    )
    assert preview["missing"] == []
    assert f"Say more about {cell['value']}." in preview["messages"][1]["content"]

    # reviews never overwrite the answer (§5) and are checked against the type
    path = f"/api/cells/{cell['id']}/review"
    assert client.post(path, json={"action": "edit", "value": "zzz"}).status_code == 422
    assert client.post(path, json={"action": "edit"}).status_code == 422
    assert client.post(path, json={"action": "maybe"}).status_code == 422
    edited = api.ok("POST", path, json={"action": "edit", "value": "B"})
    assert (edited["value"], edited["effective_value"]) == (cell["value"], "b")
    assert edited["review"] == {"action": "edit", "value": "b"}
    assert edited["seq"] > cell["seq"]
    rejected = api.ok("POST", path, json={"action": "reject"})
    assert rejected["effective_value"] == ""
    assert api.ok("POST", path, json={"action": "accept"})["effective_value"] == cell["value"]

    export = client.get(f"/api/runs/{run['id']}/export?format=csv&provenance=1")
    assert export.status_code == 200
    header = export.text.splitlines()[0]
    assert header.startswith("text,kind,topic,topic_exp,topic_machine,topic_model,detail")
    assert "filename*=UTF-8''synthetic-run1.csv" in export.headers["content-disposition"]
    assert export.headers["x-odt-rows"] == "3" and export.headers["x-odt-unfinished"] == "0"
    for fmt in ("jsonl", "xlsx"):
        assert client.get(f"/api/runs/{run['id']}/export?format={fmt}").status_code == 200
    assert client.get(f"/api/runs/{run['id']}/export?format=pdf").status_code == 422

    again = api.ok("POST", f"/api/cells/{cell['id']}/rerun")
    assert again["status"] in ("pending", "leased", "done") and again["review"] is None
    run = wait_for(api, run["id"], finished)
    assert run["counts"]["done"] == 6

    for action in ("pause", "resume", "stop"):
        response = client.post(f"/api/runs/{run['id']}/{action}")
        assert response.status_code == 409, (action, response.text)
    assert api.ok("POST", f"/api/runs/{run['id']}/retry-failed")["status"] == "finished"


def test_a_failure_is_shown_and_an_edit_reopens_the_run(
    working: Api, fake: tuple[FakeServer, str]
) -> None:
    api, client = working, working.client
    server, url = fake
    add_host(api, url)
    project_id, topic_id, _ = two_columns(api)
    server.honour_schema = False
    server.reply_content = "not json"
    run = wait_for(api, start(api, project_id, sample_rows=1)["id"], finished)
    assert run["status"] == "finished_with_errors"
    assert (run["counts"]["failed"], run["counts"]["blocked"]) == (1, 1)
    assert api.ok("GET", "/api/status")["runs"][0]["attention"] is True
    for name in ("failed", "blocked"):
        found = api.ok("GET", f"/api/runs/{run['id']}/rows?filter={name}")
        assert found == {"total": 1, "row_idx": [0]}, name
    failed = next(c for c in cells(api, run["id"]) if c["status"] == "failed")
    assert failed["value"] is None and failed["error"]
    rejected = client.post(f"/api/cells/{failed['id']}/review", json={"action": "accept"})
    assert rejected.status_code == 409

    server.honour_schema = True
    api.ok("POST", f"/api/cells/{failed['id']}/review", json={"action": "edit", "value": "a"})
    run = wait_for(api, run["id"], lambda s: s["counts"]["done"] == 1 and finished(s))
    assert run["counts"]["blocked"] == 0

    server.honour_schema = False
    second = wait_for(api, start(api, project_id, sample_rows=1)["id"], finished)
    server.honour_schema = True
    api.ok("POST", f"/api/runs/{second['id']}/retry-failed")
    second = wait_for(api, second["id"], lambda s: s["counts"]["done"] == 2)
    assert second["number"] == 2


def test_control_of_a_run_that_is_not_moving(api: Api, client: TestClient) -> None:
    project_id, *_ = two_columns(api)
    run = start(api, project_id)
    path = f"/api/runs/{run['id']}"
    assert api.ok("POST", f"{path}/pause")["status"] == "paused"
    assert api.ok("POST", f"{path}/resume")["status"] == "running"
    stopped = api.ok("POST", f"{path}/stop")
    assert (stopped["status"], stopped["counts"]["cancelled"]) == ("stopped", 6)
    assert client.post(f"{path}/pause").status_code == 409
    resumed = api.ok("POST", f"{path}/resume")
    assert (resumed["status"], resumed["counts"]["pending"]) == ("running", 6)
    assert api.ok("GET", "/api/status")["engine_running"] is False
    assert client.delete(f"/api/projects/{project_id}").status_code == 409
    api.ok("POST", f"{path}/stop")
    assert client.delete(f"/api/projects/{project_id}").status_code == 204
    assert client.get(path).status_code == 404


def test_requests_that_cannot_be_carried_out(api: Api, client: TestClient) -> None:
    empty = api.project()
    path = f"/api/projects/{empty}/runs"
    assert client.post(path, json={"models": [MODEL]}).status_code == 422  # no columns
    assert client.post(path, json={"models": []}).status_code == 422
    assert client.post(path, json={"models": [MODEL], "sample_rows": 0}).status_code == 422
    assert client.post("/api/projects/nope/runs", json={"models": [MODEL]}).status_code == 404
    assert client.get("/api/projects/nope/runs").status_code == 404
    for suffix in ("", "/rows", "/cells?row_from=0&row_to=1", "/export", "/events"):
        assert client.get(f"/api/runs/nope{suffix}").status_code == 404, suffix
    for action in ("pause", "resume", "stop", "retry-failed"):
        assert client.post(f"/api/runs/nope/{action}").status_code == 404, action
    for number in ("12345", str(2**70)):
        assert client.get(f"/api/cells/{number}").status_code == 404
        assert client.post(f"/api/cells/{number}/rerun").status_code == 404
        review = client.post(f"/api/cells/{number}/review", json={"action": "accept"})
        assert review.status_code == 404
    api.column(empty, "topic")
    run = start(api, empty)
    for query in ("row_from=2&row_to=1", "row_from=0&row_to=1000", "row_from=-1&row_to=1"):
        assert client.get(f"/api/runs/{run['id']}/cells?{query}").status_code == 422, query
    assert client.get(f"/api/runs/{run['id']}/rows?filter=odd").status_code == 422


def test_probing(api: Api, client: TestClient, fake: tuple[FakeServer, str]) -> None:
    add_host(api, fake[1])
    dead = api.ok(
        "POST",
        "/api/hosts",
        json={"name": "dead", "kind": "ollama", "base_url": "http://127.0.0.1:1"},
    )
    result = api.ok("POST", f"/api/hosts/{dead['id']}/probe")
    assert result["ok"] is False and result["error"]
    assert client.post("/api/hosts/nope/probe").status_code == 404


def test_the_run_says_which_columns_were_cut_off(
    working: Api, fake: tuple[FakeServer, str]
) -> None:
    api = working
    add_host(api, fake[1])
    fake[0].finish_reason = "length"
    project_id = api.project()
    api.column(project_id, "topic")

    run = wait_for(api, start(api, project_id)["id"], finished)
    assert run["cut_off"] == [{"column": "topic", "cells": 3}]
    assert all("raise max_tokens" in c["error"] for c in cells(api, run["id"]))
