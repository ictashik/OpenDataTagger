"""Fixtures for the MCP tests: a temporary data directory, a working folder, a
fake Ollama on loopback. Synthetic data only."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from mcp_helpers import Agent

from odt.db import repo_fleet
from odt.engine import Engine, open_database, probe_host
from odt.mcp_server.server import build_server
from odt.testing import FakeServer, LoopbackServer


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "data"
    monkeypatch.setenv("ODT_DATA_DIR", str(path))
    monkeypatch.delenv("ODT_PLAN_ROOTS", raising=False)
    return path


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def conn(data_dir: Path) -> Iterator[sqlite3.Connection]:
    connection = open_database(data_dir)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def fake() -> FakeServer:
    server = FakeServer(mode="ollama")
    server.honour_schema = True
    return server


@pytest.fixture
def host(conn: sqlite3.Connection, fake: FakeServer) -> Iterator[str]:
    """The fake server as the host ``local``, probed and therefore trusted."""
    with LoopbackServer(fake) as running:
        added = repo_fleet.add_host(conn, "local", "ollama", running.base_url)
        assert asyncio.run(probe_host(conn, added.id)).ok
        yield running.base_url


@pytest.fixture
def agent(data_dir: Path, folder: Path) -> Agent:
    return Agent(build_server(folder))


@pytest.fixture
def work(data_dir: Path) -> object:
    """Run the engine here until nothing is left to do."""

    async def run() -> None:
        await Engine(data_dir).run_until_idle(return_when_waiting=True)

    return run
