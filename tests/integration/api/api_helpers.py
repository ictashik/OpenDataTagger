"""Shared constants and set-up shortcuts of the API tests. Synthetic data only."""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

#: The admin token of every test server, new on each test run.
ADMIN = secrets.token_hex(24)
BASE_URL = "http://127.0.0.1:8600"

CSV = b"text,kind\nfirst synthetic note,alpha\nsecond synthetic note,beta\nthird,alpha\n"


class Api:
    """Shortcuts that fail loudly when a set-up step is refused."""

    def __init__(self, client: TestClient) -> None:
        self.client = client

    def ok(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.client.request(method, path, **kwargs)
        assert response.status_code < 300, (method, path, response.status_code, response.text)
        return response.json() if response.content else None

    def project(self, name: str = "synthetic", data: bytes | None = CSV) -> str:
        project_id = str(self.ok("POST", "/api/projects", json={"name": name})["id"])
        if data is not None:
            self.upload(project_id, data)
        return project_id

    def upload(self, project_id: str, data: bytes, filename: str = "notes.csv") -> Any:
        return self.ok(
            "POST", f"/api/projects/{project_id}/dataset", files={"file": (filename, data)}
        )

    def column(self, project_id: str, name: str, **spec: Any) -> Any:
        body = {"name": name, "prompt": f"Give the {name} of {{text}}.", **spec}
        return self.ok("POST", f"/api/projects/{project_id}/columns", json=body)


@contextmanager
def live_server(app: FastAPI) -> Iterator[str]:
    """The app on a real loopback socket: an endless event stream cannot be read
    through the in-process test client."""
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", lifespan="on")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert thread.is_alive() and time.monotonic() < deadline, "the server did not start"
        time.sleep(0.01)
    try:
        port = server.servers[0].sockets[0].getsockname()[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        app.state.odt.stopping.set()
        server.should_exit = True
        thread.join(10)
        assert not thread.is_alive()


def read_events(response: httpx.Response) -> Iterator[tuple[str, str | None, Any]]:
    """``(event, id, data)`` of a server-sent event stream."""
    fields: dict[str, str] = {}
    for line in response.iter_lines():
        if line:
            name, _, value = line.partition(": ")
            fields[name] = value
            continue
        if "event" in fields:
            yield fields["event"], fields.get("id"), json.loads(fields["data"])
        fields = {}
