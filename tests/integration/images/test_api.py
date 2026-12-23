"""The image routes and ``odt images`` (DESIGN §22, §26)."""

from __future__ import annotations

import asyncio
import io
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from images_helpers import (
    Servers,
    finish,
    images_of,
    make_project,
    picture,
    stored_files,
    views,
)

from odt import cli
from odt.db import repo_fleet
from odt.engine import create_run
from odt.testing.fake_sd import LORA, MODEL, FakeSdServer


def ok(client: TestClient, method: str, path: str, **kwargs: Any) -> Any:
    response = client.request(method, path, **kwargs)
    assert response.status_code < 300, (method, path, response.status_code, response.text)
    return response.json() if response.content else None


def made(
    conn: sqlite3.Connection,
    data_dir: Path,
    servers: Servers,
    *,
    rows: int = 3,
    server: FakeSdServer | None = None,
    **run_options: Any,
) -> tuple[str, str]:
    """A finished run of a column with two candidates per row."""
    asyncio.run(servers.add(server=server))
    project = make_project(conn, [picture(num_images=2, name_from="tag")], rows=rows)
    run = create_run(conn, project, models=[], **run_options)
    asyncio.run(finish(data_dir, run.run_id))
    return project, run.run_id


def test_the_gallery_shows_candidates_and_follows_reviews(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = FakeSdServer()
    server.fail_next = 1
    project, run_id = made(conn, data_dir, servers, server=server, max_tries=1)

    page = ok(client, "GET", f"/api/images?project_id={project}")

    assert page["total"] == 3 and page["offset"] == 0
    assert page["counts"] == {
        "all": 3,
        "failed": 1,
        "unreviewed": 2,
        "approved": 0,
        "rejected": 0,
    }
    failed, first, second = page["items"]
    assert [item["row_idx"] for item in page["items"]] == [0, 1, 2]
    assert (failed["status"], failed["images"], failed["shown"]) == ("failed", [], None)
    assert failed["error"] and first["label"] == "t1" and first["column"] == "picture"
    assert (first["project_name"], first["run_number"], first["run_id"]) == (
        "synthetic",
        1,
        run_id,
    )
    one, other = first["images"]
    assert first["shown"] == one["id"] and one["model"] == MODEL and one["current"]
    assert one["url"] == f"/api/images/{one['id']}/file"

    response = client.get(other["url"])
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"].startswith("private")
    assert response.content == (data_dir / other["file"]).read_bytes()

    cell = f"/api/cells/{first['cell_id']}/review"
    ok(client, "POST", cell, json={"action": "edit", "value": other["file"]})
    ok(client, "POST", f"/api/cells/{second['cell_id']}/review", json={"action": "reject"})
    page = ok(client, "GET", f"/api/images?project_id={project}")
    assert page["counts"] == {
        "all": 3,
        "failed": 1,
        "unreviewed": 0,
        "approved": 1,
        "rejected": 1,
    }
    assert page["items"][1]["shown"] == other["id"]
    assert page["items"][2]["shown"] is None
    rejected = ok(client, "GET", "/api/images?filter=rejected")
    assert [item["cell_id"] for item in rejected["items"]] == [second["cell_id"]]
    assert rejected["total"] == 1 and rejected["counts"]["all"] == 3

    ok(client, "POST", f"/api/cells/{second['cell_id']}/review", json={"action": "accept"})
    assert ok(client, "GET", "/api/images?filter=approved")["total"] == 2

    # Only one of the cell's own images can be chosen.
    for value in (second["images"][0]["file"], "../odt.sqlite3", "x"):
        refused = client.post(cell, json={"action": "edit", "value": value})
        assert refused.status_code == 422, value


def test_the_gallery_pages_and_narrows(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    project, first = made(conn, data_dir, servers)
    second = create_run(conn, project, models=[]).run_id
    asyncio.run(finish(data_dir, second))

    page = ok(client, "GET", "/api/images?offset=2&limit=2")
    assert page["total"] == 6 and page["offset"] == 2
    assert [(i["run_number"], i["row_idx"]) for i in page["items"]] == [(2, 2), (1, 0)]
    assert ok(client, "GET", f"/api/images?run_id={first}")["total"] == 3
    cell_id = page["items"][0]["cell_id"]
    one = ok(client, "GET", f"/api/images?cell_id={cell_id}")
    assert [i["cell_id"] for i in one["items"]] == [cell_id]

    other = make_project(conn, [picture()], rows=1, name="other")
    assert ok(client, "GET", f"/api/images?project_id={other}")["total"] == 0
    for query in (
        "project_id=nope",
        "run_id=nope",
        "cell_id=999999",
        f"project_id={other}&run_id={first}",
        f"run_id={first}&cell_id={cell_id}",
    ):
        assert client.get(f"/api/images?{query}").status_code == 404, query
    for query in ("filter=nope", "limit=0", "limit=501", "offset=-1"):
        assert client.get(f"/api/images?{query}").status_code == 422, query


def test_a_file_is_served_by_its_id_only(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    _, run_id = made(conn, data_dir, servers, rows=1)
    [view] = views(conn, run_id)
    image = images_of(conn, view.id)[0]

    for path in ("nope", "..%2F..%2Fodt.sqlite3", view.value.replace("/", "%2F")):
        assert client.get(f"/api/images/{path}/file").status_code == 404, path
    assert client.get(f"/api/images/{image.id}/file", headers={"Authorization": ""}).status_code == (
        401
    )
    # Whatever a row of the database says, nothing outside an images folder leaves.
    with conn:
        conn.execute("UPDATE images SET file = '../data/odt.sqlite3' WHERE id = ?", (image.id,))
    assert client.get(f"/api/images/{image.id}/file").status_code == 404


def test_the_zip_route(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    project, run_id = made(conn, data_dir, servers, rows=2)
    before = sorted(p.name for p in data_dir.iterdir())

    response = client.post("/api/images/zip", json={"project_id": project})

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"] == (
        'attachment; filename="synthetic-images.zip"'
    )
    assert int(response.headers["content-length"]) == len(response.content)
    assert sorted(zipfile.ZipFile(io.BytesIO(response.content)).namelist()) == [
        "images/t0.png",
        "images/t0_2.png",
        "images/t1.png",
        "images/t1_2.png",
        "synthetic-run1.csv",
    ]
    assert sorted(p.name for p in data_dir.iterdir()) == before  # no file is left behind

    cell_id = views(conn, run_id)[1].id
    some = client.post("/api/images/zip", json={"cell_ids": [cell_id]})
    assert "images/t1.png" in zipfile.ZipFile(io.BytesIO(some.content)).namelist()
    assert "images/t0.png" not in zipfile.ZipFile(io.BytesIO(some.content)).namelist()
    assert client.post("/api/images/zip", json={}).status_code == 200
    for body, status in (
        ({"project_id": project, "cell_ids": [cell_id]}, 422),
        ({"cell_ids": [999999]}, 422),
        ({"cell_ids": []}, 422),
        ({"project_id": "nope"}, 404),
    ):
        assert client.post("/api/images/zip", json=body).status_code == status, body


def test_cells_are_run_again_in_one_request(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = FakeSdServer()
    _, run_id = made(conn, data_dir, servers, server=server, rows=3)
    before = {body["prompt"]: body["seed"] for body in server.generations}
    one, two, three = (view.id for view in views(conn, run_id))
    server.generations.clear()

    body = {"cell_ids": [one, two, one, 999999], "same_seed": True}
    answer = ok(client, "POST", "/api/cells/rerun", json=body)

    assert answer["rerun"] == [one, two]
    assert [r["cell_id"] for r in answer["refused"]] == [999999] and answer["refused"][0]["detail"]
    asyncio.run(finish(data_dir, run_id))
    assert {b["prompt"]: b["seed"] for b in server.generations} == {
        prompt: seed for prompt, seed in before.items() if not prompt.endswith("00002")
    }

    server.generations.clear()
    ok(client, "POST", f"/api/cells/{three}/rerun", json={"same_seed": True})
    ok(client, "POST", f"/api/cells/{one}/rerun")  # no body: a new seed
    # A cell that is waiting cannot be run again; the others still are.
    answer = ok(client, "POST", "/api/cells/rerun", json={"cell_ids": [one, two]})
    assert answer["rerun"] == [two] and [r["cell_id"] for r in answer["refused"]] == [one]
    asyncio.run(finish(data_dir, run_id))
    asked = {b["prompt"][-5:]: b["seed"] for b in server.generations}
    old = {prompt[-5:]: seed for prompt, seed in before.items()}
    assert asked["00002"] == old["00002"]
    assert asked["00000"] != old["00000"] and asked["00001"] != old["00001"]


def test_a_run_of_pictures_needs_no_model_and_may_reuse_seeds(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = FakeSdServer()
    project, first = made(conn, data_dir, servers, server=server, rows=2)
    before = sorted(body["seed"] for body in server.generations)
    server.generations.clear()

    run = ok(client, "POST", f"/api/projects/{project}/runs", json={"seeds_from": first})
    asyncio.run(finish(data_dir, run["id"]))

    assert sorted(body["seed"] for body in server.generations) == before
    refused = client.post(f"/api/projects/{project}/runs", json={"seeds_from": "nope"})
    assert refused.status_code == 422 and "seeds_from" in refused.json()["detail"]
    [cell] = ok(client, "GET", f"/api/runs/{run['id']}/cells?row_from=1&row_to=1")
    prompt = ok(client, "GET", f"/api/cells/{cell['id']}")["prompt"]
    assert prompt == {  # exactly what the image server is sent
        "messages": [{"role": "user", "content": "A picture of synthetic note 00001"}],
        "schema": {},
    }


def test_the_options_of_an_image_column(
    client: TestClient, conn: sqlite3.Connection, servers: Servers
) -> None:
    assert ok(client, "GET", "/api/images/options") == {
        "models": [],
        "loras": [],
        "schedulers": [],
        "errors": [],
    }
    second = FakeSdServer()
    second.model_ids = [MODEL, "fake/second"]
    second.lora_ids = []
    asyncio.run(servers.add("first"))
    asyncio.run(servers.add("second", second))
    repo_fleet.add_host(conn, "gone", "sd", "http://127.0.0.1:9")

    found = ok(client, "GET", "/api/images/options")

    assert [(m["id"], m["hosts"]) for m in found["models"]] == [
        (MODEL, ["first", "second"]),
        ("fake/second", ["second"]),
    ]  # a LoRA is not a model, though it lies in the same cache
    assert found["models"][0]["default_width"] == 512
    assert [(x["id"], x["downloaded"], x["hosts"]) for x in found["loras"]] == [
        (LORA, True, ["first"])
    ]
    assert [s["key"] for s in found["schedulers"]] == ["default", "euler", "ddim"]
    assert [e["host"] for e in found["errors"]] == ["gone"] and found["errors"][0]["detail"]


def test_a_deleted_project_takes_its_images_with_it(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    project, _ = made(conn, data_dir, servers, rows=1)
    other = make_project(conn, [picture()], rows=1, name="other")
    run = create_run(conn, other, models=[])
    asyncio.run(finish(data_dir, run.run_id))
    kept = {images_of(conn, view.id)[0].file for view in views(conn, run.run_id)}

    ok(client, "DELETE", f"/api/projects/{project}")

    assert stored_files(data_dir) == kept
    assert not (data_dir / "files" / project).exists()


def test_the_zip_command(
    conn: sqlite3.Connection,
    data_dir: Path,
    servers: Servers,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, run_id = made(conn, data_dir, servers, rows=1)
    out = tmp_path / "images.zip"

    assert cli.main(["images", "zip", run_id[:8], "--out", str(out)]) == 0

    assert "Wrote 2 images" in capsys.readouterr().out
    assert sorted(zipfile.ZipFile(out).namelist()) == [
        "images/t0.png",
        "images/t0_2.png",
        "synthetic-run1.csv",
    ]
    before = out.read_bytes()
    assert cli.main(["images", "zip", run_id, "--out", str(out)]) != 0
    assert "already exists" in capsys.readouterr().err and out.read_bytes() == before
    missing = tmp_path / "none.zip"
    assert cli.main(["images", "zip", "nope-nope", "--out", str(missing)]) != 0
    assert not missing.exists()


@pytest.mark.parametrize(
    "extra",
    [
        {"image": {"model": MODEL, "hf_token": "synthetic-not-a-token"}},
        {"ImageParams": '{"model": "m", "hf_token": "synthetic-not-a-token"}'},
        {"ImageParams": {"model": "m", "hf_token": "synthetic-not-a-token"}},
    ],
)
def test_a_model_hub_token_is_never_saved_in_a_column(
    client: TestClient, conn: sqlite3.Connection, extra: dict[str, Any]
) -> None:
    project = make_project(conn, [picture()], rows=1)
    [column] = ok(client, "GET", f"/api/projects/{project}/columns")

    created = client.post(
        f"/api/projects/{project}/columns",
        json={"name": "other", "prompt": "p", "explain": False, "extra": extra},
    )
    changed = client.patch(f"/api/columns/{column['id']}", json={"extra": extra})

    assert (created.status_code, changed.status_code) == (422, 422)
    assert "token" in created.json()["detail"]
    stored = conn.execute("SELECT spec FROM column_versions").fetchall()
    assert not any("synthetic-not-a-token" in row[0] for row in stored)
