"""Projects, data, output columns and the message preview (§11)."""

from __future__ import annotations

from typing import Any

import pytest
from api_helpers import ADMIN, BASE_URL, CSV, Api
from fastapi.testclient import TestClient


def test_create_list_read_change_delete_a_project(api: Api, client: TestClient) -> None:
    created = api.ok("POST", "/api/projects", json={"name": "  triage  "})
    assert created["name"] == "triage"
    assert created["mode"] == "text"
    assert created["dataset"] is None and created["latest_run"] is None
    assert created["column_count"] == 0
    path = f"/api/projects/{created['id']}"
    assert api.ok("GET", "/api/projects") == [created]
    assert api.ok("GET", path) == created

    changed = api.ok("PATCH", path, json={"name": "triage 2", "context_columns": ["text"]})
    assert (changed["name"], changed["context_columns"]) == ("triage 2", ["text"])
    assert api.ok("PATCH", path, json={})["context_columns"] == ["text"]
    assert api.ok("PATCH", path, json={"context_columns": None})["context_columns"] is None

    assert client.delete(path).status_code == 204
    assert client.get(path).status_code == 404
    assert client.patch(path, json={"name": "x"}).status_code == 404
    assert client.delete(path).status_code == 404


def test_bad_projects_are_refused(client: TestClient) -> None:
    for body in (
        {"name": ""},
        {"name": "   "},
        {},
        {"name": "x", "mode": "audio"},
        {"name": "x", "allowed_machines": ["nope"]},
        {"name": "x", "nickname": "y"},
    ):
        assert client.post("/api/projects", json=body).status_code == 422, body
    assert client.get("/api/projects").json() == []


def test_upload_and_page_through_the_rows(api: Api) -> None:
    project_id = api.project(data=None)
    empty = api.ok("GET", f"/api/projects/{project_id}/rows")
    assert empty == {"total": 0, "offset": 0, "columns": [], "rows": []}

    dataset = api.upload(project_id, CSV, filename="../../notes.csv")
    assert dataset["filename"] == "notes.csv"  # a label, never a path (§15)
    assert dataset["columns"] == ["text", "kind"]
    assert dataset["row_count"] == 3

    page = api.ok("GET", f"/api/projects/{project_id}/rows?offset=1&limit=1")
    assert page["total"] == 3
    assert page["rows"] == [{"idx": 1, "data": {"text": "second synthetic note", "kind": "beta"}}]
    assert api.ok("GET", f"/api/projects/{project_id}")["dataset"] == dataset


@pytest.mark.parametrize(
    ("data", "filename"),
    [(b"", "a.csv"), (b'a,b\n"unclosed', "a.csv"), (b"a\x00b", "a.csv"), (b"nonsense", "a.xlsx")],
)
def test_a_file_that_cannot_be_read_says_why(
    api: Api, client: TestClient, data: bytes, filename: str
) -> None:
    project_id = api.project(data=None)
    response = client.post(f"/api/projects/{project_id}/dataset", files={"file": (filename, data)})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]
    assert api.ok("GET", f"/api/projects/{project_id}")["dataset"] is None


def test_upload_needs_a_project_and_a_file(api: Api, client: TestClient) -> None:
    assert (
        client.post("/api/projects/nope/dataset", files={"file": ("a.csv", CSV)}).status_code == 404
    )
    project_id = api.project(data=None)
    assert client.post(f"/api/projects/{project_id}/dataset").status_code == 422


