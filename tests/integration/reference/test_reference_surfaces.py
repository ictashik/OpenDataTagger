"""The reference files as a person meets them: the API, ``odt ref`` and the
column's settings (§23, §26)."""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import MODEL, Fleet, finish
from fastapi.testclient import TestClient
from reference_helpers import CODES, EMBED, looking, make_rows, server

from odt.api.app import create_app
from odt.cli import main
from odt.db import repo_cells

TOKEN = secrets.token_hex(24)


@pytest.fixture
def client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("ODT_ADMIN_TOKEN", TOKEN)
    for name in ("ODT_ALLOWED_HOSTS", "ODT_MAX_UPLOAD_MB", "ODT_WEB_DIR"):
        monkeypatch.delenv(name, raising=False)
    app = create_app()
    app.state.run_engine = False
    with TestClient(app, base_url="http://127.0.0.1:8600") as found:
        found.headers["Authorization"] = f"Bearer {TOKEN}"
        yield found


def ok(client: TestClient, method: str, path: str, **kwargs: Any) -> Any:
    response = client.request(method, path, **kwargs)
    assert response.status_code < 300, (method, path, response.status_code, response.text)
    return response.json() if response.content else None


def project(client: TestClient) -> str:
    project_id = str(ok(client, "POST", "/api/projects", json={"name": "synthetic"})["id"])
    data = {"file": ("notes.csv", b"note\nfracture of the arm\n")}
    ok(client, "POST", f"/api/projects/{project_id}/dataset", files=data)
    return project_id


def column(client: TestClient, project_id: str, **fields: Any) -> Any:
    body = {"name": "code", "prompt": "Give the code.", "explain": False, **fields}
    return client.post(f"/api/projects/{project_id}/columns", json=body)


def upload(
    client: TestClient,
    project_id: str,
    name: str = "codes.csv",
    data: bytes = CODES,
    model: str = EMBED,
) -> Any:
    return client.post(
        f"/api/projects/{project_id}/references",
        files={"file": (name, data)},
        data={"embedding_model": model},
    )


def test_files_are_attached_listed_and_removed(client: TestClient, data_dir: Path) -> None:
    project_id = project(client)
    listing = f"/api/projects/{project_id}/references"
    assert ok(client, "GET", listing) == {"files": [], "passage_limit": 20_000, "waiting": None}

    added = upload(client, project_id)

    assert added.status_code == 201, added.text
    found = added.json()
    assert (found["filename"], found["status"]) == ("codes.csv", "pending")
    assert (found["passages"], found["indexed"]) == (4, 0)
    listed = ok(client, "GET", listing)
    assert listed["files"] == [found]
    assert f"an ollama host with {EMBED} is needed" in listed["waiting"]
    assert upload(client, project_id).json()["id"] == found["id"]  # the same file again
    stored = list((data_dir / "files" / project_id / "reference").iterdir())
    assert [path.read_bytes() for path in stored] == [CODES]

    assert client.delete(f"/api/references/{found['id']}").status_code == 204
    assert client.delete(f"/api/references/{found['id']}").status_code == 404
    assert ok(client, "GET", listing)["files"] == []
    assert list((data_dir / "files" / project_id / "reference").iterdir()) == []


@pytest.mark.parametrize(
    ("name", "data", "model", "said"),
    [
        ("codes.xlsx", CODES, EMBED, ".csv, .pdf, .txt"),
        ("empty.txt", b"  \n", EMBED, "no text"),
        ("broken.pdf", b"not a pdf", EMBED, "PDF"),
        ("codes.csv", CODES, "  ", "embedding model"),
        ("codes.csv", CODES, "big-model:cloud", "cloud"),
        ("other.txt", b"synthetic", "another-model", "one embedding model"),
        ("codes.csv", b"term,code\nchanged,X1\n", EMBED, "remove it first"),
    ],
)
def test_a_file_that_cannot_be_used_is_refused(
    client: TestClient, data_dir: Path, name: str, data: bytes, model: str, said: str
) -> None:
    project_id = project(client)
    assert upload(client, project_id).status_code == 201

    refused = upload(client, project_id, name, data, model)

    assert refused.status_code == 422, refused.text
    assert said in refused.json()["detail"]
    assert len(list((data_dir / "files" / project_id / "reference").iterdir())) == 1


