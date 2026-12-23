"""Fixtures for the security tests (T51). Synthetic data only, new data
directory for every test, no request to a machine that is not one of ours."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odt.api.app import create_app
from odt.db import open_db

#: The token of every test server: new on every test run, never real (I7).
ADMIN = secrets.token_hex(24)

BASE_URL = "http://127.0.0.1:8600"


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    monkeypatch.setenv("ODT_DATA_DIR", str(directory))
    monkeypatch.setenv("ODT_ADMIN_TOKEN", ADMIN)
    for name in ("ODT_ALLOWED_HOSTS", "ODT_MAX_UPLOAD_MB", "ODT_WEB_DIR", "ODT_PLAN_ROOTS"):
        monkeypatch.delenv(name, raising=False)
    return directory


@pytest.fixture
def app(data_dir: Path) -> FastAPI:
    application = create_app()
    application.state.run_engine = False
    return application


@pytest.fixture
def anon(app: FastAPI) -> Iterator[TestClient]:
    """Not signed in."""
    with TestClient(app, base_url=BASE_URL) as test_client:
        yield test_client


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """Signed in with the token, as a program would be."""
    with TestClient(app, base_url=BASE_URL) as test_client:
        test_client.headers["Authorization"] = f"Bearer {ADMIN}"
        yield test_client


@pytest.fixture
def conn(data_dir: Path) -> Iterator[sqlite3.Connection]:
    data_dir.mkdir(parents=True, exist_ok=True)
    connection = open_db(data_dir / "odt.sqlite3")
    try:
        yield connection
    finally:
        connection.close()
