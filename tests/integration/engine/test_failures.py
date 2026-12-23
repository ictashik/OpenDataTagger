"""Failing machines (DESIGN §10): what is retried, moved, waited for or paused."""

from __future__ import annotations

import asyncio
import dataclasses
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import (
    MODEL,
    Fleet,
    cell_views,
    completions,
    counts,
    engine,
    finish,
    make_project,
    outcomes,
    running_engine,
    spec,
    until,
    user_text,
)

from odt.contracts import CompletionRequest, CompletionResult, MachineInfo, Provider
from odt.db import repo_attempts, repo_fleet
from odt.engine import create_run, dispatcher, resume_run, retry_failed, run_summary
from odt.engine.health import make_host_provider
from odt.testing import FakeServer


def status(conn: sqlite3.Connection, run_id: str) -> str:
    return run_summary(conn, run_id).status


def router(slots: int = 1) -> FakeServer:
    """A fake router whose ``alpha`` backend takes ``slots`` requests."""
    server = FakeServer(mode="router")
    server.backends[0].batch_slots = slots
    return server


async def test_a_killed_server_fails_no_cell_and_the_run_finishes_when_it_returns(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.completion_delay_s = 0.1
    project = make_project(conn, [spec("a")], rows=8)
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: counts(conn, created.run_id).get("done", 0) >= 2)
        fleet.running["local"].kill()
        await until(lambda: status(conn, created.run_id) == "waiting")
        summary = run_summary(conn, created.run_id)
        assert summary.wait_reason is not None and "local/local: down" in summary.wait_reason
        assert summary.machines[0].state == "down"
        await asyncio.sleep(0.8)  # probes keep failing
        assert "failed" not in counts(conn, created.run_id)
        assert status(conn, created.run_id) == "waiting"
        fleet.running["local"].start()
        await until(lambda: status(conn, created.run_id) == "finished", timeout=20)

    assert counts(conn, created.run_id) == {"done": 8}
    assert outcomes(conn, created.run_id)["unreachable"] >= 1
    # An unreachable machine costs a cell no try.
    assert [v.tries for v in cell_views(conn, created.run_id)] == [1] * 8


async def test_work_moves_to_the_other_server_when_one_dies(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    one = await fleet.add("one")
    two = await fleet.add("two")
    one.completion_delay_s = two.completion_delay_s = 0.1
    project = make_project(conn, [spec("a")], rows=12)
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: counts(conn, created.run_id).get("done", 0) >= 2)
        fleet.running["one"].kill()
        await until(lambda: status(conn, created.run_id) == "finished", timeout=20)

    assert counts(conn, created.run_id) == {"done": 12}
    assert {v.machine for v in cell_views(conn, created.run_id)} == {"one", "two"}


async def test_i1_invalid_replies_are_retried_then_failed_and_never_stored(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.invalid_nth = 1
    project = make_project(conn, [spec("a"), spec("b")], rows=2)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)

    summary = run_summary(conn, created.run_id)
    assert summary.status == "finished_with_errors"
    assert (summary.counts.failed, summary.counts.blocked, summary.counts.pending) == (2, 2, 0)
    for view in cell_views(conn, created.run_id):
        assert view.value is None and view.effective_value is None
        assert view.tries == (3 if view.status == "failed" else 0)
    failed = [v for v in cell_views(conn, created.run_id) if v.status == "failed"]
    assert all(v.error is not None and "invalid JSON" in v.error for v in failed)
    assert outcomes(conn, created.run_id) == {"invalid": 6}


async def test_i1_a_cut_off_reply_is_not_an_answer(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.finish_reason = "length"
    project = make_project(conn, [spec("a")], rows=1)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)
    view = cell_views(conn, created.run_id)[0]
    assert (view.status, view.value) == ("failed", None)


async def test_a_failing_machine_is_avoided(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    # Room on both, so the good machine always has a free slot: §10 rule 5 uses
    # an avoided machine again when it is the only one with a slot.
    bad = await fleet.add("aaa-bad", slots=8)
    bad.fail_nth, bad.fail_completions_only = 1, True
    await fleet.add("good", slots=8)
    project = make_project(conn, [spec("a")], rows=4)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)

    assert counts(conn, created.run_id) == {"done": 4}
    assert {v.machine for v in cell_views(conn, created.run_id)} == {"good"}
    for view in cell_views(conn, created.run_id):
        tried = [a.served_by for a in repo_attempts.list_for_cell(conn, view.id)]
        assert tried in (["good"], ["aaa-bad", "good"])
    assert completions(bad)


