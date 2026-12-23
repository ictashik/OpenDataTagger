"""The webhook: told when a run finishes, fails or waits (T27). Loopback only."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import MODEL, Fleet, engine, make_project, running_engine, spec, until

from odt.db import repo_arenas, repo_columns, repo_datasets
from odt.engine import InvalidRequestError, create_run, notify, pause_run, run_summary
from odt.testing import FakeServer


class Receiver:
    def __init__(self, status: int = 200) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.status = status
        self.url = ""

    def events(self) -> list[str]:
        return [body["event"] for body in self.bodies]


@contextmanager
def receiving(status: int = 200) -> Iterator[Receiver]:
    received = Receiver(status)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers["Content-Length"])
            received.bodies.append(json.loads(self.rfile.read(length)))
            self.send_response(received.status)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    received.url = f"http://127.0.0.1:{server.server_address[1]}/hook/private-part"
    try:
        yield received
    finally:
        server.shutdown()
        server.server_close()


async def finish(data_dir: Path, url: str) -> None:
    await asyncio.wait_for(engine(data_dir, webhook_url=url).run_until_idle(), 20)


async def test_i4_a_finished_run_is_told_once_with_no_row_data(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local", slots=2)
    project = make_project(conn, [spec("a")], rows=4)
    run_id = create_run(conn, project, models=[MODEL]).run_id

    with receiving() as hook:
        # Sent before the engine returns: it is the last thing `run --wait` does.
        await finish(data_dir, hook.url)
        assert hook.events() == ["finished"]

    (body,) = hook.bodies
    assert body["run"] == {"id": run_id, "number": 1, "status": "finished", "wait_reason": None}
    assert body["project"] == {"id": project, "name": "synthetic"}
    assert body["counts"] == {"total": 4, "done": 4, "skipped": 0, "failed": 0, "pending": 0}
    assert body["text"] == (
        "OpenDataTagger: run 1 of synthetic finished: 4 of 4 cells answered, 0 failed."
    )
    assert "synthetic note" not in json.dumps(body)


async def test_an_arenas_contenders_are_not_told_one_by_one(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local")
    project = make_project(conn, [spec("a")], rows=4)
    [column] = repo_columns.list_columns(conn, project)
    dataset = repo_datasets.current_dataset(conn, project)
    assert dataset is not None
    arena = repo_arenas.create(conn, project, column.id, dataset.id, [0, 1], {})
    create_run(
        conn, project, models=[MODEL], rows=arena.rows, arena_id=arena.id, arena_label="one"
    )

    with receiving() as hook:
        await finish(data_dir, hook.url)

    assert hook.events() == []


async def test_a_run_with_failed_cells_is_told_as_failed(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.invalid_nth = 1  # no reply ever fits
    create_run(conn, make_project(conn, [spec("a")], rows=2), models=[MODEL])

    with receiving() as hook:
        await finish(data_dir, hook.url)

    assert hook.events() == ["failed"]
    assert hook.bodies[0]["counts"]["failed"] == 2


async def test_a_waiting_run_is_told_once_and_not_again_after_a_restart(
    conn: sqlite3.Connection, data_dir: Path
) -> None:
    project = make_project(conn, [spec("a")])

    with receiving() as hook:
        async with running_engine(data_dir, webhook_url=hook.url):
            await asyncio.sleep(0.1)  # started, and knows of no run yet
            run_id = create_run(conn, project, models=[MODEL]).run_id
            await until(lambda: hook.bodies)
            await asyncio.sleep(0.2)  # several ticks, still waiting
        async with running_engine(data_dir, webhook_url=hook.url):
            await asyncio.sleep(0.2)

    assert hook.events() == ["waiting"]
    assert hook.bodies[0]["run"]["wait_reason"] == run_summary(conn, run_id).wait_reason
    assert "add a host" in hook.bodies[0]["run"]["wait_reason"]


async def test_a_run_the_engine_pauses_is_told_without_the_machines_words(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = FakeServer(mode="ollama")
    server.fail_nth, server.fail_status, server.fail_completions_only = 1, 400, True
    server.failure_message = "cannot read synthetic note 00000"
    await fleet.add("local", server)
    run_id = create_run(conn, make_project(conn, [spec("a")], rows=20), models=[MODEL]).run_id

    with receiving() as hook:
        await finish(data_dir, hook.url)

    assert run_summary(conn, run_id).status == "paused"
    assert hook.events() == ["paused"]
    assert "synthetic note" not in json.dumps(hook.bodies)


async def test_what_a_person_does_is_not_news(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.completion_delay_s = 0.2
    run_id = create_run(conn, make_project(conn, [spec("a")], rows=20), models=[MODEL]).run_id

    with receiving() as hook:
        async with running_engine(data_dir, webhook_url=hook.url):
            await asyncio.sleep(0.1)
            pause_run(conn, run_id)
            await asyncio.sleep(0.4)

    assert hook.bodies == []


async def test_a_webhook_that_refuses_holds_nothing_up_and_is_not_named(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(notify, "RETRY_S", 0.01)
    await fleet.add("local")
    run_id = create_run(conn, make_project(conn, [spec("a")], rows=1), models=[MODEL]).run_id

    with receiving(status=500) as hook, caplog.at_level(logging.INFO, logger="odt"):
        await finish(data_dir, hook.url)

    assert run_summary(conn, run_id).status == "finished"
    assert hook.events() == ["finished"] * notify.TRIES
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("odt"))
    assert "HTTP 500" in ours and "private-part" not in ours


async def test_the_address_comes_from_the_environment(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fleet.add("local")
    create_run(conn, make_project(conn, [spec("a")], rows=1), models=[MODEL])

    with receiving() as hook:
        monkeypatch.setenv("ODT_WEBHOOK_URL", hook.url)
        await asyncio.wait_for(engine(data_dir).run_until_idle(), 20)

    assert hook.events() == ["finished"]


@pytest.mark.parametrize("url", ["ftp://127.0.0.1/x", "127.0.0.1:9", "http://", "http://h:x/"])
def test_an_address_that_is_not_http_is_refused_without_repeating_it(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("ODT_WEBHOOK_URL", url)
    with pytest.raises(InvalidRequestError) as refused:
        engine(data_dir)
    assert str(refused.value) == "ODT_WEBHOOK_URL must be an http or https address"
