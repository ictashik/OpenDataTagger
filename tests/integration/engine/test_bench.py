"""``odt bench``: synthetic cells, one machine at a time, no machine that may
not have them."""

from __future__ import annotations

import sqlite3

from engine_helpers import MODEL, Fleet, completions, user_text

from odt.db import repo_fleet, repo_projects
from odt.engine.bench import (
    BUSY_LIMIT,
    GIVE_UP_AFTER,
    BenchReport,
    MachineBench,
    as_json,
    run_bench,
)
from odt.testing import FakeServer


def router() -> FakeServer:
    """Two backends serving the same tag."""
    server = FakeServer(mode="router")
    for backend in server.backends:
        backend.model = MODEL
    return server


def only(report: BenchReport) -> MachineBench:
    assert len(report.machines) == 1
    return report.machines[0]


async def test_i4_each_machine_is_measured_alone_and_only_a_trusted_one(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    one = await fleet.add("one", slots=2)
    two = await fleet.add("two")
    door = await fleet.add("router", router())
    repo_fleet.set_trusted(conn, fleet.machine("router", "alpha").id, True)
    stranger = await fleet.add("stranger", trusted=False)

    report = await run_bench(conn, MODEL, 8)

    assert [m.machine for m in report.machines] == ["one/one", "router/alpha", "two/two"]
    for found in report.machines:
        assert (found.cells, found.ok, found.invalid, found.failed) == (8, 8, 0, 0)
        assert found.cells_per_min > 0 and found.median_ms is not None
        assert (found.prompt_tokens, found.completion_tokens) == (8 * 11, 8 * 7)
        assert found.warmup_ms is not None and found.stopped is None
    assert [(s.machine, s.reason) for s in report.skipped] == [
        ("router/beta", "not trusted"),
        ("stranger/stranger", "not trusted"),
    ]
    assert completions(stranger) == []
    # Eight cells and the warm-up, the router on the batch path and held to one machine.
    assert [len(completions(s)) for s in (one, door, two)] == [9, 9, 9]
    assert {r.path for r in completions(door)} == {"/batch/v1/chat/completions"}
    assert {r.headers["x-fleet-allow"] for r in completions(door)} == {"alpha"}
    # One machine after another, and each was asked the same synthetic cells.
    spans = [[r.received_at for r in completions(s)] for s in (one, door, two)]
    assert max(spans[0]) <= min(spans[1]) and max(spans[1]) <= min(spans[2])
    assert sorted(map(user_text, completions(one))) == sorted(map(user_text, completions(two)))
    assert len(set(map(user_text, completions(one)))) == 9
    assert repo_projects.list_projects(conn) == []


async def test_invalid_replies_are_counted_as_a_rate(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.invalid_nth = 4

    found = only(await run_bench(conn, MODEL, 11))  # twelve replies, every fourth bad

    assert (found.cells, found.ok, found.invalid, found.failed) == (11, 8, 3, 0)
    assert found.invalid_rate == 3 / 11
    assert found.outcomes == {"ok": 8, "invalid": 3}


async def test_a_machine_that_only_fails_is_given_up_on(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    server.fail_nth, server.fail_completions_only = 1, True

    report = await run_bench(conn, MODEL, 40)
    found = only(report)

    assert (found.cells, found.ok, found.failed) == (GIVE_UP_AFTER, 0, GIVE_UP_AFTER)
    assert found.stopped == f"{GIVE_UP_AFTER} failed calls in a row"
    assert (found.cells_per_min, found.median_ms, found.warmup_ms) == (0.0, None, None)
    assert found.error is not None and "500" in found.error
    assert "error" not in as_json(report)["machines"][0]  # type: ignore[index]


async def test_a_busy_router_is_waited_for(conn: sqlite3.Connection, fleet: Fleet) -> None:
    server = router()
    server.backends[0].batch_slots = 1  # so that the failures fall one per cell
    door = await fleet.add("router", server)
    repo_fleet.set_trusted(conn, fleet.machine("router", "alpha").id, True)
    door.fail_nth, door.fail_completions_only = 2, True
    door.fail_status, door.fail_code = 503, "no_capacity"
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    found = only(await run_bench(conn, MODEL, 4, sleep=sleep))

    assert (found.ok, found.failed, found.stopped) == (4, 0, None)
    assert found.busy == 4 and waited == [2.0] * 4


async def test_a_router_that_stays_busy_is_given_up_on(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    door = await fleet.add("router", router())
    repo_fleet.set_trusted(conn, fleet.machine("router", "alpha").id, True)
    door.fail_nth, door.fail_completions_only = 1, True
    door.fail_status, door.fail_code = 503, "no_capacity"
    waited: list[float] = []

    async def sleep(seconds: float) -> None:
        waited.append(seconds)

    found = only(await run_bench(conn, MODEL, 4, sleep=sleep))

    assert (found.cells, found.ok, found.stopped) == (0, 0, "no_capacity")
    assert len(waited) == BUSY_LIMIT and max(waited) == 30.0
    assert len(completions(door)) == BUSY_LIMIT + 1


async def test_an_answer_from_another_machine_ends_the_measurement(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    door = await fleet.add("router", router())
    repo_fleet.set_trusted(conn, fleet.machine("router", "alpha").id, True)
    door.force_backend = "beta"

    found = only(await run_bench(conn, MODEL, 20))

    assert found.ok == 0 and found.stopped is not None and "not allowed" in found.stopped
    assert len(completions(door)) == 1
