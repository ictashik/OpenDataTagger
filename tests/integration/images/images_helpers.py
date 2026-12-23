"""Shared helpers of the image tests. Synthetic data and made-up pictures,
loopback only."""

from __future__ import annotations

import asyncio
import base64
import re
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Self

from odt.contracts import ColumnSpec
from odt.db import repo_cells, repo_columns, repo_datasets, repo_fleet, repo_images, repo_projects
from odt.engine import Engine, probe_host
from odt.testing import LoopbackServer
from odt.testing.fake_sd import MODEL, FakeSdServer
from odt.testing.fake_server import FakeServer, Mode, Script

#: The made-up vision model of the fake chat servers.
EYES = "see:1b"
#: Where ODT may write an image: nothing from a row is part of it.
STORED = re.compile(r"files/[0-9a-f]{32}/images/[0-9a-f]{32}\.(png|jpg)")


class Servers:
    """Fake image servers on loopback, registered as ``sd`` hosts."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.running: dict[str, LoopbackServer] = {}

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        for running in self.running.values():
            running.kill()

    async def add(
        self,
        name: str = "pictures",
        server: FakeSdServer | None = None,
        *,
        slots: int = 1,
        trusted: bool | None = None,
    ) -> FakeSdServer:
        """Start a server, add it as a host and probe it."""
        server = server or FakeSdServer()
        server.fail_completions_only = True  # a switch breaks generations, not probes
        running = LoopbackServer(server)
        url = running.start()
        self.running[name] = running
        host = repo_fleet.add_host(self.conn, name, "sd", url, {"max_concurrency": slots})
        result = await probe_host(self.conn, host.id)
        assert result.ok, result.error
        if trusted is not None:
            for machine in result.machines:
                repo_fleet.set_trusted(self.conn, machine.id, trusted)
        return server

    async def add_chat(
        self,
        name: str = "eyes",
        server: FakeServer | None = None,
        *,
        mode: Mode = "ollama",
        trusted: bool | None = None,
    ) -> FakeServer:
        """A fake model server that serves :data:`EYES`, added as a host."""
        if server is None:
            server = FakeServer(mode)
            server.model_tags = [EYES]
            server.honour_schema = True
        server.fail_completions_only = True
        running = LoopbackServer(server)
        url = running.start()
        self.running[name] = running
        host = repo_fleet.add_host(self.conn, name, mode, url, {"max_concurrency": 1})
        result = await probe_host(self.conn, host.id)
        assert result.ok, result.error
        if trusted is not None:
            for machine in result.machines:
                repo_fleet.set_trusted(self.conn, machine.id, trusted)
        return server

    def machine(self, host_name: str = "pictures") -> repo_fleet.Machine:
        host = repo_fleet.get_host_by_name(self.conn, host_name)
        assert host is not None
        [machine] = repo_fleet.list_machines(self.conn, host.id)
        return machine


def picture(
    name: str = "picture",
    prompt: str = "A picture of {note}",
    fields: dict[str, Any] | None = None,
    **settings: Any,
) -> ColumnSpec:
    """An image column; ``settings`` go into ``extra["image"]``."""
    image = {"model": MODEL, "width": 64, "height": 64, "steps": 1, **settings}
    return ColumnSpec(
        name=name, prompt=prompt, explain=False, extra={"image": image}, **(fields or {})
    )


def make_project(
    conn: sqlite3.Connection,
    specs: Sequence[ColumnSpec],
    rows: int = 3,
    *,
    tags: Sequence[str] | None = None,
    name: str = "synthetic",
) -> str:
    """A project over the data columns ``note`` and ``tag``."""
    project = repo_projects.create(conn, name)
    if tags is not None:
        rows = len(tags)
    data = [
        {"note": f"synthetic note {i:05d}", "tag": tags[i] if tags is not None else f"t{i}"}
        for i in range(rows)
    ]
    dataset = repo_datasets.create_dataset(
        conn, project.id, "synthetic.csv", ["note", "tag"], rows, "0" * 64
    )
    repo_datasets.insert_rows(conn, dataset.id, data)
    for position, spec in enumerate(specs):
        repo_columns.create_column(conn, project.id, spec.name, position, spec)
    return project.id


async def finish(data_dir: Path, run_id: str, timeout: float = 40.0, **options: Any) -> None:
    engine = Engine(data_dir, tick_s=0.02, probe_interval_s=0.3)
    await asyncio.wait_for(engine.run_until_idle(run_id=run_id, **options), timeout)


def views(conn: sqlite3.Connection, run_id: str) -> list[repo_cells.CellView]:
    return repo_cells.cells_by_row_range(conn, run_id, 0, 10**9)


def counts(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    return repo_cells.status_counts(conn, run_id)


def images_of(conn: sqlite3.Connection, cell_id: int) -> list[repo_images.Image]:
    return repo_images.of_cells(conn, [cell_id]).get(cell_id, [])


def stored_files(data_dir: Path) -> set[str]:
    """Every file under ``files/``, relative to the data directory."""
    found = (data_dir / "files").rglob("*")
    return {path.relative_to(data_dir).as_posix() for path in found if path.is_file()}


def seeds_by_prompt(server: FakeSdServer) -> dict[str, list[int]]:
    """The seeds each prompt was asked with, in order."""
    found: dict[str, list[int]] = {}
    for body in server.generations:
        found.setdefault(body["prompt"], []).append(body["seed"])
    return found


def asked(server: FakeSdServer) -> int:
    """How many generations the server was sent."""
    return sum(1 for request in server.requests if request.path == "/generate")


def judging(*verdicts: bool) -> Script:
    """A fake vision model that says these in turn, then the last one again."""
    said = list(verdicts)

    def script(model: str, request: dict[str, Any]) -> dict[str, Any]:
        ok = said.pop(0) if len(said) > 1 else said[0]
        return {"ok": ok, "reason": "it looks right" if ok else "it looks wrong"}

    return script


def calls(server: FakeServer) -> list[dict[str, Any]]:
    """The bodies of the completions a chat server was sent."""
    return [r.json_body() for r in server.requests if r.path.endswith("/chat/completions")]


def shown(body: dict[str, Any]) -> list[Any]:
    """The ``image_url`` parts of a completion's user message."""
    content = body["messages"][-1]["content"]
    if isinstance(content, str):
        return []
    return [part["image_url"] for part in content if part["type"] == "image_url"]


def data_uri(data_dir: Path, file: str) -> str:
    """What a call that sends the stored image ``file`` must carry."""
    kind = "jpeg" if file.endswith(".jpg") else "png"
    encoded = base64.b64encode((data_dir / file).read_bytes()).decode("ascii")
    return f"data:image/{kind};base64,{encoded}"