def test_uploads_are_limited_and_need_a_project(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert upload(client, "nothing").status_code == 404
    project_id = project(client)
    monkeypatch.setattr("odt.api.routes_reference.MAX_FILE_BYTES", 100)
    assert upload(client, project_id, "long.txt", b"word " * 100).status_code == 413


def test_deleting_a_project_deletes_its_reference_files(
    client: TestClient, data_dir: Path
) -> None:
    project_id = project(client)
    upload(client, project_id)

    assert client.delete(f"/api/projects/{project_id}").status_code == 204

    assert not (data_dir / "files" / project_id / "reference").exists()


def test_a_columns_lookup_settings_are_checked_and_previewed(client: TestClient) -> None:
    project_id = project(client)
    for extra in ({"retrieval": {"top_k": 0}}, {"retrieval": "yes"}):
        refused = column(client, project_id, extra=extra)
        assert refused.status_code == 422 and "retrieval" in refused.json()["detail"]
    image = {"image": {"model": "a-model"}, "retrieval": {"top_k": 2}}
    refused = column(client, project_id, extra=image)
    assert refused.status_code == 422 and "cannot look things up" in refused.json()["detail"]

    made = column(client, project_id, extra={"retrieval": {"top_k": 2}})
    assert made.status_code == 201, made.text
    preview = ok(
        client,
        "POST",
        f"/api/projects/{project_id}/preview",
        json={"column_id": made.json()["id"], "row_idx": 0},
    )
    assert "Reference data:\n  (the 2 closest passages" in preview["messages"][1]["content"]
    run = client.post(f"/api/projects/{project_id}/runs", json={"models": [MODEL]})
    assert run.status_code == 422 and "add a reference file first" in run.json()["detail"]


def test_options_from_a_reference_column(client: TestClient) -> None:
    project_id = project(client)
    lookup = {"retrieval": {"top_k": 5, "options_from": "code"}}
    for fields, said in (
        ({"type": "category", "options": ["a"], "extra": lookup}, "not both"),
        ({"type": "text", "extra": lookup}, "for a category column"),
        ({"type": "category"}, "needs options"),
    ):
        refused = column(client, project_id, **fields)
        assert refused.status_code == 422 and said in refused.json()["detail"]
    made = column(client, project_id, type="category", extra=lookup)
    assert made.status_code == 201, made.text
    preview = ok(
        client,
        "POST",
        f"/api/projects/{project_id}/preview",
        json={"column_id": made.json()["id"], "row_idx": 0},
    )
    assert preview["schema"]["properties"]["answer"] == {"type": "string"}
    upload(client, project_id)
    run = client.post(f"/api/projects/{project_id}/runs", json={"models": [MODEL]})
    assert run.status_code == 201, run.text


async def test_a_cells_detail_names_the_passages_it_was_answered_with(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local", server(), trusted=True)
    project_id = project(client)
    column(client, project_id, extra={"retrieval": {"top_k": 1}})
    upload(client, project_id)
    run = client.post(f"/api/projects/{project_id}/runs", json={"models": [MODEL]})
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]

    await finish(data_dir, run_id)

    [cell] = repo_cells.cells_by_row_range(conn, run_id, 0, 0)
    detail = ok(client, "GET", f"/api/cells/{cell.id}")
    assert detail["sources"] == ["codes.csv \u2014 row 0"]
    assert "[1] (codes.csv \u2014 row 0)" in detail["prompt"]["messages"][1]["content"]
    listed = ok(client, "GET", f"/api/projects/{project_id}/references")
    assert [(f["status"], f["indexed"]) for f in listed["files"]] == [("ready", 4)]


def test_odt_ref_adds_lists_and_removes(
    conn: sqlite3.Connection, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_rows(conn, [looking()])
    path = tmp_path / "codes.csv"
    path.write_bytes(CODES)

    assert main(["ref", "add", "synthetic", str(path), "--embedding-model", EMBED, "--json"]) == 0
    out, err = capsys.readouterr()
    added = json.loads(out)
    assert (added["filename"], added["passages"], added["created"]) == ("codes.csv", 4, True)
    assert "No engine is running" in err

    assert main(["ref", "list", "synthetic"]) == 0
    assert "codes.csv  embed-model  pending, 0 of 4 passages indexed" in capsys.readouterr().out
    assert main(["ref", "list", "synthetic", "--json"]) == 0
    assert [f["id"] for f in json.loads(capsys.readouterr().out)] == [added["id"]]

    assert main(["ref", "add", "synthetic", str(tmp_path / "gone.csv"), "--embedding-model", "m"])
    assert "cannot be read" in capsys.readouterr().err
    assert main(["ref", "remove", "synthetic", "other.csv"])
    assert "its files are: codes.csv" in capsys.readouterr().err

    assert main(["ref", "remove", "synthetic", "codes.csv"]) == 0
    capsys.readouterr()
    assert main(["ref", "list", "synthetic"]) == 0
    assert "has no reference files" in capsys.readouterr().out