def test_the_upload_limit_is_enforced(monkeypatch: pytest.MonkeyPatch, app: Any) -> None:
    monkeypatch.setenv("ODT_MAX_UPLOAD_MB", "1")
    with TestClient(app, base_url=BASE_URL) as client:
        client.headers["Authorization"] = f"Bearer {ADMIN}"
        api = Api(client)
        project_id = api.project(data=None)
        path = f"/api/projects/{project_id}/dataset"
        megabyte = 1024 * 1024
        line = b"0123456789abcde\n"
        exact = b"a\n" + line * ((megabyte - 2) // len(line))
        exact += b"x" * (megabyte - len(exact))
        assert len(exact) == megabyte
        assert client.post(path, files={"file": ("a.csv", exact)}).status_code == 201
        before = api.ok("GET", f"/api/projects/{project_id}")["dataset"]
        for too_large in (exact + b"x", b"a\n" + b"x" * (3 * megabyte)):
            response = client.post(path, files={"file": ("a.csv", too_large)})
            assert response.status_code == 413, response.text
        assert api.ok("GET", f"/api/projects/{project_id}")["dataset"] == before


# --- columns ------------------------------------------------------------------------


def test_columns_are_versioned_reordered_and_archived(api: Api) -> None:
    project_id = api.project()
    path = f"/api/projects/{project_id}/columns"
    first = api.column(project_id, "topic")
    second = api.column(
        project_id, "urgent", type="bool", condition={"field": "topic", "op": "is_not_empty"}
    )
    assert first["version"] == 1 and first["spec"]["type"] == "text"
    assert [c["name"] for c in api.ok("GET", path)] == ["topic", "urgent"]
    assert second["spec"]["condition"]["default"] == "N/A"

    edited = api.ok("PATCH", f"/api/columns/{first['id']}", json={"prompt": "Name the topic."})
    assert edited["version"] == 2 and edited["version_id"] != first["version_id"]
    assert edited["spec"]["prompt"] == "Name the topic."
    assert edited["spec"]["explain"] is True  # untouched fields stay
    same = api.ok("PATCH", f"/api/columns/{first['id']}", json={"prompt": "Name the topic."})
    assert same["version"] == 2  # nothing changed, no new version

    renamed = api.ok("PATCH", f"/api/columns/{first['id']}", json={"name": "subject"})
    assert (renamed["name"], renamed["spec"]["name"]) == ("subject", "subject")

    cleared = api.ok("PATCH", f"/api/columns/{second['id']}", json={"condition": None})
    assert cleared["spec"]["condition"] is None

    api.ok("PATCH", f"/api/columns/{second['id']}", json={"position": 0})
    assert [(c["name"], c["position"]) for c in api.ok("GET", path)] == [
        ("urgent", 0),
        ("subject", 1),
    ]
    third = api.ok("POST", path, json={"name": "mid", "prompt": "p", "position": 1})
    assert [c["name"] for c in api.ok("GET", path)] == ["urgent", "mid", "subject"]

    api.ok("PATCH", f"/api/columns/{third['id']}", json={"archived": True})
    assert [c["name"] for c in api.ok("GET", path)] == ["urgent", "subject"]
    replacement = api.column(project_id, "mid")
    assert replacement["id"] != third["id"]
    taken = api.client.patch(f"/api/columns/{third['id']}", json={"archived": False})
    assert taken.status_code == 409


@pytest.mark.parametrize(
    ("spec", "status"),
    [
        ({"name": "topic"}, 409),  # another output column
        ({"name": "text"}, 409),  # a column of the data
        ({"name": "  "}, 422),
        ({"name": "a", "prompt": "  "}, 422),
        ({"name": "a", "type": "category"}, 422),
        ({"name": "a", "type": "category", "options": ["x", "x"]}, 422),
        ({"name": "a", "type": "number", "minimum": 2, "maximum": 1}, 422),
        ({"name": "a", "type": "json"}, 422),
        ({"name": "a", "type": "json", "json_schema": {"type": 5}}, 422),
        ({"name": "a", "temperature": 9}, 422),
        ({"name": "a", "max_tokens": 0}, 422),
        ({"name": "a", "condition": {"field": "ghost", "op": "=="}}, 422),
        ({"name": "a", "condition": {"field": "a", "op": "=="}}, 422),
        ({"name": "a", "condition": {"field": "text", "op": "~="}}, 422),
        ({"name": "a", "colour": "red"}, 422),
    ],
)
def test_a_column_that_cannot_work_is_refused(
    api: Api, client: TestClient, spec: dict[str, Any], status: int
) -> None:
    project_id = api.project()
    api.column(project_id, "topic")
    path = f"/api/projects/{project_id}/columns"
    response = client.post(path, json={"prompt": "p", **spec})
    assert response.status_code == status, response.text
    assert len(api.ok("GET", path)) == 1


def test_a_change_that_cannot_work_is_refused(api: Api, client: TestClient) -> None:
    project_id = api.project()
    api.column(project_id, "topic")
    other = api.column(project_id, "other")
    path = f"/api/columns/{other['id']}"
    assert client.patch(path, json={"name": "topic"}).status_code == 409
    assert client.patch(path, json={"prompt": None}).status_code == 422
    assert client.patch(path, json={"type": "category"}).status_code == 422
    assert client.patch("/api/columns/nope", json={"prompt": "p"}).status_code == 404
    assert api.ok("GET", f"/api/projects/{project_id}/columns")[1] == other


# --- preview ------------------------------------------------------------------------


def test_preview_shows_the_messages_of_one_row(api: Api) -> None:
    project_id = api.project()
    column = api.column(project_id, "topic", type="category", options=["a", "b"])
    preview = api.ok(
        "POST",
        f"/api/projects/{project_id}/preview",
        json={"column_id": column["id"], "row_idx": 1},
    )
    system, user = preview["messages"]
    assert system["role"] == "system"
    assert user["content"] == (
        "Record:\n  text: second synthetic note\n  kind: beta\n\n"
        "Task: Give the topic of second synthetic note."
    )
    assert preview["schema"]["properties"]["answer"]["enum"] == ["a", "b"]
    assert preview["missing"] == [] and preview["would_skip"] is False


def test_preview_says_which_earlier_values_are_not_known_yet(api: Api) -> None:
    project_id = api.project()
    api.column(project_id, "topic")
    second = api.column(
        project_id,
        "detail",
        prompt="Say more about {topic}.",
        condition={"field": "topic", "op": "==", "value": "x"},
    )
    skipped = api.column(
        project_id,
        "only_beta",
        context=["kind"],
        condition={"field": "kind", "op": "==", "value": "beta"},
    )
    path = f"/api/projects/{project_id}/preview"
    preview = api.ok("POST", path, json={"column_id": second["id"], "row_idx": 0})
    assert preview["missing"] == ["topic"] and preview["would_skip"] is None
    assert "Task: Say more about ‹topic›." in preview["messages"][1]["content"]
    preview = api.ok("POST", path, json={"column_id": skipped["id"], "row_idx": 0})
    assert preview["missing"] == [] and preview["would_skip"] is True


def test_preview_of_nothing(api: Api, client: TestClient) -> None:
    empty = api.project(data=None)
    column = api.column(empty, "topic")
    body = {"column_id": column["id"], "row_idx": 0}
    assert client.post(f"/api/projects/{empty}/preview", json=body).status_code == 422
    project_id = api.project(name="second")
    column = api.column(project_id, "topic")
    path = f"/api/projects/{project_id}/preview"
    assert client.post(path, json={"column_id": column["id"], "row_idx": 3}).status_code == 404
    assert client.post(path, json={"column_id": "nope", "row_idx": 0}).status_code == 404
    assert client.post(path, json={"column_id": column["id"], "row_idx": -1}).status_code == 422
