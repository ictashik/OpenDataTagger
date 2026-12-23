"""A run of some of the columns (§6, issue #91). Loopback only."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from api_helpers import Api
from fastapi.testclient import TestClient

MODEL = "fake-model"


def four_columns(api: Api) -> tuple[str, dict[str, str]]:
    """``label`` sees only the data, ``detail`` sees ``topic``, ``summary`` sees
    ``detail``."""
    project_id = api.project()
    made = {
        "topic": api.column(project_id, "topic", context=["text"]),
        "label": api.column(project_id, "label", context=["text"]),
        "detail": api.column(project_id, "detail", context=["topic"]),
        "summary": api.column(project_id, "summary", context=["detail"]),
    }
    return project_id, {name: column["id"] for name, column in made.items()}


def preview(api: Api, project_id: str, **body: Any) -> dict[str, Any]:
    body.setdefault("models", [MODEL])
    return api.ok("POST", f"/api/projects/{project_id}/runs/preview", json=body)


def run_columns(api: Api, run_id: str) -> list[str]:
    return [c["spec"]["name"] for c in api.ok("GET", f"/api/runs/{run_id}/columns")["outputs"]]


def test_every_column_runs_when_none_is_chosen(api: Api) -> None:
    project_id, _ = four_columns(api)
    for body in ({}, {"column_ids": None}):
        said = preview(api, project_id, **body)
        assert said["columns"] == ["topic", "label", "detail", "summary"]
        assert said["added"] == []
        assert said["cells"] == 12


def test_a_run_of_one_column_holds_only_it(api: Api) -> None:
    project_id, ids = four_columns(api)
    body = {"models": [MODEL], "column_ids": [ids["label"]]}

    said = preview(api, project_id, **body)
    assert (said["columns"], said["added"], said["cells"]) == (["label"], [], 3)
    assert [need["column"] for need in said["needs"]] == ["label"]

    run = api.ok("POST", f"/api/projects/{project_id}/runs", json=body)
    assert run["counts"]["total"] == 3
    assert run_columns(api, run["id"]) == ["label"]


def test_what_a_chosen_column_depends_on_is_added_and_named(api: Api) -> None:
    project_id, ids = four_columns(api)
    body = {"models": [MODEL], "column_ids": [ids["summary"]]}

    said = preview(api, project_id, **body)
    assert said["columns"] == ["topic", "detail", "summary"]
    assert said["added"] == [
        {"column_id": ids["topic"], "column": "topic", "needed_by": ["detail"]},
        {"column_id": ids["detail"], "column": "detail", "needed_by": ["summary"]},
    ]
    assert said["cells"] == 9

    run = api.ok("POST", f"/api/projects/{project_id}/runs", json=body)
    assert run["counts"]["total"] == 9
    assert run_columns(api, run["id"]) == ["topic", "detail", "summary"]


def test_a_column_that_sees_every_earlier_one_takes_them_all(api: Api) -> None:
    project_id = api.project()
    first = api.column(project_id, "first")
    last = api.column(project_id, "last")  # context null
    said = preview(api, project_id, column_ids=[last["id"]])
    assert said["columns"] == ["first", "last"]
    assert said["added"] == [{"column_id": first["id"], "column": "first", "needed_by": ["last"]}]


def test_a_condition_is_a_dependency(api: Api) -> None:
    project_id = api.project()
    flag = api.column(project_id, "flag", type="bool", context=["text"])
    why = api.column(
        project_id,
        "why",
        context=["text"],
        condition={"field": "flag", "op": "==", "value": "yes"},
    )
    said = preview(api, project_id, column_ids=[why["id"]])
    assert said["columns"] == ["flag", "why"]
    assert said["added"] == [{"column_id": flag["id"], "column": "flag", "needed_by": ["why"]}]


def test_a_wrong_choice_is_refused_and_nothing_is_written(
    api: Api, client: TestClient, data_dir: Path
) -> None:
    project_id, ids = four_columns(api)
    api.ok("PATCH", f"/api/columns/{ids['label']}", json={"archived": True})
    for path in ("runs", "runs/preview"):
        for column_ids, status, words in (
            ([], 422, "choose at least one column"),
            (["nope"], 404, "no column with id nope"),
            ([ids["label"]], 404, "no column with id"),  # archived
        ):
            body = {"models": [MODEL], "column_ids": column_ids}
            refused = client.post(f"/api/projects/{project_id}/{path}", json=body)
            assert refused.status_code == status, refused.text
            assert words in refused.json()["detail"]
    with sqlite3.connect(data_dir / "odt.sqlite3") as conn:
        assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
