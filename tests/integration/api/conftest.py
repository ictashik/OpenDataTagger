"""An app on an empty data directory. Synthetic data only."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from api_helpers import ADMIN, BASE_URL, Api
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odt.api.app import create_app


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    monkeypatch.setenv("ODT_DATA_DIR", str(directory))
    monkeypatch.setenv("ODT_ADMIN_TOKEN", ADMIN)
    for name in ("ODT_ALLOWED_HOSTS", "ODT_MAX_UPLOAD_MB", "ODT_WEB_DIR"):
        monkeypatch.delenv(name, raising=False)
    return directory


@pytest.fixture
def app(data_dir: Path) -> FastAPI:
    application = create_app()
    application.state.run_engine = False
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """Signed in with the token, as a program would be."""
    with TestClient(app, base_url=BASE_URL) as test_client:
        test_client.headers["Authorization"] = f"Bearer {ADMIN}"
        yield test_client


@pytest.fixture
def anon(app: FastAPI) -> Iterator[TestClient]:
    """Not signed in."""
    with TestClient(app, base_url=BASE_URL) as test_client:
        yield test_client


@pytest.fixture
def api(client: TestClient) -> Api:
    return Api(client)
