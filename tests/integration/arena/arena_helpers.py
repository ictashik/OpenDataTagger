"""An arena's world: an app and an engine on one data directory, a fake Ollama
on loopback with two models. Synthetic data only."""

from __future__ import annotations

import asyncio
import csv
import io
import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from odt.db import repo_fleet
from odt.engine import Engine, probe_host
from odt.testing import FakeServer

WEAK, STRONG = "weak-model", "strong-model"
ROWS = 30


def gold_of(row: int) -> str:
    """The right answer of a synthetic row."""
    return "good" if row % 2 == 0 else "bad"


def other(value: str) -> str:
    return "bad" if value == "good" else "good"


#: The rows each model gets wrong.
ERRORS = {STRONG: frozenset({3, 10, 17}), WEAK: frozenset(range(12))}


def row_of(request: dict[str, Any]) -> int:
    found = re.search(r"synthetic note (\d{5})", request["messages"][1]["content"])
    assert found is not None, request
    return int(found.group(1))


def judged(errors: dict[str, frozenset[int]]) -> Callable[[str, dict[str, Any]], Any]:
    """A script: every model answers right except on its error rows."""

    def script(model: str, request: dict[str, Any]) -> Any:
        row = row_of(request)
        value = gold_of(row)
        if row in errors.get(model, frozenset()):
            value = other(value)
        return {"answer": value, "explanation": f"row {row} reads {value}"}

    return script


def data_csv(rows: int = ROWS) -> bytes:
    """``note`` names the row; ``truth`` is an answer key kept from the model."""
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(["note", "truth"])
    for row in range(rows):
        writer.writerow([f"synthetic note {row:05d}", gold_of(row)])
    return text.getvalue().encode()


@dataclass
class World:
    client: TestClient
    conn: sqlite3.Connection
    data_dir: Path
    server: FakeServer
    url: str

    def ok(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.client.request(method, path, **kwargs)
        assert response.status_code < 300, (method, path, response.status_code, response.text)
        return response.json() if response.content else None

    def refused(self, method: str, path: str, **kwargs: Any) -> str:
        response = self.client.request(method, path, **kwargs)
        assert 400 <= response.status_code < 500, (path, response.status_code, response.text)
        return response.text

    def add_host(self) -> None:
        host = repo_fleet.add_host(self.conn, "local", "ollama", self.url, {"max_concurrency": 1})
        assert asyncio.run(probe_host(self.conn, host.id)).ok

    def project(self, name: str = "synthetic", rows: int = ROWS) -> str:
        project_id = str(self.ok("POST", "/api/projects", json={"name": name})["id"])
        self.ok(
            "POST",
            f"/api/projects/{project_id}/dataset",
            files={"file": ("notes.csv", data_csv(rows))},
        )
        return project_id

    def column(self, project_id: str, name: str = "sentiment", **spec: Any) -> str:
        body = {
            "name": name,
            "prompt": f"Give the {name} of {{note}}.",
            "type": "category",
            "options": ["good", "bad"],
            "context": ["note"],
            **spec,
        }
        return str(self.ok("POST", f"/api/projects/{project_id}/columns", json=body)["id"])

    def label(
        self, project_id: str, column_id: str, rows: Sequence[int] = range(ROWS)
    ) -> dict[str, Any]:
        labels = [{"row": row, "value": gold_of(row)} for row in rows]
        answer = self.ok(
            "POST",
            f"/api/projects/{project_id}/gold",
            json={"column_id": column_id, "labels": labels},
        )
        assert isinstance(answer, dict)
        return answer

    def gold(self, project_id: str, column_id: str) -> Any:
        return self.ok("GET", f"/api/projects/{project_id}/gold?column_id={column_id}")

    def arena(
        self, project_id: str, column_id: str, *models: str, **body: Any
    ) -> dict[str, Any]:
        contenders = body.pop("contenders", [{"models": [model]} for model in models])
        made = self.ok(
            "POST",
            f"/api/projects/{project_id}/arenas",
            json={"column_id": column_id, "contenders": contenders, **body},
        )
        assert isinstance(made, dict)
        return made

    def work(self) -> None:
        """Run the engine until nothing is left."""
        engine = Engine(self.data_dir, tick_s=0.02, probe_interval_s=0.3)

        async def idle() -> None:
            await asyncio.wait_for(engine.run_until_idle(), 40)

        asyncio.run(idle())

    def count(self, table: str) -> int:
        return int(self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
