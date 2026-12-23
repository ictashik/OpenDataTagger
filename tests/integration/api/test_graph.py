"""The graph view's two routes (§24, §26). Synthetic data only."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from api_helpers import Api
from fastapi.testclient import TestClient

from odt.db import connect
from odt.engine.runs import DB_FILENAME
from odt.ingest import import_v1

V1_FIXTURE = Path(__file__).parents[2] / "fixtures" / "v1" / "AthensMT"


def graph(api: Api, project_id: str) -> dict[str, Any]:
    found: dict[str, Any] = api.ok("GET", f"/api/projects/{project_id}/graph")
    return found


def nodes(api: Api, project_id: str) -> dict[str, dict[str, Any]]:
    return {column["name"]: column for column in graph(api, project_id)["columns"]}


def versions(data_dir: Path) -> int:
    conn = connect(data_dir / DB_FILENAME)
    try:
        return int(conn.execute("SELECT COUNT(*) FROM column_versions").fetchone()[0])
    finally:
        conn.close()


def test_the_graph_says_what_each_column_is_given(api: Api) -> None:
    project_id = api.project()  # data columns: text, kind
    api.column(project_id, "topic")
    api.column(project_id, "summary", context=["topic"])
    api.column(
        project_id,
        "urgent",
        context=[],
        condition={"field": "kind", "op": "==", "value": "alpha"},
    )

    found = graph(api, project_id)
    assert found["inputs"] == ["text", "kind"]
    assert found["default_inputs"] == ["text", "kind"]
    topic, summary, urgent = found["columns"]
    assert [topic["name"], summary["name"], urgent["name"]] == ["topic", "summary", "urgent"]

    # The default context is every input and every earlier column, as a run resolves it.
    assert topic["context_setting"] is None
    assert topic["context"] == topic["default_context"] == ["text", "kind"]
    assert topic["condition"] is None
    assert summary["context_setting"] == summary["context"] == ["topic"]
    assert summary["default_context"] == ["text", "kind", "topic"]
    assert urgent["context_setting"] == urgent["context"] == []
    assert urgent["condition"] == {
        "field": "kind",
        "op": "==",
        "value": "alpha",
        "default": "N/A",
        "send_context": False,
    }
    assert [column["placed"] for column in found["columns"]] == ["auto"] * 3
    assert len({(column["x"], column["y"]) for column in found["columns"]}) == 3


def test_a_chosen_context_that_matches_nothing_shows_the_default_wires(api: Api) -> None:
    project_id = api.project()
    api.column(project_id, "topic", context=["gone"])
    topic = nodes(api, project_id)["topic"]
    assert topic["context_setting"] == ["gone"]
    assert topic["context"] == ["text", "kind"], "§7: it falls back to the default"


def test_the_projects_context_columns_narrow_the_default_wires(api: Api) -> None:
    project_id = api.project()
    api.column(project_id, "topic")
    api.ok("PATCH", f"/api/projects/{project_id}", json={"context_columns": ["kind"]})
    found = graph(api, project_id)
    assert found["inputs"] == ["text", "kind"]
    assert found["default_inputs"] == ["kind"]
    assert found["columns"][0]["context"] == ["kind"]


def test_wiring_makes_a_column_version_and_moving_does_not(api: Api, data_dir: Path) -> None:
    project_id = api.project()
    topic = api.column(project_id, "topic")
    summary = api.column(project_id, "summary")
    assert versions(data_dir) == 2
    before = api.ok("GET", f"/api/projects/{project_id}")["updated_at"]

    # Moving: the position is kept, the columns are untouched.
    for column_id in (topic["id"], summary["id"], summary["id"]):
        api.ok("PUT", f"/api/columns/{column_id}/position", json={"x": 512.5, "y": -40})
    assert versions(data_dir) == 2
    moved = nodes(api, project_id)
    assert (moved["summary"]["x"], moved["summary"]["y"]) == (512.5, -40.0)
    assert moved["summary"]["placed"] == "saved"
    assert moved["summary"]["version"] == 1
    assert api.ok("GET", f"/api/projects/{project_id}")["updated_at"] == before

    # Removing a wire is an edit of the column: a new version.
    api.ok("PATCH", f"/api/columns/{summary['id']}", json={"context": ["text", "topic"]})
    assert versions(data_dir) == 3
    edited = nodes(api, project_id)
    assert edited["summary"]["context"] == ["text", "topic"]
    assert edited["summary"]["version"] == 2
    assert edited["summary"]["placed"] == "saved", "the new version stays where it was put"

    # So is adding a condition wire, and removing it.
    condition = {"field": "topic", "op": "is_not_empty"}
    api.ok("PATCH", f"/api/columns/{summary['id']}", json={"condition": condition})
    api.ok("PATCH", f"/api/columns/{summary['id']}", json={"condition": None})
    assert versions(data_dir) == 5
    assert nodes(api, project_id)["summary"]["condition"] is None


def test_imported_v1_positions_are_used_until_a_node_is_moved(api: Api, data_dir: Path) -> None:
    conn = connect(data_dir / DB_FILENAME)
    try:
        report = import_v1(conn, V1_FIXTURE)
    finally:
        conn.close()
    [project] = [p for p in report.projects if p.name == "toy reviews"]
    assert project.project_id is not None

    imported = nodes(api, project.project_id)
    sentiment = imported["sentiment"]
    assert (sentiment["x"], sentiment["y"], sentiment["placed"]) == (120.0, 40.0, "imported")
    assert imported["complaint"]["placed"] == "auto", "v1 saved no position for it"

    api.ok("PUT", f"/api/columns/{sentiment['id']}/position", json={"x": 7, "y": 8})
    moved = nodes(api, project.project_id)["sentiment"]
    assert (moved["x"], moved["y"], moved["placed"]) == (7.0, 8.0, "saved")


def test_a_new_column_is_not_laid_out_under_a_node_put_there(api: Api) -> None:
    project_id = api.project()
    first = api.column(project_id, "one")
    api.column(project_id, "two")
    second = nodes(api, project_id)["two"]
    # Put the first node exactly where the second would go.
    place = {"x": second["x"], "y": second["y"]}
    api.ok("PUT", f"/api/columns/{first['id']}/position", json=place)
    found = nodes(api, project_id)
    assert found["two"]["x"] == second["x"]
    assert found["two"]["y"] >= second["y"] + 150


def test_a_project_without_data_or_columns(api: Api) -> None:
    project_id = api.project(data=None)
    assert graph(api, project_id) == {"inputs": [], "default_inputs": [], "columns": []}
    api.column(project_id, "topic", prompt="Say something.")
    [topic] = graph(api, project_id)["columns"]
    assert topic["context"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"x": 1},
        {"x": "left", "y": 1},
        {"x": 1e7, "y": 1},
        {"x": 1, "y": 1, "z": 1},
    ],
)
def test_a_position_that_cannot_be_drawn_is_refused(
    api: Api, client: TestClient, body: dict[str, Any]
) -> None:
    project_id = api.project()
    column = api.column(project_id, "topic")
    response = client.put(f"/api/columns/{column['id']}/position", json=body)
    assert response.status_code == 422, response.text
    assert nodes(api, project_id)["topic"]["placed"] == "auto"


def test_an_unknown_project_or_column_is_not_found(client: TestClient) -> None:
    assert client.get("/api/projects/nothing/graph").status_code == 404
    response = client.put("/api/columns/nothing/position", json={"x": 1, "y": 2})
    assert response.status_code == 404


def test_the_graph_needs_a_sign_in(anon: TestClient) -> None:
    assert anon.get("/api/projects/p/graph").status_code == 401
    assert anon.put("/api/columns/c/position", json={"x": 1, "y": 2}).status_code == 401
