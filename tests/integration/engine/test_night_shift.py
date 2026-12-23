"""Night shift (DESIGN §24) as the engine keeps it: machine hours and start
times. The time of day is a clock the test holds; nothing waits for an hour.
Times are wall-clock times of the computer the test runs on, as hours are."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import (
    MODEL,
    Fleet,
    completions,
    counts,
    make_project,
    running_engine,
    spec,
    until,
)

from odt.db import repo_fleet
from odt.domain import schedule
from odt.engine import create_run, pause_run, preview_run, resume_run, run_summary, runs
from odt.testing import FakeBackend, FakeServer

NIGHT = schedule.encode_hours([schedule.parse_window("22:00-07:00")])


def at(day: int, hour: int, minute: int = 0) -> datetime:
    """A wall-clock time of January 2026 here, with its offset."""
    return datetime(2026, 1, day, hour, minute).astimezone()


def closed_until(moment: datetime) -> str:
    return f"outside its hours until {moment.isoformat(timespec='minutes')}"


class Clock:
    """The time a test says it is. ``ticks`` counts the engine's readings."""

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.ticks = 0

    def __call__(self) -> datetime:
        return self.now

    def engine(self) -> datetime:
        self.ticks += 1
        return self.now

    async def seen(self) -> None:
        """Until the engine has worked through two more ticks."""
        wanted = self.ticks + 2
        await until(lambda: self.ticks >= wanted)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    held = Clock(at(5, 12))
    monkeypatch.setattr(runs, "local_now", held)
    return held


def state(conn: sqlite3.Connection, run_id: str) -> tuple[str, str | None]:
    summary = run_summary(conn, run_id)
    return summary.status, summary.wait_reason


async def test_a_machine_works_only_inside_its_hours_across_midnight(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, clock: Clock
) -> None:
    server = await fleet.add("local")
    repo_fleet.set_hours(conn, fleet.machine("local").id, NIGHT)
    project = make_project(conn, [spec("mood")], rows=2)
    clock.now = at(5, 21, 59)
    run = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir, clock=clock.engine):
        await until(lambda: state(conn, run.run_id)[0] == "waiting")
        reason = f"no machine can take the work (local/local: {closed_until(at(5, 22))})"
        assert state(conn, run.run_id) == ("waiting", reason)
        assert not completions(server)

        clock.now = at(6, 0, 30)  # in the window that began the evening before
        await until(lambda: state(conn, run.run_id)[0] == "finished")

    assert counts(conn, run.run_id) == {"done": 2}


class Held(FakeServer):
    """Answers a completion only when told to."""

    def __init__(self) -> None:
        super().__init__(mode="ollama")
        self.answer = threading.Event()
        self.holding = 0

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["path"] == "/v1/chat/completions":
            self.holding += 1
            for _ in range(1000):  # a failing test must still end
                if self.answer.is_set():
                    break
                await asyncio.sleep(0.01)
        await super().__call__(scope, receive, send)


async def test_a_call_in_flight_finishes_when_its_window_closes(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, clock: Clock
) -> None:
    server = Held()
    await fleet.add("local", server)
    repo_fleet.set_hours(conn, fleet.machine("local").id, NIGHT)
    project = make_project(conn, [spec("mood")], rows=3)
    clock.now = at(6, 6, 59)
    run = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir, clock=clock.engine):
        await until(lambda: server.holding == 1)
        clock.now = at(6, 7)  # the window ends while the call is out
        await clock.seen()
        assert state(conn, run.run_id) == ("running", None)
        assert counts(conn, run.run_id) == {"leased": 1, "pending": 2}

        server.answer.set()
        await until(lambda: state(conn, run.run_id)[0] == "waiting")
        await clock.seen()

    assert counts(conn, run.run_id) == {"done": 1, "pending": 2}
    assert len(completions(server)) == 1
    assert closed_until(at(6, 22)) in str(state(conn, run.run_id)[1])


async def test_a_scheduled_run_waits_from_the_start_and_begins_on_time(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, clock: Clock
) -> None:
    server = await fleet.add("local")
    project = make_project(conn, [spec("mood")], rows=2)
    start = at(5, 22)
    said = ("waiting", f"scheduled to start at {start.isoformat()}")

    run = create_run(conn, project, models=[MODEL], start_after=start.isoformat())

    assert run.status == "waiting"  # before any engine has looked at it
    assert state(conn, run.run_id) == said
    async with running_engine(data_dir, clock=clock.engine):
        clock.now = at(5, 21, 59)
        await clock.seen()
        assert state(conn, run.run_id) == said
        assert not completions(server)

        clock.now = start
        await until(lambda: state(conn, run.run_id)[0] == "finished")
    assert counts(conn, run.run_id) == {"done": 2}


async def test_resuming_does_not_start_a_scheduled_run_early(
    conn: sqlite3.Connection, fleet: Fleet, clock: Clock
) -> None:
    await fleet.add("local")
    project = make_project(conn, [spec("mood")], rows=1)
    start = at(5, 22).isoformat()
    run = create_run(conn, project, models=[MODEL], start_after=start)

    assert pause_run(conn, run.run_id).status == "paused"
    resumed = resume_run(conn, run.run_id)
    assert (resumed.status, resumed.wait_reason) == ("waiting", f"scheduled to start at {start}")

    clock.now = at(5, 23)
    pause_run(conn, run.run_id)
    assert resume_run(conn, run.run_id).status == "running"


async def test_the_preview_of_a_scheduled_run_judges_the_machines_at_its_start(
    conn: sqlite3.Connection, fleet: Fleet, clock: Clock
) -> None:
    await fleet.add("local")
    repo_fleet.set_hours(conn, fleet.machine("local").id, NIGHT)
    project = make_project(conn, [spec("mood")], rows=1)

    now = preview_run(conn, project, models=[MODEL])
    night = preview_run(conn, project, models=[MODEL], start_after=at(5, 23).isoformat())
    early = preview_run(conn, project, models=[MODEL], start_after=at(5, 18).isoformat())

    assert [choice.reason for choice in now.machines] == [closed_until(at(5, 22))]
    assert [choice.reason for choice in night.machines] == [None]
    assert night.wait_reason == f"scheduled to start at {at(5, 23).isoformat()}"
    assert early.wait_reason == (
        f"scheduled to start at {at(5, 18).isoformat()}; and then no machine can take the work"
        f" (local/local: {closed_until(at(5, 22))})"
    )
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


async def test_i4_a_router_is_not_allowed_a_backend_outside_its_hours(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, clock: Clock
) -> None:
    router = FakeServer(mode="router")
    router.backends = [FakeBackend(name=name, model=MODEL) for name in ("alpha", "beta")]
    await fleet.add("door", router, trusted=True)
    repo_fleet.set_hours(conn, fleet.machine("door", "alpha").id, NIGHT)
    project = make_project(conn, [spec("mood")], rows=3)
    run = create_run(conn, project, models=[MODEL])  # at noon

    async with running_engine(data_dir, clock=clock.engine):
        await until(lambda: state(conn, run.run_id)[0] == "finished")

    assert [r.headers["x-fleet-allow"] for r in completions(router)] == ["beta"] * 3
