"""The preview of a run, the RunSummary of §11 and the health probe."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
from pathlib import Path

import pytest
from engine_helpers import (
    MODEL,
    Fleet,
    counts,
    finish,
    make_project,
    running_engine,
    spec,
    until,
)

from odt.db import repo_fleet
from odt.engine import (
    NotFoundError,
    create_run,
    preview_run,
    probe_host,
    probe_hosts,
    run_summary,
)
from odt.engine.health import is_loopback_url
from odt.testing import FakeServer

SUMMARY_KEYS = (
    "id project_id project_name number status wait_reason counts needs_review rate_per_min"
    " eta_seconds started_at finished_at machines last_seq cut_off"
).split()


async def test_the_preview_says_why_a_machine_would_take_no_work(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    await fleet.add("fine")
    await fleet.add("drained")
    other = FakeServer(mode="ollama")
    other.model_tags = ["another-model"]
    await fleet.add("other", other)
    await fleet.add("down")
    repo_fleet.set_drained(conn, fleet.machine("drained").id, True)
    fleet.running["down"].kill()
    results = await probe_hosts(conn)
    assert [r.ok for r in results] == [False, True, True, True]
    repo_fleet.add_host(conn, "never", "ollama", "http://127.0.0.1:1")
    project = make_project(conn, [spec("a"), spec("b")], rows=5)

    preview = preview_run(conn, project, models=[MODEL])
    assert (preview.rows, preview.cells, preview.columns) == (5, 10, ("a", "b"))
    assert [c.label for c in preview.used] == ["fine/fine"]
    assert {c.label: c.reason for c in preview.excluded} == {
        "drained/drained": "drained",
        "other/other": "does not have fake-model (has another-model)",
        "down/down": "down",
    }
    assert preview.unprobed_hosts == ("never",)
    assert preview.wait_reason is None
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0

    narrowed = preview_run(conn, project, models=[MODEL], machine_ids=[fleet.machine("down").id])
    assert narrowed.used == ()
    assert narrowed.wait_reason is not None and "down/down: down" in narrowed.wait_reason


async def test_a_new_machine_is_trusted_only_on_this_computer(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    await fleet.add("local")
    await fleet.add("router", FakeServer(mode="router"))
    assert fleet.machine("local").trusted
    assert not fleet.machine("router", "alpha").trusted
    assert fleet.machine("router", "beta").models == ("fake-model-b",)

    # A person's choice outlives the next probe.
    repo_fleet.set_trusted(conn, fleet.machine("local").id, False)
    host = repo_fleet.get_host_by_name(conn, "local")
    assert host is not None
    result = await probe_host(conn, host.id)
    assert result.ok and not result.machines[0].trusted

    fleet.running["local"].kill()
    result = await probe_host(conn, host.id)
    assert not result.ok and result.error is not None and "unreachable" in result.error
    assert not result.machines[0].healthy
    with pytest.raises(NotFoundError):
        await probe_host(conn, "missing")


def test_loopback_addresses() -> None:
    assert is_loopback_url("http://127.0.0.1:11434")
    assert is_loopback_url("http://localhost")
    assert is_loopback_url("http://[::1]:11434/")
    assert not is_loopback_url("http://192.0.2.7:11434")
    assert not is_loopback_url("http://example.invalid")
    assert not is_loopback_url("not a url")


async def test_the_summary_while_working_and_after(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", slots=2)
    server.completion_delay_s = 0.2
    project = make_project(conn, [spec("a")], rows=20)
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: counts(conn, created.run_id).get("done", 0) >= 4)
        await until(lambda: counts(conn, created.run_id).get("leased") == 2)
        summary = run_summary(conn, created.run_id)
        assert summary.status == "running"
        assert summary.counts.total == 20
        assert sum(dataclasses.astuple(summary.counts)[1:]) == 20
        machine = summary.machines[0]
        assert (machine.name, machine.state, machine.in_flight, machine.slots) == (
            "local",
            "working",
            2,
            2,
        )
        assert machine.rate_per_min > 0 and summary.rate_per_min == machine.rate_per_min
        assert summary.eta_seconds is not None and summary.eta_seconds > 0

    server.completion_delay_s = 0.0
    await finish(data_dir, created.run_id)
    summary = run_summary(conn, created.run_id)
    assert (summary.status, summary.rate_per_min, summary.eta_seconds) == ("finished", 0.0, None)
    assert (summary.project_name, summary.number, summary.needs_review) == ("synthetic", 1, 0)
    assert summary.machines[0].state == "idle"
    assert list(json.loads(json.dumps(dataclasses.asdict(summary)))) == SUMMARY_KEYS


async def test_a_router_backend_that_answers_shows_as_working(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = FakeServer(mode="router")
    for backend in server.backends:
        backend.model = MODEL
        backend.batch_slots = 2
    server.completion_delay_s = 0.15
    await fleet.add("router", server, trusted=True)
    project = make_project(conn, [spec("a")], rows=40)
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: counts(conn, created.run_id).get("done", 0) >= 4)
        await until(lambda: counts(conn, created.run_id).get("leased", 0) >= 2)
        states = {m.name: m.state for m in run_summary(conn, created.run_id).machines}
        assert states["alpha"] == "working"
