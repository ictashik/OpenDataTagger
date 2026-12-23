"""Night shift over HTTP (DESIGN §24, §26): a machine's hours, a run's start
time and what the schedule says now. The server's clock is one the test holds."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from api_helpers import Api
from fastapi.testclient import TestClient

from odt.api.state import DB_FILENAME
from odt.contracts import MachineInfo
from odt.db import connect, repo_fleet
from odt.engine import runs

NOON = datetime(2026, 1, 5, 12).astimezone()
TONIGHT = datetime(2026, 1, 5, 22).astimezone()
NIGHT = {"days": None, "from": "22:00", "to": "07:00"}


@pytest.fixture(autouse=True)
def noon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runs, "local_now", lambda: NOON)


@pytest.fixture
def machine(api: Api, data_dir: Path) -> str:
    """A trusted machine, as a probe would record it."""
    host = api.ok(
        "POST",
        "/api/hosts",
        json={"name": "h", "kind": "ollama", "base_url": "http://127.0.0.1:1"},
    )
    conn = connect(data_dir / DB_FILENAME)
    try:
        info = MachineInfo("synthetic-box", True, ("tiny:1b",), 1, 8192, "0.1")
        found = repo_fleet.record_machines(conn, host["id"], [info])[0]
        repo_fleet.set_trusted(conn, found.id, True)
        return found.id
    finally:
        conn.close()


def schedule(api: Api) -> Any:
    [found] = api.ok("GET", "/api/schedule")["machines"]
    return found


def test_hours_are_set_shown_and_cleared(api: Api, machine: str) -> None:
    path = f"/api/machines/{machine}"
    assert api.ok("GET", "/api/schedule")["now"] == NOON.isoformat()
    assert schedule(api) == {"machine_id": machine, "hours": None, "closed": None}

    api.ok("PATCH", path, json={"hours": [{"from": "22:00", "to": "07:00"}]})
    said = f"outside its hours until {TONIGHT.isoformat(timespec='minutes')}"
    assert schedule(api) == {"machine_id": machine, "hours": [NIGHT], "closed": said}

    api.ok("PATCH", path, json={"drained": False})  # hours left out: as they are
    assert schedule(api)["hours"] == [NIGHT]

    weekend = {"days": [5, 6], "from": "00:00", "to": "24:00"}
    api.ok("PATCH", path, json={"hours": [NIGHT, weekend]})
    assert schedule(api)["hours"] == [NIGHT, weekend]

    api.ok("PATCH", path, json={"hours": None})
    assert schedule(api)["hours"] is None


@pytest.mark.parametrize(
    "hours",
    [
        [],
        "22:00-07:00",
        [{"from": "22:00"}],
        [{"from": "22:00", "to": "22:00"}],
        [{"from": "25:00", "to": "07:00"}],
        [{"days": [], "from": "22:00", "to": "07:00"}],
        [{"days": [7], "from": "22:00", "to": "07:00"}],
        [{"from": "22:00", "to": "07:00", "until": "x"}],
    ],
)
def test_bad_hours_are_refused_and_change_nothing(
    api: Api, client: TestClient, machine: str, hours: object
) -> None:
    path = f"/api/machines/{machine}"
    api.ok("PATCH", path, json={"hours": [NIGHT]})
    assert client.patch(path, json={"hours": hours, "drained": True}).status_code == 422
    assert schedule(api)["hours"] == [NIGHT]
    [host] = api.ok("GET", "/api/hosts")
    assert host["machines"][0]["drained"] is False


def test_a_run_is_created_to_start_later(api: Api, client: TestClient, machine: str) -> None:
    api.ok("PATCH", f"/api/machines/{machine}", json={"hours": [NIGHT]})
    project = api.project()
    api.column(project, "mood")
    body = {"models": ["tiny:1b"], "start_after": TONIGHT.isoformat()}
    said = f"scheduled to start at {TONIGHT.isoformat()}"

    preview = api.ok("POST", f"/api/projects/{project}/runs/preview", json=body)
    run = api.ok("POST", f"/api/projects/{project}/runs", json=body)

    assert preview["wait_reason"] == said
    assert [choice["reason"] for choice in preview["machines"]] == [None]
    assert (run["status"], run["wait_reason"]) == ("waiting", said)
    assert api.ok("GET", f"/api/runs/{run['id']}")["wait_reason"] == said


@pytest.mark.parametrize("start", ["2026-01-05T22:00:00", "tonight", "22:00"])
def test_a_start_time_needs_an_offset(
    api: Api, client: TestClient, machine: str, start: str
) -> None:
    project = api.project()
    api.column(project, "mood")
    body = {"models": ["tiny:1b"], "start_after": start}
    for path in ("runs/preview", "runs"):
        response = client.post(f"/api/projects/{project}/{path}", json=body)
        assert response.status_code == 422, response.text
        assert "offset" in response.json()["detail"]
    assert api.ok("GET", f"/api/projects/{project}/runs") == []
