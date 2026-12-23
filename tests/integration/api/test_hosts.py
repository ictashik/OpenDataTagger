"""Hosts and machines (§11, §15). No request leaves this computer."""

from __future__ import annotations

from pathlib import Path

import pytest
from api_helpers import Api
from fastapi.testclient import TestClient

from odt.api.state import DB_FILENAME
from odt.contracts import MachineInfo
from odt.db import connect, repo_fleet


def add_machine(data_dir: Path, host_id: str, *, trusted: bool = True) -> str:
    """As a probe would record it."""
    conn = connect(data_dir / DB_FILENAME)
    try:
        info = MachineInfo("synthetic-box", True, ("tiny:1b",), 2, 8192, "0.1")
        machine = repo_fleet.record_machines(conn, host_id, [info])[0]
        repo_fleet.set_trusted(conn, machine.id, trusted)
        return machine.id
    finally:
        conn.close()


def test_add_change_and_remove_a_host(api: Api, client: TestClient) -> None:
    host = api.ok(
        "POST",
        "/api/hosts",
        json={"name": "local", "kind": "ollama", "base_url": "http://127.0.0.1:11434/"},
    )
    assert host["base_url"] == "http://127.0.0.1:11434"
    assert (host["max_concurrency"], host["enabled"], host["machines"]) == (1, True, [])
    path = f"/api/hosts/{host['id']}"
    changed = api.ok("PATCH", path, json={"max_concurrency": 4, "enabled": False})
    assert (changed["max_concurrency"], changed["enabled"]) == (4, False)
    assert api.ok("GET", "/api/hosts") == [changed]
    assert client.delete(path).status_code == 204
    assert api.ok("GET", "/api/hosts") == []
    assert client.delete(path).status_code == 404
    assert client.patch(path, json={"enabled": True}).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"name": "a/b", "kind": "ollama", "base_url": "http://127.0.0.1:1"},
        {"name": " ", "kind": "ollama", "base_url": "http://127.0.0.1:1"},
        {"name": "a", "kind": "vllm", "base_url": "http://127.0.0.1:1"},
        {"name": "a", "kind": "ollama", "base_url": "127.0.0.1:1"},
        {"name": "a", "kind": "ollama", "base_url": "file:///etc/hosts"},
        {"name": "a", "kind": "ollama", "base_url": "http://u:p@127.0.0.1:1"},
        {"name": "a", "kind": "ollama", "base_url": "http://127.0.0.1:1/?k=v"},
        {"name": "a", "kind": "ollama", "base_url": "http://127.0.0.1:port"},
        {"name": "a", "kind": "ollama", "base_url": "http://127.0.0.1:1", "max_concurrency": 0},
    ],
)
def test_a_bad_host_is_refused(client: TestClient, body: dict[str, object]) -> None:
    assert client.post("/api/hosts", json=body).status_code == 422
    assert client.get("/api/hosts").json() == []


def test_host_names_are_unique(api: Api, client: TestClient) -> None:
    body = {"name": "one", "kind": "router", "base_url": "http://127.0.0.1:1"}
    api.ok("POST", "/api/hosts", json=body)
    assert client.post("/api/hosts", json=body).status_code == 409


def test_trust_and_drain_a_machine(api: Api, client: TestClient, data_dir: Path) -> None:
    host = api.ok(
        "POST",
        "/api/hosts",
        json={"name": "h", "kind": "ollama", "base_url": "http://127.0.0.1:1"},
    )
    machine_id = add_machine(data_dir, host["id"], trusted=False)
    path = f"/api/machines/{machine_id}"
    machine = api.ok("PATCH", path, json={"trusted": True})
    assert (machine["trusted"], machine["drained"]) == (True, False)
    machine = api.ok("PATCH", path, json={"drained": True})
    assert (machine["trusted"], machine["drained"]) == (True, True)
    assert api.ok("GET", "/api/hosts")[0]["machines"] == [machine]
    assert client.patch("/api/machines/nope", json={"trusted": True}).status_code == 404
    project = api.ok("POST", "/api/projects", json={"name": "p", "allowed_machines": [machine_id]})
    assert project["allowed_machines"] == [machine_id]


@pytest.mark.parametrize(
    ("kind", "new_url", "keeps_trust"),
    [
        ("ollama", "http://127.0.0.1:2", True),
        ("ollama", "http://192.0.2.10:11434", False),
        ("router", "http://127.0.0.1:2", False),
        ("sd", "http://127.0.0.1:2", True),  # an image server is one machine, as ollama is
        ("sd", "http://192.0.2.10:7860", False),
    ],
)
def test_a_new_address_does_not_inherit_trust(
    api: Api, data_dir: Path, kind: str, new_url: str, keeps_trust: bool
) -> None:
    """I4: trust belongs to what answered at the old address."""
    host = api.ok(
        "POST", "/api/hosts", json={"name": "h", "kind": kind, "base_url": "http://127.0.0.1:1"}
    )
    add_machine(data_dir, host["id"])
    changed = api.ok("PATCH", f"/api/hosts/{host['id']}", json={"base_url": new_url})
    assert changed["machines"][0]["trusted"] is keeps_trust
