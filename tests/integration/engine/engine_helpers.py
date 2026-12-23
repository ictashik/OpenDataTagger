"""Shared helpers of the engine tests. Synthetic data only, loopback only."""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
import time
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any, Self

from odt.contracts import ColumnSpec
from odt.db import repo_attempts, repo_cells, repo_columns, repo_datasets, repo_fleet, repo_projects
from odt.engine import Engine, probe_host
from odt.testing import FakeServer, LoggedRequest, LoopbackServer

MODEL = "fake-model"
COMPLETIONS = ("/v1/chat/completions", "/batch/v1/chat/completions")


class Fleet:
    """Fake servers on loopback, registered as hosts."""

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
        name: str,
        server: FakeServer | None = None,
        *,
        slots: int = 1,
        trusted: bool | None = None,
    ) -> FakeServer:
        """Start a server, add it as a host and probe it."""
        if server is None:
            server = FakeServer(mode="ollama")
        server.honour_schema = True
        running = LoopbackServer(server)
        url = running.start()
        self.running[name] = running
        host = repo_fleet.add_host(self.conn, name, server.mode, url, {"max_concurrency": slots})
        result = await probe_host(self.conn, host.id)
        assert result.ok, result.error
        if trusted is not None:
            for machine in result.machines:
                repo_fleet.set_trusted(self.conn, machine.id, trusted)
        return server

    def machine(self, host_name: str, machine_name: str | None = None) -> repo_fleet.Machine:
        host = repo_fleet.get_host_by_name(self.conn, host_name)
        assert host is not None
        machines = repo_fleet.list_machines(self.conn, host.id)
        return next(m for m in machines if m.name == (machine_name or machines[0].name))


def make_project(
    conn: sqlite3.Connection,
    specs: Sequence[ColumnSpec],
    rows: int = 3,
    *,
    name: str = "synthetic",
    **project_fields: Any,
) -> str:
    project = repo_projects.create(conn, name, **project_fields)
    data = [{"note": f"synthetic note {i:05d}", "tag": "x" if i % 2 else "y"} for i in range(rows)]
    dataset = repo_datasets.create_dataset(
        conn, project.id, "synthetic.csv", ["note", "tag"], rows, "0" * 64
    )
    repo_datasets.insert_rows(conn, dataset.id, data)
    for position, spec in enumerate(specs):
        repo_columns.create_column(conn, project.id, spec.name, position, spec)
    return project.id


def spec(name: str, **fields: Any) -> ColumnSpec:
    fields.setdefault("prompt", f"Fill in {name}.")
    return ColumnSpec(name=name, **fields)


def engine(data_dir: Path, **options: Any) -> Engine:
    options.setdefault("tick_s", 0.02)
    options.setdefault("probe_interval_s", 0.3)
    return Engine(data_dir, **options)


async def finish(data_dir: Path, run_id: str | None = None, timeout: float = 20.0) -> None:
    await asyncio.wait_for(engine(data_dir).run_until_idle(run_id=run_id), timeout)


@contextlib.asynccontextmanager
async def running_engine(data_dir: Path, **options: Any) -> AsyncIterator[Engine]:
    """An engine working in the background until the block ends."""
    worker = engine(data_dir, **options)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_forever(stop))
    try:
        yield worker
    finally:
        stop.set()
        await asyncio.wait_for(task, 10)


async def until(condition: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        await asyncio.sleep(0.01)


def completions(server: FakeServer) -> list[LoggedRequest]:
    return [request for request in server.requests if request.path in COMPLETIONS]


def user_text(request: LoggedRequest) -> str:
    return str(request.json_body()["messages"][1]["content"])


def cell_views(conn: sqlite3.Connection, run_id: str) -> list[repo_cells.CellView]:
    return repo_cells.cells_by_row_range(conn, run_id, 0, 10**9)


def counts(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    return repo_cells.status_counts(conn, run_id)


def outcomes(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    return repo_attempts.count_outcomes(conn, run_id)
