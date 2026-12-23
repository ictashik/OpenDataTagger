"""Two kinds of call (DESIGN §22), and the hooks of §24: chat calls and image
calls are planned apart, each with its own hosts; a closed machine and a run
that has not started get nothing. Image steps and servers are stand-ins."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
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
    make_project,
    running_engine,
    spec,
    until,
    user_text,
)
from fake_images import PICTURES, ImageServers, ImageSteps, install, picture

from odt.config import ALLOW_CLOUD_ENV
from odt.db import repo_fleet
from odt.engine import (
    InvalidRequestError,
    create_run,
    dispatcher,
    preview_run,
    run_summary,
    runs,
    steps,
    stop_run,
)


@pytest.fixture(autouse=True)
def no_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ALLOW_CLOUD_ENV, raising=False)


@pytest.fixture
def servers(conn: sqlite3.Connection) -> ImageServers:
    return ImageServers(conn)


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> ImageSteps:
    steps = ImageSteps()
    install(monkeypatch, steps)
    return steps


async def finish(data_dir: Path, servers: ImageServers, run_id: str, **options: Any) -> None:
    worker = engine(data_dir, provider_factory=servers.factory)
    await asyncio.wait_for(worker.run_until_idle(run_id=run_id, **options), 30)


async def test_chat_and_image_calls_are_planned_separately(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    servers: ImageServers,
    made: ImageSteps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = await fleet.add("local")
    chat.prompt_tokens = 17
    pictures = servers.add("pictures")
    project = make_project(conn, [spec("mood"), picture()], rows=3)
    planned: list[tuple[set[str], set[str]]] = []  # (columns of the cells, kinds of the targets)
    hosts = {h.id: h.kind for h in repo_fleet.list_hosts(conn)}
    real = dispatcher.plan

    def recorded(ready: Any, targets: Any) -> Any:
        planned.append(({str(c.position) for c in ready}, {hosts[t.host_id] for t in targets}))
        return real(ready, targets)

    monkeypatch.setattr(dispatcher, "plan", recorded)
    run = create_run(conn, project, models=[MODEL])

    await finish(data_dir, servers, run.run_id)

    assert counts(conn, run.run_id) == {"done": 6}
    # Every plan is of one column and of the hosts that take its kind of call.
    assert {(tuple(columns), tuple(kinds)) for columns, kinds in planned} == {
        (("0",), ("ollama",)),
        (("1",), ("sd",)),
    }
    assert len(completions(chat)) == 3
    assert all("A picture of" not in user_text(request) for request in completions(chat))
    assert [r.model for r in pictures.requests] == [PICTURES] * 3
    assert {r.timeout_s for r in pictures.requests} == {600.0}
    made_of = [v for v in cell_views(conn, run.run_id) if v.machine == "pictures"]
    assert len(made_of) == 3
    for view in made_of:
        assert (view.model, view.prompt_tokens, view.completion_tokens) == (PICTURES, 0, 0)
        assert view.value is not None and (data_dir / view.value).is_file()
    assert conn.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 3


@pytest.mark.parametrize("fail", ["keep", "record"])
async def test_i1_an_image_that_cannot_be_kept_is_not_a_value(
    conn: sqlite3.Connection,
    data_dir: Path,
    servers: ImageServers,
    made: ImageSteps,
    fail: str,
) -> None:
    made.fail = fail
    servers.add("pictures")
    project = make_project(conn, [picture()], rows=1)
    run = create_run(conn, project, models=[], max_tries=2)

    await finish(data_dir, servers, run.run_id)

    [view] = cell_views(conn, run.run_id)
    assert (view.status, view.value) == ("failed", None)
    assert conn.execute("SELECT COUNT(*) FROM images").fetchone()[0] == 0
    # Whatever was written for the reply that was not stored is taken away again.
    assert not list(data_dir.glob("files/*/images/*"))


async def test_stopping_cancels_only_on_the_host_that_is_generating(
    conn: sqlite3.Connection, data_dir: Path, servers: ImageServers, made: ImageSteps
) -> None:
    first, second = servers.add("one"), servers.add("two")
    first.delay_s = second.delay_s = 60.0
    project = make_project(conn, [picture()], rows=1)
    run = create_run(conn, project, models=[])

    async with running_engine(data_dir, provider_factory=servers.factory):
        await until(lambda: first.requests or second.requests)
        stop_run(conn, run.run_id)
        await until(lambda: first.cancels + second.cancels == 1)

    busy, idle = (first, second) if first.requests else (second, first)
    assert (busy.cancels, idle.cancels) == (1, 0)
    [view] = cell_views(conn, run.run_id)
    assert (view.status, view.value) == ("cancelled", None)
    assert not list(data_dir.glob("files/*/images/*"))


async def test_a_closed_machine_gets_no_lease(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = await fleet.add("local")
    monkeypatch.setattr(runs, "machine_closed", lambda hours, moment: "closed until 22:00")
    project = make_project(conn, [spec("mood")], rows=2)
    run = create_run(conn, project, models=[MODEL])

    await asyncio.wait_for(
        engine(data_dir).run_until_idle(run_id=run.run_id, return_when_waiting=True), 20
    )

    summary = run_summary(conn, run.run_id)
    assert summary.status == "waiting"
    assert summary.wait_reason is not None and "closed until 22:00" in summary.wait_reason
    assert not completions(server)

    monkeypatch.undo()
    await asyncio.wait_for(engine(data_dir).run_until_idle(run_id=run.run_id), 20)
    assert counts(conn, run.run_id) == {"done": 2}


async def test_nothing_is_leased_before_a_run_starts(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    project = make_project(conn, [spec("mood")], rows=2)
    run = create_run(conn, project, models=[MODEL])
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    conn.execute("UPDATE runs SET start_after = ? WHERE id = ?", (later, run.run_id))

    await asyncio.wait_for(
        engine(data_dir).run_until_idle(run_id=run.run_id, return_when_waiting=True), 20
    )

    summary = run_summary(conn, run.run_id)
    assert (summary.status, summary.wait_reason) == ("waiting", f"scheduled to start at {later}")
    assert not completions(server)

    conn.execute("UPDATE runs SET start_after = '2026-01-01T00:00:00+00:00'")
    await asyncio.wait_for(engine(data_dir).run_until_idle(run_id=run.run_id), 20)
    assert counts(conn, run.run_id) == {"done": 2}


async def test_an_image_column_is_not_run_until_images_can_be_made(
    conn: sqlite3.Connection,
    fleet: Fleet,
    servers: ImageServers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without steps that make images, its prompt would go to a chat model."""
    others = tuple(m for m in steps._extensions() if m.__name__ != "odt.engine.image_steps")
    monkeypatch.setattr(steps, "_extensions", lambda: others)
    server = await fleet.add("local")
    servers.add("pictures")
    project = make_project(conn, [picture()], rows=1)

    for refused in (preview_run, create_run):
        with pytest.raises(InvalidRequestError, match="cannot generate images yet"):
            refused(conn, project, models=[MODEL])
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    assert not completions(server)