async def test_three_bad_requests_in_a_row_pause_the_run(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.fail_nth, server.fail_completions_only, server.fail_status = 1, True, 400
    server.failure_message = "no such option"
    project = make_project(conn, [spec("a")], rows=10)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)

    summary = run_summary(conn, created.run_id)
    assert summary.status == "paused"
    assert summary.wait_reason is not None
    assert "bad_request" in summary.wait_reason and "no such option" in summary.wait_reason
    assert counts(conn, created.run_id) == {"failed": 3, "pending": 7}
    assert len(completions(server)) == 3

    server.fail_nth = None
    assert resume_run(conn, created.run_id).wait_reason is None
    await finish(data_dir, created.run_id)
    assert status(conn, created.run_id) == "finished_with_errors"
    assert retry_failed(conn, created.run_id).status == "running"
    await finish(data_dir, created.run_id)
    assert counts(conn, created.run_id) == {"done": 10}


async def test_the_bad_request_count_starts_again_after_a_pause(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.fail_nth, server.fail_completions_only, server.fail_status = 1, True, 400
    project = make_project(conn, [spec("a")], rows=10)
    created = create_run(conn, project, models=[MODEL])
    async with running_engine(data_dir):
        await until(lambda: status(conn, created.run_id) == "paused")
        # The same engine goes on. The next request (the fourth) and the eighth
        # are rejected: single rejections, so neither may pause the run again.
        server.fail_nth = 4
        resume_run(conn, created.run_id)
        await until(lambda: status(conn, created.run_id) != "running")
    assert status(conn, created.run_id) == "finished_with_errors"
    assert counts(conn, created.run_id) == {"done": 5, "failed": 5}


async def test_bad_requests_that_are_not_in_a_row_do_not_pause(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.fail_nth, server.fail_completions_only, server.fail_status = 2, True, 400
    project = make_project(conn, [spec("a")], rows=10)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)
    assert status(conn, created.run_id) == "finished_with_errors"
    assert counts(conn, created.run_id) == {"done": 5, "failed": 5}


async def test_a_busy_router_is_backed_off_and_costs_no_try(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("router", router(), trusted=True)
    server.fail_nth, server.fail_completions_only = 1, True
    server.fail_status, server.fail_code = 503, "no_capacity"
    project = make_project(conn, [spec("a")], rows=3)
    created = create_run(conn, project, models=["fake-model-a"])

    async with running_engine(data_dir):
        await until(lambda: len(completions(server)) >= 1)
        await asyncio.sleep(1.0)
        assert len(completions(server)) == 1  # 2 s before the next one
        assert status(conn, created.run_id) == "running"
        server.fail_nth = None
        await until(lambda: status(conn, created.run_id) == "finished", timeout=20)

    assert [v.tries for v in cell_views(conn, created.run_id)] == [1] * 3
    assert outcomes(conn, created.run_id) == {"no_capacity": 1, "ok": 3}


async def test_no_eligible_backend_makes_the_run_wait(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("router", router(), trusted=True)
    server.fail_nth, server.fail_completions_only = 1, True
    server.fail_status, server.fail_code = 503, "no_eligible_backend"
    project = make_project(conn, [spec("a")], rows=3)
    created = create_run(conn, project, models=["fake-model-a"])

    async with running_engine(data_dir, probe_interval_s=1.0):
        await until(lambda: status(conn, created.run_id) == "waiting")
        reason = run_summary(conn, created.run_id).wait_reason
        assert reason is not None and "no_eligible_backend" in reason
        assert counts(conn, created.run_id) == {"pending": 3}
        server.fail_nth = None
        await until(lambda: status(conn, created.run_id) == "finished", timeout=20)

    assert [v.tries for v in cell_views(conn, created.run_id)] == [1] * 3


async def test_i4_an_answer_from_a_machine_not_allowed_is_discarded_and_pauses(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, caplog: Any
) -> None:
    server = await fleet.add("router", router())
    repo_fleet.set_trusted(conn, fleet.machine("router", "alpha").id, True)
    server.force_backend = "beta"
    project = make_project(conn, [spec("a")], rows=3)
    created = create_run(conn, project, models=["fake-model-a"])
    await finish(data_dir, created.run_id)

    summary = run_summary(conn, created.run_id)
    assert summary.status == "paused"
    assert summary.wait_reason is not None and "'beta'" in summary.wait_reason
    assert counts(conn, created.run_id) == {"pending": 3}
    assert all(v.value is None for v in cell_views(conn, created.run_id))
    assert len(completions(server)) == 1
    attempt = repo_attempts.list_for_cell(conn, cell_views(conn, created.run_id)[0].id)[0]
    assert (attempt.outcome, attempt.served_by) == ("server_error", "beta")
    assert any(r.levelname == "ERROR" and "paused" in r.getMessage() for r in caplog.records)
    assert not any("synthetic note" in r.getMessage() for r in caplog.records)


class Drip(FakeServer):
    """Answers a completion one byte at a time: no single read ever times out."""

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["path"] != "/v1/chat/completions":
            await super().__call__(scope, receive, send)
            return
        headers = [(b"content-type", b"application/json")]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        for _ in range(80):
            await send({"type": "http.response.body", "body": b" ", "more_body": True})
            await asyncio.sleep(0.1)


async def test_the_timeout_bounds_the_whole_reply(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local", Drip(mode="ollama"))
    project = make_project(conn, [spec("a")], rows=1)
    created = create_run(conn, project, models=[MODEL], timeout_s=0.5, max_tries=2)
    await asyncio.wait_for(engine(data_dir).run_until_idle(run_id=created.run_id), 5)
    fleet.running["local"].kill()

    view = cell_views(conn, created.run_id)[0]
    assert (view.status, view.tries) == ("failed", 2)
    assert view.error is not None and view.error.startswith("timeout")
    assert outcomes(conn, created.run_id) == {"timeout": 2}


async def test_every_failed_call_is_recorded_and_the_prompt_is_unchanged_on_retry(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.fail_nth, server.fail_completions_only = 2, True
    project = make_project(conn, [spec("a")], rows=3)
    created = create_run(conn, project, models=[MODEL])
    await finish(data_dir, created.run_id)

    assert counts(conn, created.run_id) == {"done": 3}
    assert outcomes(conn, created.run_id)["server_error"] >= 1
    texts = [user_text(r) for r in completions(server)]
    assert len(set(texts)) == 3 < len(texts)


class Unstorable:
    """A provider whose reply cannot be written to the database."""

    def __init__(self, inner: Provider) -> None:
        self.inner, self.calls = inner, 0

    async def probe(self) -> list[MachineInfo]:
        return await self.inner.probe()

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        self.calls += 1
        return dataclasses.replace(await self.inner.complete(request), model="\ud800")


async def test_a_reply_that_cannot_be_stored_fails_the_cell_instead_of_looping(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local")
    project = make_project(conn, [spec("a")], rows=2)
    created = create_run(conn, project, models=[MODEL])
    host = repo_fleet.get_host_by_name(conn, "local")
    assert host is not None
    provider = Unstorable(make_host_provider(host))
    worker = engine(data_dir, provider_factory=lambda host: provider)
    await asyncio.wait_for(worker.run_until_idle(run_id=created.run_id), 10)

    assert provider.calls == 2
    assert counts(conn, created.run_id) == {"failed": 2}
    assert all(v.value is None for v in cell_views(conn, created.run_id))


async def test_until_waiting_returns_as_soon_as_only_waiting_runs_are_left(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    await fleet.add("local", trusted=False)
    project = make_project(conn, [spec("a")], rows=2)
    created = create_run(conn, project, models=[MODEL])
    worker = engine(data_dir)
    await asyncio.wait_for(worker.run_until_idle(return_when_waiting=True), 5)
    assert status(conn, created.run_id) == "waiting"
    with pytest.raises(TimeoutError):  # by default a waiting run is waited for
        await asyncio.wait_for(engine(data_dir).run_until_idle(), 0.5)


async def test_prompts_too_large_for_a_big_run_are_not_all_read_every_tick(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = FakeServer(mode="ollama")
    server.context_length = 100
    await fleet.add("local", server)
    project = make_project(conn, [spec("a")], rows=5000)
    created = create_run(conn, project, models=[MODEL])
    built = 0
    real = dispatcher.build_prompt

    def counting(*args: Any) -> Any:
        nonlocal built
        built += 1
        return real(*args)

    monkeypatch.setattr(dispatcher, "build_prompt", counting)
    async with running_engine(data_dir, probe_interval_s=60):
        await until(lambda: status(conn, created.run_id) == "waiting", timeout=30)
        first = built
        await asyncio.sleep(0.5)  # about 25 ticks
    assert 0 < first < 4000 and built == first


async def test_a_machine_that_fails_at_once_does_not_use_up_the_tries_of_the_cells(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    good = await fleet.add("good")
    bad = await fleet.add("bad")
    good.completion_delay_s = 0.1
    bad.fail_nth, bad.fail_completions_only = 1, True
    project = make_project(conn, [spec("a")], rows=16)
    created = create_run(conn, project, models=[MODEL])

    await finish(data_dir, created.run_id)

    assert counts(conn, created.run_id) == {"done": 16}
    assert {v.machine for v in cell_views(conn, created.run_id)} == {"good"}
    # Two in a row and it is left alone, however many cells are waiting.
    assert len(completions(bad)) <= 3


async def test_the_only_machine_is_not_rested_when_it_fails(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    only = await fleet.add("only")
    only.fail_nth, only.fail_completions_only = 1, True
    project = make_project(conn, [spec("a")], rows=6)
    created = create_run(conn, project, models=[MODEL])

    await finish(data_dir, created.run_id, timeout=5)

    assert counts(conn, created.run_id) == {"failed": 6}
    assert status(conn, created.run_id) == "finished_with_errors"
