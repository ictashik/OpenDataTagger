"""The fixtures of the gold and arena tests."""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
from arena_helpers import ERRORS, STRONG, WEAK, World, judged
from fastapi.testclient import TestClient

from odt.api.app import create_app
from odt.engine import open_database
from odt.testing import FakeServer, LoopbackServer

_ADMIN = secrets.token_hex(24)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("ODT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("ODT_ADMIN_TOKEN", _ADMIN)
    for name in ("ODT_ALLOWED_HOSTS", "ODT_MAX_UPLOAD_MB", "ODT_WEB_DIR"):
        monkeypatch.delenv(name, raising=False)
    server = FakeServer(mode="ollama")
    server.model_tags = [WEAK, STRONG]
    server.honour_schema = True
    server.script = judged(ERRORS)
    app = create_app()
    app.state.run_engine = False
    with LoopbackServer(server) as running:
        with TestClient(app, base_url="http://127.0.0.1:8600") as client:
            client.headers["Authorization"] = f"Bearer {_ADMIN}"
            conn = open_database(data_dir)
            try:
                made = World(client, conn, data_dir, server, running.base_url)
                made.add_host()
                yield made
            finally:
                conn.close()
