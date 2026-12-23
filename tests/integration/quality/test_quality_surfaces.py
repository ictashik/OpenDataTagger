"""Quality settings where a person meets them: saving a column, the preview, the
cell's detail, and ``odt run``."""

from __future__ import annotations

import asyncio
import secrets
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import Fleet, cell_views, completions, finish, make_project, spec
from fastapi.testclient import TestClient

from odt.api.app import create_app
from odt.cli import main
from odt.db import repo_fleet
from odt.engine import create_run, open_database, probe_host
from odt.testing import FakeServer, LoopbackServer

_ADMIN = secrets.token_hex(24)
SMALL, BIG = "small-model", "big-model"
CSV = b"note,kind\nfirst synthetic note,alpha\nsecond synthetic note,beta\n"
NOT_SURE = 'If you are not certain that your answer is right, set "sure" to false.'


@pytest.fixture
def client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("ODT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ODT_ADMIN_TOKEN", _ADMIN)
    for name in ("ODT_ALLOWED_HOSTS", "ODT_MAX_UPLOAD_MB", "ODT_WEB_DIR"):
        monkeypatch.delenv(name, raising=False)
    app = create_app()
    app.state.run_engine = False
    with TestClient(app, base_url="http://127.0.0.1:8600") as test_client:
        test_client.headers["Authorization"] = f"Bearer {_ADMIN}"
        yield test_client


def ok(client: TestClient, method: str, path: str, **kwargs: Any) -> Any:
    response = client.request(method, path, **kwargs)
    assert response.status_code < 300, (method, path, response.status_code, response.text)
    return response.json()


def project_with_data(client: TestClient) -> str:
    project = str(ok(client, "POST", "/api/projects", json={"name": "synthetic"})["id"])
    ok(client, "POST", f"/api/projects/{project}/dataset", files={"file": ("notes.csv", CSV)})
    return project


def column_body(**quality: Any) -> dict[str, Any]:
    return {
        "name": "verdict",
        "prompt": "Judge {note}.",
        "type": "category",
        "options": ["good", "bad"],
        "extra": {"quality": quality},
    }


@pytest.mark.parametrize(
    ("quality", "named"),
    [
        ({"cascade": {"to": []}}, "quality.cascade.to"),
        ({"cascade": {"to": [BIG], "values": ["unsure"]}}, "quality.cascade.values"),
        ({"consensus": {"voters": [BIG], "min_agree": 9}}, "quality.consensus.min_agree"),
        ({"cascade": {"to": [BIG]}, "verify": {"by": [BIG]}}, "quality"),
    ],
)
def test_an_invalid_setting_is_refused_when_the_column_is_saved(
    client: TestClient, quality: dict[str, Any], named: str
) -> None:
    project = project_with_data(client)

    response = client.post(f"/api/projects/{project}/columns", json=column_body(**quality))

    assert response.status_code == 422, response.text
    assert f"{named}: " in response.text
    assert ok(client, "GET", f"/api/projects/{project}/columns") == []


def test_an_invalid_change_to_a_column_is_refused_too(client: TestClient) -> None:
    project = project_with_data(client)
    body = column_body(cascade={"to": [BIG], "values": ["bad"]})
    column = ok(client, "POST", f"/api/projects/{project}/columns", json=body)

    # The options change under the escalation value.
    response = client.patch(f"/api/columns/{column['id']}", json={"options": ["good", "poor"]})

    assert response.status_code == 422, response.text
    assert "quality.cascade.values: " in response.text


def test_the_preview_shows_the_call_that_would_be_sent(client: TestClient) -> None:
    project = project_with_data(client)
    body = column_body(cascade={"to": [BIG], "not_sure": True})
    column = ok(client, "POST", f"/api/projects/{project}/columns", json=body)

    preview = ok(
        client,
        "POST",
        f"/api/projects/{project}/preview",
        json={"column_id": column["id"], "row_idx": 0},
    )

    assert preview["messages"][1]["content"].endswith(
        f"Task: Judge first synthetic note.\n\n{NOT_SURE}"
    )
    assert preview["schema"]["required"] == ["answer", "explanation", "sure"]


async def test_the_cell_detail_shows_every_vote_with_its_machine(
    client: TestClient, conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = FakeServer(mode="ollama")
    server.model_tags = [SMALL, BIG]
    server.script = lambda model, request: (
        {"answer": "good", "explanation": "plain", "sure": False}
        if model == SMALL
        else {"answer": "bad", "explanation": "on reflection"}
    )
    await fleet.add("local", server)
    project = make_project(
        conn,
        [
            spec(
                "verdict",
                type="category",
                options=("good", "bad"),
                extra={"quality": {"cascade": {"to": [BIG], "not_sure": True}}},
            )
        ],
        rows=1,
    )
    run = create_run(conn, project, models=[SMALL])
    await finish(data_dir, run.run_id)
    [view] = cell_views(conn, run.run_id)
    sent = len(completions(server))

    detail = ok(client, "GET", f"/api/cells/{view.id}")

    machine = view.machine
    assert [
        (v["role"], v["value"], v["sure"], v["explanation"], v["machine"], v["model"])
        for v in detail["votes"]
    ] == [
        ("answer", "good", False, "plain", machine, SMALL),
        ("escalation", "bad", None, "on reflection", machine, BIG),
    ]
    assert detail["votes"][0]["prompt_tokens"] == server.prompt_tokens
    assert detail["prompt"]["messages"][1]["content"].endswith(NOT_SURE)
    assert len(completions(server)) == sent  # I5: reading it asked nothing


def test_odt_run_lists_the_models_each_column_needs(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ODT_DATA_DIR", str(data_dir))
    server = FakeServer(mode="ollama")
    server.model_tags = [SMALL]
    with LoopbackServer(server) as running:
        conn = open_database(data_dir)
        try:
            host = repo_fleet.add_host(conn, "local", "ollama", running.base_url, {})
            for machine in asyncio.run(probe_host(conn, host.id)).machines:
                repo_fleet.set_trusted(conn, machine.id, True)
                label = f"local/{machine.name}"
            column = spec("verdict", extra={"quality": {"verify": {"by": [BIG]}}})
            make_project(conn, [column, spec("plain")], rows=2)
        finally:
            conn.close()

        assert main(["run", "synthetic", "--model", SMALL]) == 0

    out = capsys.readouterr().out
    assert "Models each column needs:\n" in out
    assert f"  verdict, answer: {SMALL}: {label}\n" in out
    assert f"  verdict, verdict: {BIG}: no machine has it; the run will wait\n" in out
    assert f"  plain, answer: {SMALL}: {label}\n" in out


def test_odt_run_says_nothing_about_needs_for_plain_columns(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ODT_DATA_DIR", str(data_dir))
    conn = open_database(data_dir)
    try:
        make_project(conn, [spec("plain")], rows=2)
    finally:
        conn.close()

    assert main(["run", "synthetic", "--model", SMALL]) == 0

    assert "Models each column needs" not in capsys.readouterr().out
