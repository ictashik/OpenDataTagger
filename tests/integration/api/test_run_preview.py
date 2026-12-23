"""What a run would do, before it starts: the run preview (§20, §26). Loopback only."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from api_helpers import Api
from fastapi.testclient import TestClient

from odt.testing import FakeServer, serve

MODEL = "fake-model"
SECOND = "second:1b"


@pytest.fixture
def fake() -> Iterator[tuple[FakeServer, str]]:
    server = FakeServer(mode="ollama")
    with serve(server) as url:
        yield server, url


def add_host(api: Api, url: str, name: str = "local") -> dict[str, Any]:
    host = api.ok("POST", "/api/hosts", json={"name": name, "kind": "ollama", "base_url": url})
    probe = api.ok("POST", f"/api/hosts/{host['id']}/probe")
    assert probe["ok"], probe
    return probe["host"]


def count_cells(data_dir: Path) -> int:
    with sqlite3.connect(data_dir / "odt.sqlite3") as conn:
        return int(conn.execute("SELECT COUNT(*) FROM cells").fetchone()[0])


def test_the_preview_states_what_a_run_would_do(
    api: Api, client: TestClient, fake: tuple[FakeServer, str], data_dir: Path
) -> None:
    project_id = api.project()
    api.column(
        project_id, "verdict", type="bool", extra={"quality": {"cascade": {"to": [SECOND]}}}
    )
    path = f"/api/projects/{project_id}/runs/preview"

    # No hosts yet: the run would wait, and the preview says why.
    preview = api.ok("POST", path, json={"models": [MODEL]})
    assert preview["project_id"] == project_id
    dataset = api.ok("GET", f"/api/projects/{project_id}")["dataset"]
    assert preview["dataset_id"] == dataset["id"]
    assert preview["columns"] == ["verdict"]
    assert (preview["rows"], preview["cells"]) == (3, 3)  # every row of every column
    assert preview["models"] == [MODEL]
    assert preview["sample_rows"] is None and preview["priority"] == 0
    assert preview["machines"] == [] and preview["unprobed_hosts"] == []
    assert preview["wait_reason"] and "no machine is known" in preview["wait_reason"]
    assert [(need["column"], need["role"], need["models"], need["machines"]) for need in preview["needs"]] == [
        ("verdict", "answer", [MODEL], []),
        ("verdict", "escalation", [SECOND], []),
    ]

    # A trusted machine that has the run's model takes the answer calls; none has
    # the escalation's, so that need stays with no machine.
    host = add_host(api, fake[1])
    [machine] = host["machines"]
    label = f"local/{machine['name']}"
    preview = api.ok("POST", path, json={"models": [MODEL]})
    assert preview["wait_reason"] is None
    assert [(m["machine_id"], m["host_name"], m["name"], m["allowed"], m["reason"], m["label"])
            for m in preview["machines"]] == [
        (machine["id"], "local", machine["name"], True, None, label)
    ]
    answer, escalation = preview["needs"]
    assert (answer["role"], answer["machines"]) == ("answer", [label])
    assert (escalation["role"], escalation["machines"]) == ("escalation", [])

    # A sample narrows the rows, and the cells with them.
    preview = api.ok("POST", path, json={"models": [MODEL], "sample_rows": 2})
    assert (preview["rows"], preview["cells"], preview["sample_rows"]) == (2, 2, 2)

    # Previews wrote nothing: no run, no cells (I5).
    assert api.ok("GET", f"/api/projects/{project_id}/runs") == []
    assert count_cells(data_dir) == 0


def test_preview_refusals(api: Api, client: TestClient) -> None:
    assert client.post("/api/projects/nope/runs/preview", json={"models": [MODEL]}).status_code == 404
    project_id = api.project()
    assert client.post(f"/api/projects/{project_id}/runs/preview", json={"models": []}).status_code == 422
    # A quality spec that cannot be used is refused when the column is saved,
    # the message naming the field (quality.py's QualityError, as column_rules gives it).
    response = client.post(
        f"/api/projects/{project_id}/columns",
        json={
            "name": "verdict",
            "prompt": "Judge {text}.",
            "type": "category",
            "options": ["a", "b"],
            "extra": {"quality": {"cascade": {"to": []}}},
        },
    )
    assert response.status_code == 422, response.text
    assert "quality.cascade.to: " in response.text
