"""Logs hold no row data and no token (DESIGN §15), and the one place the
admin token is printed is written down here so that its risk is visible
(``docs/v2/SECURITY.md``: a service that keeps stderr ends up holding the
token for as long as it keeps the log)."""

from __future__ import annotations

import logging
import sqlite3

import pytest
from conftest import BASE_URL
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_datasets, repo_fleet, repo_projects
from odt.engine import Engine, create_run, probe_host
from odt.mcp_server.server import _answering
from odt.testing import FakeServer, LoopbackServer


class TestTheTokenIsPrintedOnce:
    def test_first_start_prints_it_and_later_starts_do_not(
        self, data_dir, monkeypatch: pytest.MonkeyPatch, capsys
    ) -> None:
        from odt.api.app import create_app

        monkeypatch.delenv("ODT_ADMIN_TOKEN", raising=False)
        application = create_app()
        application.state.run_engine = False
        with TestClient(application, base_url=BASE_URL):
            pass
        first = capsys.readouterr().err
        assert "Admin token" in first
        token = (data_dir / "token").read_text().strip()
        assert token and first.count(token) == 1  # printed once
        with TestClient(application, base_url=BASE_URL):
            pass
        # The token file is now the only place, and it is kept at 0600.
        assert "Admin token" not in capsys.readouterr().err
        assert (data_dir / "token").stat().st_mode & 0o077 == 0


class TestMcpDoesNotLeakWhatItWasTold:
    def test_an_unexpected_failure_says_the_type_and_nothing_of_the_row(self, caplog) -> None:
        caplog.set_level(logging.ERROR)

        @_answering
        def explode() -> str:
            raise ValueError("SECRET-ROW-VALUE leaked into an exception message")

        with pytest.raises(ToolError) as caught:
            explode()
        assert "SECRET-ROW-VALUE" not in str(caught.value)
        assert "ValueError" in str(caught.value)
        for record in caplog.records:
            assert "SECRET-ROW-VALUE" not in record.getMessage()


class TestValidationErrorsDoNotEcho:
    def test_a_download_token_is_not_quoted_back(self, client) -> None:
        # The models route answers a body that fails validation without the
        # values it sent: one of them may be a download token.
        planted = "hf-SECRET-download-token"
        response = client.post(
            "/api/hosts/no-such-host/models/pull",
            json={"name": 123, "token": {"secret": planted}},
        )
        assert response.status_code in (404, 422)
        assert planted not in response.text


class TestEngineLogsNameNoRows:
    async def test_a_failed_call_is_logged_by_id_and_type_only(
        self, conn: sqlite3.Connection, tmp_path, monkeypatch, caplog
    ) -> None:
        # A host that answers nonsense: the failure is stored as a failure
        # (I1) and logged without the reply's text.
        monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
        server = FakeServer(mode="ollama")
        server.invalid_nth = 1  # every completion is not JSON
        running = LoopbackServer(server)
        url = running.start()
        try:
            caplog.set_level(logging.ERROR)
            host = repo_fleet.add_host(conn, "local", "ollama", url, {"max_concurrency": 1})
            assert (await probe_host(conn, host.id)).ok
            project = repo_projects.create(conn, "synthetic")
            dataset = repo_datasets.create_dataset(
                conn, project.id, "synthetic.csv", ["note"], 1, "0" * 64
            )
            repo_datasets.insert_rows(conn, dataset.id, [{"note": "SECRET-ROW-VALUE"}])
            repo_columns.create_column(
                conn, project.id, "answer", 0, ColumnSpec(name="answer", prompt="{note}")
            )
            created = create_run(conn, project.id, models=["fake-model"])
            engine = Engine(tmp_path / "data", tick_s=0.02, probe_interval_s=0.3)
            await engine.run_until_idle(run_id=created.run_id)
            for record in caplog.records:
                assert "SECRET-ROW-VALUE" not in record.getMessage()
        finally:
            running.kill()
