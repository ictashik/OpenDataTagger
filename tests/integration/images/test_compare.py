"""Comparing image models in the Arena (§16 D11, §21): through the API, a real
engine and a fake image server."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from images_helpers import EYES, STORED, Servers, make_project, picture

from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_runs
from odt.engine import Engine
from odt.testing.fake_sd import MODEL, FakeSdServer

OTHER = "fake/sketches"


def ok(client: TestClient, method: str, path: str, **kwargs: Any) -> Any:
    response = client.request(method, path, **kwargs)
    assert response.status_code < 300, (method, path, response.status_code, response.text)
    return response.json()


def refused(client: TestClient, project: str, **body: Any) -> str:
    response = client.post(f"/api/projects/{project}/arenas", json=body)
    assert response.status_code == 422, response.text
    return str(response.json()["detail"])


def two_models(servers: Servers) -> FakeSdServer:
    server = FakeSdServer()
    server.model_ids = [MODEL, OTHER]
    asyncio.run(servers.add(server=server))
    return server


def work(data_dir: Path) -> None:
    engine = Engine(data_dir, tick_s=0.02, probe_interval_s=0.3)

    async def idle() -> None:
        await asyncio.wait_for(engine.run_until_idle(), 40)

    asyncio.run(idle())


def column_of(conn: sqlite3.Connection, project: str, name: str = "picture") -> str:
    return next(c.id for c in repo_columns.list_columns(conn, project) if c.name == name)


def contenders(*models: str) -> list[dict[str, Any]]:
    return [{"image_model": model} for model in models]


def test_two_models_make_pictures_of_the_same_rows_and_the_column_is_not_changed(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = two_models(servers)
    project = make_project(conn, [picture(num_images=3, steps=2)], rows=4)
    column = column_of(conn, project)
    before = repo_columns.latest_version(conn, column)
    assert before is not None
    # A label left from before the column made pictures must not score them.
    ok(
        client,
        "POST",
        f"/api/projects/{project}/gold",
        json={"column_id": column, "labels": [{"row": 0, "value": "a kite"}]},
    )

    made = ok(
        client,
        "POST",
        f"/api/projects/{project}/arenas",
        json={"column_id": column, "contenders": contenders(MODEL, OTHER), "rows": 2},
    )
    assert made["comparison"] and (made["rows"], made["human_gold"]) == (2, 0)
    work(data_dir)
    report = ok(client, "GET", f"/api/arenas/{made['id']}")

    assert report["finished"]
    assert [c["label"] for c in report["contenders"]] == [MODEL, OTHER]
    assert [c["image_model"] for c in report["contenders"]] == [MODEL, OTHER]
    for contender in report["contenders"]:
        assert (contender["status"], contender["done"], contender["models"]) == (
            "finished",
            2,
            [],
        )
        assert contender["human"] is None and contender["agent"] is None
        assert contender["tokens_per_cell"] is None
        assert contender["seconds_per_cell"] >= 0
        assert contender["projected_seconds"] is not None
    # One picture per model and row, with everything else as the column has it.
    asked = sorted((body["model_id"], body["prompt"]) for body in server.generations)
    assert len(asked) == 4 and {model for model, _ in asked} == {MODEL, OTHER}
    assert {(b["num_images"], b["steps"], b["width"]) for b in server.generations} == {(1, 2, 64)}

    listed = ok(client, "GET", f"/api/arenas/{made['id']}/rows")
    assert listed["total"] == 2
    for row in listed["rows"]:
        assert not row["differs"] and row["gold"] is None
        values = [answer["value"] for answer in row["answers"]]
        assert len(set(values)) == 2 and all(STORED.fullmatch(value) for value in values)

    after = repo_columns.latest_version(conn, column)
    assert after == before
    # What each contender ran is frozen with its run.
    frozen = [
        run.snapshot.columns[0][2].extra["image"]["model"]
        for run in repo_runs.list_arena_runs(conn, made["id"])
    ]
    assert frozen == [MODEL, OTHER]


def test_a_column_the_v1_import_made_is_compared_too(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = two_models(servers)
    old = ColumnSpec(
        name="picture",
        prompt="A picture of {note}",
        explain=False,
        extra={"ImageParams": json.dumps({"model": MODEL, "width": 64, "height": 64, "steps": 3})},
    )
    project = make_project(conn, [old], rows=1)

    ok(
        client,
        "POST",
        f"/api/projects/{project}/arenas",
        json={"column_id": column_of(conn, project), "contenders": contenders(OTHER), "rows": 1},
    )
    work(data_dir)

    [body] = server.generations
    assert (body["model_id"], body["steps"], body["width"]) == (OTHER, 3, 64)


def test_a_checked_column_is_compared_on_each_models_first_picture(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, servers: Servers
) -> None:
    server = two_models(servers)
    check = {"models": [EYES], "prompt": "Is there a shape in it?"}
    project = make_project(conn, [picture(check=check)], rows=2)

    # No chat model is asked about the pictures, so none has to be there.
    made = ok(
        client,
        "POST",
        f"/api/projects/{project}/arenas",
        json={
            "column_id": column_of(conn, project),
            "contenders": contenders(MODEL, OTHER),
            "rows": 2,
        },
    )
    work(data_dir)

    assert ok(client, "GET", f"/api/arenas/{made['id']}")["finished"]
    assert len(server.generations) == 4
    for run in repo_runs.list_arena_runs(conn, made["id"]):
        assert "check" not in run.snapshot.columns[0][2].extra["image"]


def test_what_a_comparison_of_pictures_refuses(
    client: TestClient, conn: sqlite3.Connection, servers: Servers
) -> None:
    two_models(servers)
    summary = ColumnSpec(name="summary", prompt="Describe {note}.")
    project = make_project(conn, [summary, picture(prompt="{summary}")])
    words, drawn = column_of(conn, project, "summary"), column_of(conn, project)

    text = refused(client, project, column_id=words, contenders=contenders(MODEL), rows=1)
    assert "only a column that makes images" in text
    assert "number of rows" in refused(
        client, project, column_id=drawn, contenders=contenders(MODEL)
    )
    # The column it reads is filled by a chat model, which must be named.
    assert "at least one model" in refused(
        client, project, column_id=drawn, contenders=contenders(MODEL), rows=1
    )
    assert repo_runs.list_runs(conn, project, arenas=True) == []

    made = ok(
        client,
        "POST",
        f"/api/projects/{project}/arenas",
        json={
            "column_id": drawn,
            "contenders": [{"image_model": OTHER, "models": ["chat:1b"]}],
            "rows": 1,
        },
    )
    [contender] = made["contenders"]
    assert (contender["image_model"], contender["models"]) == (OTHER, ["chat:1b"])
