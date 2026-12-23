"""One engine per data directory, and a restart that loses and fakes nothing."""

from __future__ import annotations

import asyncio
import contextlib
import signal
import sqlite3
import sys
from pathlib import Path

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
    running_engine,
    spec,
    until,
    user_text,
)

from odt.db import repo_cells
from odt.engine import EngineBusy, create_run, engine_is_running, run_summary


async def test_only_one_engine_works_on_a_data_directory(
    conn: sqlite3.Connection, data_dir: Path
) -> None:
    assert not engine_is_running(data_dir)
    assert not (data_dir / "engine.lock").exists()  # asking creates nothing

    async with running_engine(data_dir):
        await until(lambda: engine_is_running(data_dir))
        with pytest.raises(EngineBusy):
            await engine(data_dir).run_until_idle()
        with pytest.raises(EngineBusy):
            engine(data_dir).acquire()
    assert not engine_is_running(data_dir)

    holder = engine(data_dir)
    holder.acquire()
    await asyncio.wait_for(holder.run_until_idle(), 5)
    assert engine_is_running(data_dir)  # taken by the caller, so kept
    holder.release()
    assert not engine_is_running(data_dir)


async def test_asking_whether_an_engine_runs_does_not_stop_one_starting(
    data_dir: Path,
) -> None:
    data_dir.mkdir()

    async def ask_forever() -> None:
        while True:
            engine_is_running(data_dir)
            await asyncio.sleep(0)

    asking = asyncio.create_task(ask_forever())
    try:
        for _ in range(20):
            await asyncio.wait_for(engine(data_dir).run_until_idle(), 5)
    finally:
        asking.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asking


async def test_i6_a_stopped_engine_gives_its_work_back_and_the_next_one_finishes(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.completion_delay_s = 0.1
    project = make_project(conn, [spec("a")], rows=10)
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: counts(conn, created.run_id).get("done", 0) >= 3)
        await until(lambda: counts(conn, created.run_id).get("leased", 0) == 1)
    assert "leased" not in counts(conn, created.run_id)
    finished = {v.row_idx: v.seq for v in cell_views(conn, created.run_id) if v.status == "done"}
    asked_before = len(completions(server))

    await finish(data_dir, created.run_id)
    assert counts(conn, created.run_id) == {"done": 10}
    later = [user_text(r) for r in completions(server)[asked_before:]]
    assert not any(f"synthetic note {row:05d}" in text for row in finished for text in later)
    kept = {v.row_idx: v.seq for v in cell_views(conn, created.run_id) if v.row_idx in finished}
    assert kept == finished


_ENGINE_PROCESS = """
import asyncio, sys
from odt.engine import Engine

async def main():
    await Engine(sys.argv[1], tick_s=0.02).run_forever(asyncio.Event())

asyncio.run(main())
"""


async def test_i6_a_killed_engine_loses_no_finished_work_and_fakes_none(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local", slots=2)
    server.completion_delay_s = 0.15
    project = make_project(conn, [spec("a")], rows=12)
    created = create_run(conn, project, models=[MODEL])

    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _ENGINE_PROCESS, str(data_dir)
    )
    try:
        await until(lambda: counts(conn, created.run_id).get("done", 0) >= 4, timeout=20)
        assert engine_is_running(data_dir)
    finally:
        process.send_signal(signal.SIGKILL)
        await process.wait()
    assert not engine_is_running(data_dir)  # the lock dies with the process
    before = counts(conn, created.run_id)
    done = {v.id: (v.value, v.seq) for v in cell_views(conn, created.run_id) if v.status == "done"}
    asked_before = len(completions(server))

    server.completion_delay_s = 0.0
    await finish(data_dir, created.run_id)

    assert run_summary(conn, created.run_id).status == "finished"
    assert {
        v.id: (v.value, v.seq) for v in cell_views(conn, created.run_id) if v.id in done
    } == done
    # Only the cells that were not done were asked again, each once.
    assert len(completions(server)) - asked_before == 12 - before["done"]


async def test_a_lease_nobody_is_working_on_is_given_back(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.completion_delay_s = 0.2
    project = make_project(conn, [spec("a")], rows=3)
    created = create_run(conn, project, models=[MODEL])

    async with running_engine(data_dir):
        await until(lambda: counts(conn, created.run_id).get("leased") == 1)
        orphan = next(v for v in cell_views(conn, created.run_id) if v.status == "pending")
        assert repo_cells.lease(conn, created.run_id, orphan.id, lease_seconds=999) is not None
        await until(lambda: run_summary(conn, created.run_id).status == "finished")
    assert counts(conn, created.run_id) == {"done": 3}