async def test_a_run_of_image_columns_needs_no_chat_model(
    conn: sqlite3.Connection, fleet: Fleet, servers: ImageServers, made: ImageSteps
) -> None:
    await fleet.add("local")
    servers.add("pictures")
    images = make_project(conn, [picture()], rows=1, mode="image")
    mixed = make_project(conn, [spec("mood"), picture()], rows=1, name="mixed")

    preview = preview_run(conn, images, models=[])

    assert preview.models == () and preview.wait_reason is None
    assert [choice.label for choice in preview.machines] == ["pictures/pictures"]
    [need] = preview.needs
    assert (need.models, need.machines) == ((PICTURES,), ("pictures/pictures",))
    with pytest.raises(InvalidRequestError, match="at least one model"):
        preview_run(conn, mixed, models=[])


async def test_a_mixed_run_can_still_get_an_image_server_trusted_later(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    servers: ImageServers,
    made: ImageSteps,
) -> None:
    await fleet.add("local")
    servers.add("pictures", trusted=False)
    project = make_project(conn, [spec("mood"), picture()], rows=1)
    run = create_run(conn, project, models=[MODEL])
    assert run.preview.wait_reason is not None and "not trusted" in run.preview.wait_reason

    await finish(data_dir, servers, run.run_id, return_when_waiting=True)

    assert counts(conn, run.run_id) == {"done": 1, "pending": 1}
    reason = run_summary(conn, run.run_id).wait_reason
    assert reason is not None and "odt machine trust" in reason
    [host] = [h for h in repo_fleet.list_hosts(conn) if h.kind == "sd"]
    [machine] = repo_fleet.list_machines(conn, host.id)
    repo_fleet.set_trusted(conn, machine.id, True)
    await finish(data_dir, servers, run.run_id)
    assert counts(conn, run.run_id) == {"done": 2}


async def test_i4_narrowing_a_mixed_run_needs_a_machine_of_each_kind(
    conn: sqlite3.Connection, fleet: Fleet, servers: ImageServers, made: ImageSteps
) -> None:
    await fleet.add("local")
    servers.add("pictures")
    project = make_project(conn, [spec("mood"), picture()], rows=1)
    chat, pictures = fleet.machine("local").id, fleet.machine("pictures").id

    with pytest.raises(InvalidRequestError, match="for the image columns"):
        create_run(conn, project, models=[MODEL], machine_ids=[chat])
    run = create_run(conn, project, models=[MODEL], machine_ids=[chat, pictures])

    stored = conn.execute("SELECT snapshot FROM runs WHERE id = ?", (run.run_id,)).fetchone()[0]
    assert chat in stored and pictures in stored
