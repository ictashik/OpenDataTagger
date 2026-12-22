"""Shared constants and set-up shortcuts of the API tests. Synthetic data only."""

from __future__ import annotations

import secrets
from typing import Any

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
