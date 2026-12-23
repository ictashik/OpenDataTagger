"""DESIGN §20, verify item by item: one verdict call for each item of a list
answer, the rejected and the unchecked items named in the flag."""

from __future__ import annotations

import asyncio
import signal
import sqlite3
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from engine_helpers import Fleet, cell_views, completions, finish, make_project, spec, until
from test_quality_runs import _ENGINE_PROCESS, BIG, SMALL, calls, one_cell, said, speaking

from odt.contracts import AnswerType, ColumnSpec, Think
from odt.db import repo_votes
from odt.engine import create_run, run_summary
from odt.testing import FakeServer

ITEMS = {"verify": {"by": [BIG], "items": True}}
THREE = ["apple", "brick", "cherry"]


def listing(**fields: Any) -> ColumnSpec:
    fields.setdefault("json_schema", {"type": "array", "items": {"type": "string"}})
    return spec("a", type=AnswerType.JSON, extra={"quality": ITEMS}, **fields)


def answer(*items: Any) -> dict[str, Any]:
    return {"answer": list(items), "explanation": "listed"}


def proposed(request: dict[str, Any]) -> str:
    """The item a verdict request asks about."""
    user = str(request["messages"][-1]["content"])
    return user.split("Proposed answer: ", 1)[1].split("\n\n", 1)[0]


def judging(**verdicts: Any) -> Any:
    """A checker that says of each item what ``verdicts`` says of it, and yes
    of any other."""

    def say(request: dict[str, Any]) -> Any:
        return verdicts.get(proposed(request).strip('"'), {"ok": True, "reason": "fine"})

    return say


def asked(server: FakeServer) -> list[str]:
    """The items the verdict requests were about, in the order sent."""
    bodies = [request.json_body() for request in completions(server)]
    return [proposed(body) for body in bodies if body["model"] == BIG]


def no(reason: str) -> dict[str, Any]:
    return {"ok": False, "reason": reason}


async def test_every_item_is_asked_about_and_the_rejected_ones_are_named(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(
        SMALL,
        BIG,
        small=answer(*THREE),
        big=judging(brick=no("not a fruit"), cherry=no("not in the note")),
    )
    run_id, view, votes = await one_cell(conn, data_dir, fleet, server, listing())

    assert calls(server) == [SMALL, BIG, BIG, BIG]
    assert asked(server) == ['"apple"', '"brick"', '"cherry"']
    assert (view.status, view.value, view.model) == ("done", '["apple","brick","cherry"]', SMALL)
    assert view.flag == "verify: item 2: not a fruit; item 3: not in the note"
    assert [(role, value) for role, value, _ in said(votes)] == [
        ("answer", view.value),
        ("verdict", "yes"),
        ("verdict", "no"),
        ("verdict", "no"),
    ]
    assert run_summary(conn, run_id).needs_review == 1


async def test_every_item_is_judged_with_the_checkers_own_thinking_and_limit(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=answer(*THREE), big=judging())
    checker = {"by": [BIG], "items": True, "think": "medium", "max_tokens": 2048}
    column = replace(
        listing(think=Think.OFF, max_tokens=600), extra={"quality": {"verify": checker}}
    )
    _, view, _ = await one_cell(conn, data_dir, fleet, server, column)

    assert (view.status, view.flag) == ("done", None)
    bodies = [request.json_body() for request in completions(server)]
    assert [(body["reasoning_effort"], body["max_tokens"]) for body in bodies] == [
        ("none", 600),
        *[("medium", 2048)] * len(THREE),
    ]


async def test_an_item_that_is_an_object_is_shown_as_compact_json(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(
        SMALL, BIG, small=answer({"name": "é", "n": 1}), big={"ok": True, "reason": "fine"}
    )
    schema = {"type": "array", "items": {"type": "object"}}
    _, view, _ = await one_cell(conn, data_dir, fleet, server, listing(json_schema=schema))

    assert asked(server) == ['{"name":"é","n":1}']
    assert (view.status, view.flag) == ("done", None)


async def test_an_empty_list_makes_no_verdict_call(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=answer(), big=no("never asked"))
    _, view, votes = await one_cell(conn, data_dir, fleet, server, listing())

    assert calls(server) == [SMALL]
    assert (view.status, view.value, view.model, view.flag) == ("done", "[]", SMALL, None)
    assert said(votes) == [("answer", "[]", SMALL)]


async def test_i1_a_verdict_given_up_leaves_its_item_and_those_after_it_unverified(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(
        SMALL,
        BIG,
        small=answer(*THREE),
        big=judging(apple=no("too green"), brick={"ok": "perhaps"}),
    )
    run_id, view, votes = await one_cell(conn, data_dir, fleet, server, listing())

    assert asked(server) == ['"apple"', '"brick"', '"brick"', '"brick"']
    assert (view.status, view.value) == ("done", '["apple","brick","cherry"]')
    assert view.flag is not None
    assert view.flag.startswith("verify: item 1: too green; unverified: items 2 to 3: ")
    assert [value for role, value, _ in said(votes) if role == "verdict"] == ["no"]
    assert run_summary(conn, run_id).needs_review == 1


async def test_i1_the_last_verdict_given_up_is_not_a_pass(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=answer(*THREE), big=judging(cherry="not json"))
    _, view, _ = await one_cell(conn, data_dir, fleet, server, listing())

    assert view.status == "done"
    assert view.flag is not None and view.flag.startswith("unverified: item 3: ")


async def test_i6_an_engine_killed_between_two_items_goes_on_with_the_next(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    first = await fleet.add("one", speaking(SMALL, small=answer(*THREE)))
    second = speaking(BIG, big=judging(brick=no("not a fruit")))
    second.completion_delay_s = 1.0
    await fleet.add("two", second)
    project = make_project(conn, [listing()], rows=1)
    run = create_run(conn, project, models=[SMALL])

    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _ENGINE_PROCESS, str(data_dir)
    )
    try:
        # The second item is asked about: the first verdict is stored.
        await until(lambda: len(completions(second)) == 2, timeout=20)
    finally:
        process.send_signal(signal.SIGKILL)
        await process.wait()
    [view] = cell_views(conn, run.run_id)
    assert view.value is None
    assert len(repo_votes.list_for_cell(conn, view.id)) == 2

    second.completion_delay_s = 0.0
    await finish(data_dir, run.run_id)

    [view] = cell_views(conn, run.run_id)
    assert (view.status, view.flag) == ("done", "verify: item 2: not a fruit")
    assert len(completions(first)) == 1
    # The one the kill lost is asked again; the first item is not.
    assert asked(second) == ['"apple"', '"brick"', '"brick"', '"cherry"']
    assert len(repo_votes.list_for_cell(conn, view.id)) == 4
