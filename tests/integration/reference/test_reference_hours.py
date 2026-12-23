"""Machine hours (DESIGN §24) and reference files (§23): making vectors is work
like any other, so a machine gets none of it outside its hours."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import pytest
from engine_helpers import MODEL, Fleet, counts, running_engine, until
from reference_helpers import EMBED, attach, embed_inputs, looking, make_rows, server

from odt.db import repo_fleet, repo_reference
from odt.domain import schedule
from odt.engine import create_run, preview_run, run_summary, runs

NIGHT = schedule.encode_hours([schedule.parse_window("22:00-07:00")])


def at(day: int, hour: int) -> datetime:
    """A wall-clock time of January 2026 here, with its offset."""
    return datetime(2026, 1, day, hour).astimezone()


def closed(until_: datetime) -> str:
    return f"outside its hours until {until_.isoformat(timespec='minutes')}"


async def test_vectors_are_made_only_inside_a_machines_hours(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [at(5, 12)]
    monkeypatch.setattr(runs, "local_now", lambda: now[0])
    await fleet.add("chat", server(MODEL), trusted=True)
    vectors = await fleet.add("vectors", server(EMBED), trusted=True)
    repo_fleet.set_hours(conn, fleet.machine("vectors").id, NIGHT)
    project = make_rows(conn, [looking()])
    reference = attach(conn, data_dir, project)
    # Said before the run is started, too: which machine, and when it opens.
    warned = preview_run(conn, project, models=[MODEL]).wait_reason or ""
    assert f"vectors/vectors: {closed(at(5, 22))}" in warned
    first = create_run(conn, project, models=[MODEL])

    def indexed() -> bool:
        found = repo_reference.get_file(conn, reference.id)
        return found is not None and found.status == "ready"

    def reason(run_id: str) -> str:
        return run_summary(conn, run_id).wait_reason or ""

    async with running_engine(data_dir, clock=lambda: now[0]):
        await until(lambda: closed(at(5, 22)) in reason(first.run_id))
        assert reason(first.run_id).startswith("waiting to index reference file")
        assert not embed_inputs(vectors)

        now[0] = at(5, 22)
        await until(lambda: run_summary(conn, first.run_id).status == "finished")
        assert indexed()
        asked = len(embed_inputs(vectors))

        # Indexed, but the lookup before each cell needs the machine too.
        now[0] = at(6, 12)
        second = create_run(conn, project, models=[MODEL])
        await until(lambda: closed(at(6, 22)) in reason(second.run_id))
        assert run_summary(conn, second.run_id).status == "waiting"
        assert len(embed_inputs(vectors)) == asked

        now[0] = at(6, 22)
        await until(lambda: run_summary(conn, second.run_id).status == "finished")

    assert counts(conn, second.run_id) == {"done": 1}
