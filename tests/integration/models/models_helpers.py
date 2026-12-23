"""Fake model servers registered as hosts, for the model tests. Loopback only."""

from __future__ import annotations

import json
import secrets
import time
from typing import Any, Self

from fastapi.testclient import TestClient

from odt.testing import FakeServer, LoopbackServer

#: The admin token of the test server, new on each test run.
ADMIN = secrets.token_hex(24)
BASE_URL = "http://127.0.0.1:8600"


class Hosts:
    """Fake servers on loopback, each added as a host of the app under test."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.running: list[LoopbackServer] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        for running in self.running:
            running.kill()

    def start(self, server: FakeServer) -> str:
        running = LoopbackServer(server)
        url = running.start()
        self.running.append(running)
        return url

    def add(self, name: str, server: FakeServer, kind: str = "ollama", *, probe: bool = True) -> str:
        """Start ``server``, add it as a host, probe it; returns the host's id."""
        body = {"name": name, "kind": kind, "base_url": self.start(server)}
        added = self.client.post("/api/hosts", json=body)
        assert added.status_code == 201, added.text
        host_id = str(added.json()["id"])
        if probe:
            probed = self.client.post(f"/api/hosts/{host_id}/probe").json()
            assert probed["ok"], probed
        return host_id

    def models(self, host_id: str) -> dict[str, Any]:
        answered = self.client.get(f"/api/hosts/{host_id}/models")
        assert answered.status_code == 200, answered.text
        return dict(answered.json())

    def installed(self, host_id: str) -> list[str]:
        return [m["name"] for m in self.models(host_id)["models"] if m["installed"]]

    def machine_models(self, host_id: str) -> list[str]:
        """What ODT has recorded the host's machine as holding."""
        [host] = [h for h in self.client.get("/api/hosts").json() if h["id"] == host_id]
        return [model for machine in host["machines"] for model in machine["models"]]

    def pull(self, host_id: str, name: str, **body: Any) -> dict[str, Any]:
        started = self.client.post(
            f"/api/hosts/{host_id}/models/pull", json={"name": name, **body}
        )
        assert started.status_code == 202, started.text
        return dict(started.json())

    def finished(self, host_id: str, job_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Follow a job to its end: ``(the last answer, every answer)``."""
        seen: list[dict[str, Any]] = []
        deadline = time.monotonic() + 30
        while True:
            answered = self.client.get(f"/api/hosts/{host_id}/models/pull/{job_id}")
            assert answered.status_code == 200, answered.text
            seen.append(answered.json())
            if seen[-1]["state"] in ("complete", "error"):
                return seen[-1], seen
            assert time.monotonic() < deadline, f"the job never ended: {json.dumps(seen[-1])}"
            time.sleep(0.02)
