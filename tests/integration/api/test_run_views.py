"""What a run's screens read: the data and columns the run froze, and where
its live events start (§11, I2). Synthetic data only."""

from __future__ import annotations

from api_helpers import Api
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odt.api.app import create_app


def started(api: Api) -> tuple[str, str]:
    """A run of two columns over three rows; no engine is running to move it."""
    project_id = api.project()
    api.column(project_id, "topic")
    api.column(project_id, "tone", type="category", options=["warm", "cold"])
    run = api.ok("POST", f"/api/projects/{project_id}/runs", json={"models": ["m"]})
    return project_id, run["id"]


def test_i2_a_runs_rows_come_from_the_data_it_started_on(api: Api) -> None:
    project_id, run_id = started(api)
    api.upload(project_id, b"other\nnewer\n", "newer.csv")

    assert api.ok("GET", f"/api/projects/{project_id}/rows")["columns"] == ["other"]
    page = api.ok("GET", f"/api/runs/{run_id}/data?offset=1&limit=2")
    assert page["total"] == 3 and page["offset"] == 1
    assert page["columns"] == ["text", "kind"]
    assert page["rows"] == [
        {"idx": 1, "data": {"text": "second synthetic note", "kind": "beta"}},
        {"idx": 2, "data": {"text": "third", "kind": "alpha"}},
    ]


def test_i2_a_runs_columns_are_the_ones_it_froze(api: Api) -> None:
    project_id, run_id = started(api)
    topic, tone = api.ok("GET", f"/api/projects/{project_id}/columns")
    api.ok("PATCH", f"/api/columns/{topic['id']}", json={"name": "subject", "type": "bool"})
    api.ok("PATCH", f"/api/columns/{tone['id']}", json={"archived": True})
    api.column(project_id, "later")
    api.upload(project_id, b"text\nnewer\n", "newer.csv")

    frozen = api.ok("GET", f"/api/runs/{run_id}/columns")
    assert frozen["inputs"] == ["text", "kind"]
    assert [(c["id"], c["version_id"]) for c in frozen["outputs"]] == [
        (topic["id"], topic["version_id"]),
        (tone["id"], tone["version_id"]),
    ]
    assert [c["spec"] for c in frozen["outputs"]] == [topic["spec"], tone["spec"]]


def test_the_summary_says_where_the_event_stream_starts(api: Api, client: TestClient) -> None:
    _, run_id = started(api)
    cells = api.ok("GET", f"/api/runs/{run_id}/cells?row_from=0&row_to=9")
    summary = api.ok("GET", f"/api/runs/{run_id}")
    assert summary["last_seq"] == max(cell["seq"] for cell in cells) > 0

    api.ok("POST", f"/api/runs/{run_id}/stop")
    assert api.ok("GET", f"/api/runs/{run_id}")["last_seq"] > summary["last_seq"]
    assert client.get("/api/runs/nothing/data").status_code == 404
    assert client.get("/api/runs/nothing/columns").status_code == 404


def test_the_events_are_part_of_the_openapi_document() -> None:
    app: FastAPI = create_app()
    document = app.openapi()
    schemas = document["components"]["schemas"]
    assert set(schemas["CellsEvent"]["properties"]) == {"seq", "cells"}
    content = document["paths"]["/api/runs/{run_id}/events"]["get"]["responses"]["200"]["content"]
    assert content == {
        "text/event-stream": {"schema": {"$ref": "#/components/schemas/CellsEvent"}}
    }
