"""No request to an address that is not a configured host (DESIGN §15): the
providers only ever contact the ``base_url`` of a host row, they ignore proxy
environment variables, and the webhook goes only where ``ODT_WEBHOOK_URL``
points — and its address is never written to a log."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3

import pytest

from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_datasets, repo_fleet, repo_projects, repo_runs
from odt.engine import Engine, InvalidRequestError, create_run, notify, probe_host
from odt.providers import OllamaProvider, make_provider
from odt.testing import FakeServer, LoopbackServer


class TestWebhookUrl:
    def test_only_an_http_address_is_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("ODT_WEBHOOK_URL", "")
        assert notify.webhook_url_from_env() is None
        monkeypatch.setenv("ODT_WEBHOOK_URL", "http://127.0.0.1:9/hook")
        assert notify.webhook_url_from_env() == "http://127.0.0.1:9/hook"
        for value in ("ftp://127.0.0.1/x", "not a url", "http://", "gopher://x/y"):
            monkeypatch.setenv("ODT_WEBHOOK_URL", value)
            with pytest.raises(InvalidRequestError) as caught:
                notify.webhook_url_from_env()
            # The message does not repeat the address: it may hold a token.
            assert value not in str(caught.value)


class TestWebhookSaysNoRowData:
    async def test_a_finished_run_is_told_without_the_rows(
        self, conn: sqlite3.Connection, tmp_path, monkeypatch
    ) -> None:
        monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
        server = FakeServer(mode="ollama")
        server.script = lambda model, body: json.dumps(
            {"answer": "MACHINE-ANSWER-xyz", "explanation": ""}
        )
        running = LoopbackServer(server)
        url = running.start()
        try:
            host = repo_fleet.add_host(conn, "local", "ollama", url, {"max_concurrency": 2})
            assert (await probe_host(conn, host.id)).ok
            project = repo_projects.create(conn, "synthetic")
            dataset = repo_datasets.create_dataset(
                conn, project.id, "synthetic.csv", ["note"], 2, "0" * 64
            )
            repo_datasets.insert_rows(
                conn, dataset.id, [{"note": "SECRET-ROW-VALUE"}, {"note": "another"}]
            )
            repo_columns.create_column(
                conn, project.id, "answer", 0, ColumnSpec(name="answer", prompt="{note}")
            )
            run_id = create_run(conn, project.id, models=["fake-model"]).run_id
            engine = Engine(tmp_path / "data", tick_s=0.02, probe_interval_s=0.3)
            await engine.run_until_idle(run_id=run_id)
            notice = notify.notice(conn, repo_runs.get_run(conn, run_id))
            assert notice is not None
            said = json.dumps(notice.body)
            assert "SECRET-ROW-VALUE" not in said
            assert "MACHINE-ANSWER-xyz" not in said
        finally:
            running.kill()


class TestProvidersIgnoreProxyEnvironment:
    def test_a_request_goes_only_to_the_configured_host(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # trust_env=False on every client: a proxy setting in the environment
        # cannot send a row's data somewhere the operator did not put.
        server = FakeServer(mode="ollama")
        running = LoopbackServer(server)
        url = running.start()
        try:
            monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
            monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
            assert len(asyncio.run(OllamaProvider(url, host_name="local").probe())) == 1
            assert make_provider("ollama", url)
        finally:
            running.kill()


class TestWebhookFailureIsLoggedWithoutTheAddress:
    async def test_the_address_is_never_logged(
        self, caplog, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        caplog.set_level(logging.WARNING)
        monkeypatch.setattr(notify, "TRIES", 1)
        # Nothing listens on this port: the notice fails and is dropped.
        await notify.post("http://127.0.0.1:1/hook", {"run": {"id": "r1"}})
        assert caplog.records, "the failure should be told about"
        for record in caplog.records:
            assert "127.0.0.1" not in record.getMessage()
            assert "http://" not in record.getMessage()
