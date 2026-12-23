"""Fixtures for the image tests: a data directory, its database and fake image
servers."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from images_helpers import Servers

from odt.api.app import create_app
from odt.engine import open_database

#: The admin token of the test server, new on each test run.
ADMIN = secrets.token_hex(24)


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    monkeypatch.setenv("ODT_DATA_DIR", str(directory))
    return directory


@pytest.fixture
def conn(data_dir: Path) -> Iterator[sqlite3.Connection]:
    connection = open_database(data_dir)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def servers(conn: sqlite3.Connection) -> Iterator[Servers]:
    with Servers(conn) as found:
        yield found


@pytest.fixture
def client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The app on the same data directory, without its engine, signed in."""
    monkeypatch.setenv("ODT_ADMIN_TOKEN", ADMIN)
    for name in ("ODT_ALLOWED_HOSTS", "ODT_WEB_DIR"):
        monkeypatch.delenv(name, raising=False)
    app = create_app()
    app.state.run_engine = False
    with TestClient(app, base_url="http://127.0.0.1:8600") as found:
        found.headers["Authorization"] = f"Bearer {ADMIN}"
        yield found
