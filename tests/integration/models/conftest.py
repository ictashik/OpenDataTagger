"""An app on an empty data directory, and fake servers for its hosts."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models_helpers import ADMIN, BASE_URL, Hosts

from odt.api.app import create_app
from odt.providers import catalog

#: What the computer under test is said to hold, whatever it really holds.
THIS_COMPUTER = catalog.System(
    source="this computer",
    backend="cuda",
    device="Test GPU",
    vram_total_mb=8000,
    ram_mb=16000,
    disk_total_bytes=500_000_000_000,
    disk_free_bytes=200_000_000_000,
)


@pytest.fixture(autouse=True)
def this_computer(monkeypatch: pytest.MonkeyPatch) -> catalog.System:
    monkeypatch.delenv("ODT_ALLOW_CLOUD_MODELS", raising=False)
    monkeypatch.setattr(catalog, "this_computer", lambda: THIS_COMPUTER)
    return THIS_COMPUTER


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    monkeypatch.setenv("ODT_DATA_DIR", str(directory))
    monkeypatch.setenv("ODT_ADMIN_TOKEN", ADMIN)
    for name in ("ODT_ALLOWED_HOSTS", "ODT_WEB_DIR"):
        monkeypatch.delenv(name, raising=False)
    return directory


@pytest.fixture
def app(data_dir: Path) -> FastAPI:
    application = create_app()
    application.state.run_engine = False
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, base_url=BASE_URL) as found:
        found.headers["Authorization"] = f"Bearer {ADMIN}"
        yield found


@pytest.fixture
def hosts(client: TestClient) -> Iterator[Hosts]:
    with Hosts(client) as found:
        yield found
