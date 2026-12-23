"""DESIGN §20 end to end: each mode against scripted fake models, every give-up
path, a restart in the middle, and which machines the extra models reach."""

from __future__ import annotations

import asyncio
import signal
import sqlite3
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import (
    Fleet,
    cell_views,
    completions,
    counts,
    finish,
    make_project,
    running_engine,
    spec,
    until,
)

from odt.contracts import AnswerType, ColumnSpec, Think
from odt.db import repo_attempts, repo_cells, repo_fleet, repo_projects, repo_runs, repo_votes
from odt.engine import (
    InvalidRequestError,
    create_run,
    preview_run,
    rerun_cell,
    review_cell,
    run_summary,
)
from odt.testing import FakeServer

SMALL, BIG, THIRD = "small-model", "big-model", "third-model"
CHECK = "You check one label"

#: What a model says: an answer, a whole reply, or anything that is not JSON.
Says = str | dict[str, Any] | None


def category(name: str = "a", quality: Any = None, **fields: Any) -> ColumnSpec:
    fields.setdefault("type", AnswerType.CATEGORY)
    if fields["type"] is AnswerType.CATEGORY:
        fields.setdefault("options", ("good", "bad", "unsure"))
    return spec(name, extra={"quality": quality} if quality else {}, **fields)


def reply(value: Any, **more: Any) -> dict[str, Any]:
    return {"answer": value, "explanation": f"it reads {value}", **more}


def verdict(ok: bool, reason: str) -> dict[str, Any]:
    return {"ok": ok, "reason": reason}


def speaking(*models: str, **said: Says | Callable[[dict[str, Any]], Says]) -> FakeServer:
    """A machine with these models; ``said`` maps a model (``small``, ``big``,
    ``third``) to what it replies."""
    server = FakeServer(mode="ollama")
    server.model_tags = list(models)
    # A verdict that thinks asks for 8000 tokens on top of its prompt (§20).
    server.context_length = 32768
    by_model = {f"{name}-model": what for name, what in said.items()}

    def script(model: str, request: dict[str, Any]) -> Says:
        what = by_model[model]
        return what(request) if callable(what) else what

    server.script = script
    return server


def calls(server: FakeServer) -> list[str]:
    return [str(request.json_body()["model"]) for request in completions(server)]


async def one_cell(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    server: FakeServer,
    column: ColumnSpec,
) -> tuple[str, repo_cells.CellView, list[repo_votes.Vote]]:
    """A run of one row and one column, finished: its id, cell and votes."""
    await fleet.add("local", server)
    project = make_project(conn, [column], rows=1)
    run = create_run(conn, project, models=[SMALL])
    await finish(data_dir, run.run_id)
    [view] = cell_views(conn, run.run_id)
    return run.run_id, view, repo_votes.list_for_cell(conn, view.id)


def said(votes: list[repo_votes.Vote]) -> list[tuple[str, str, str]]:
    return [(vote.role, vote.value, vote.served_model) for vote in votes]


def escalated(conn: sqlite3.Connection, cell_id: int) -> bool:
    return repo_votes.progress(conn, [cell_id])[cell_id][1]


# --- cascade ------------------------------------------------------------------

CASCADE = {"cascade": {"to": [BIG], "values": ["unsure"], "not_sure": True}}


async def test_cascade_keeps_a_confident_first_answer(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=reply("good", sure=True))
    _, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=CASCADE))

    assert (view.status, view.value, view.model, view.flag) == ("done", "good", SMALL, None)
    assert calls(server) == [SMALL]
    assert said(votes) == [("answer", "good", SMALL)]
    assert votes[0].sure is True
    assert not escalated(conn, view.id)


@pytest.mark.parametrize(
    "first", [reply("unsure", sure=True), reply("good", sure=False)], ids=["value", "not sure"]
)
async def test_cascade_escalates_a_doubtful_first_answer(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, first: dict[str, Any]
) -> None:
    server = speaking(SMALL, BIG, small=first, big=reply("bad"))
    _, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=CASCADE))

    assert (view.status, view.value, view.model, view.flag) == ("done", "bad", BIG, None)
    assert view.explanation == "it reads bad"
    assert calls(server) == [SMALL, BIG]
    assert said(votes) == [("answer", first["answer"], SMALL), ("escalation", "bad", BIG)]
    assert escalated(conn, view.id)

    asked, again = [request.json_body() for request in completions(server)]
    wanted = asked["response_format"]["json_schema"]["schema"]
    assert wanted["required"] == ["answer", "explanation", "sure"]
    assert wanted["properties"]["sure"] == {"type": "boolean"}
    block = '\n\nIf you are not certain that your answer is right, set "sure" to false.'
    assert asked["messages"][1]["content"].endswith(block)
    # The escalation is the plain call of §7.
    assert again["response_format"]["json_schema"]["schema"]["required"] == [
        "answer",
        "explanation",
    ]
    assert again["messages"][1]["content"] == asked["messages"][1]["content"].removesuffix(block)


async def test_an_invalid_first_answer_costs_one_call_to_the_first_model(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small="not json", big=reply("bad"))
    run_id, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=CASCADE))

    assert (view.status, view.value, view.model, view.tries, view.flag) == (
        "done",
        "bad",
        BIG,
        1,
        None,
    )
    assert calls(server) == [SMALL, BIG]
    assert said(votes) == [("escalation", "bad", BIG)]
    assert [a.outcome for a in repo_attempts.list_for_cell(conn, view.id)] == ["invalid", "ok"]


async def test_i1_an_escalation_given_up_keeps_the_first_answer_and_flags_it(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=reply("unsure", sure=True), big="not json")
    run_id, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=CASCADE))

    assert (view.status, view.value, view.model) == ("done", "unsure", SMALL)
    assert view.flag is not None and view.flag.startswith("escalation failed: ")
    assert calls(server) == [SMALL, BIG, BIG, BIG]
    assert said(votes) == [("answer", "unsure", SMALL)]
    summary = run_summary(conn, run_id)
    assert (summary.status, summary.needs_review) == ("finished", 1)


@pytest.mark.parametrize("broken", [["small", "big"], ["big"]], ids=["both", "after invalid"])
async def test_i1_a_cascade_without_any_valid_answer_fails(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, broken: list[str]
) -> None:
    server = speaking(SMALL, BIG, small="not json", big="not json")
    _, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=CASCADE))

    assert (view.status, view.value, view.flag) == ("failed", None, None)
    assert votes == []
    assert calls(server) == [SMALL, BIG, BIG, BIG]


async def test_a_cascade_first_call_that_never_answers_fails_without_escalating(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG)
    server.fail_nth, server.fail_completions_only = 1, True
    _, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=CASCADE))

    assert (view.status, view.value) == ("failed", None)
    assert votes == []
    assert set(calls(server)) == {SMALL}


# --- consensus ----------------------------------------------------------------


def consensus(*voters: str, min_agree: int | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"voters": list(voters)}
    if min_agree is not None:
        body["min_agree"] = min_agree
    return {"consensus": body}


async def test_consensus_of_equal_answers_is_not_flagged(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(
        SMALL, BIG, THIRD, small=reply("good"), big=reply("good"), third=reply("good")
    )
    column = category(quality=consensus(BIG, THIRD))
    _, view, votes = await one_cell(conn, data_dir, fleet, server, column)

    assert (view.status, view.value, view.model, view.flag) == ("done", "good", SMALL, None)
    assert calls(server) == [SMALL, BIG, THIRD]
    assert said(votes) == [
        ("answer", "good", SMALL),
        ("voter", "good", BIG),
        ("voter", "good", THIRD),
    ]
    bodies = [request.json_body() for request in completions(server)]
    assert bodies[0]["messages"] == bodies[1]["messages"] == bodies[2]["messages"]


@pytest.mark.parametrize(("min_agree", "flag"), [(None, "disagreement: bad 2, good 1"), (2, None)])
async def test_consensus_takes_the_most_frequent_answer(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    min_agree: int | None,
    flag: str | None,
) -> None:
    server = speaking(SMALL, BIG, THIRD, small=reply("good"), big=reply("bad"), third=reply("bad"))
    column = category(quality=consensus(BIG, THIRD, min_agree=min_agree))
    _, view, _ = await one_cell(conn, data_dir, fleet, server, column)

    # The earliest call that gave the winner is the cell's provenance (I3).
    assert (view.value, view.model, view.explanation, view.flag) == (
        "bad",
        BIG,
        "it reads bad",
        flag,
    )


async def test_a_consensus_tie_takes_the_earliest_answer(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=reply("good"), big=reply("bad"))
    _, view, _ = await one_cell(conn, data_dir, fleet, server, category(quality=consensus(BIG)))

    assert (view.value, view.model, view.flag) == ("good", SMALL, "disagreement: good 1, bad 1")


@pytest.mark.parametrize(("temperature", "second"), [(0.0, 0.7), (0.3, 0.3)])
async def test_the_same_voter_is_the_run_model_asked_again(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet, temperature: float, second: float
) -> None:
    server = speaking(SMALL, small=reply("good"))
    column = category(quality=consensus("same"), temperature=temperature)
    _, view, votes = await one_cell(conn, data_dir, fleet, server, column)

    assert view.value == "good"
    assert said(votes) == [("answer", "good", SMALL), ("voter", "good", SMALL)]
    assert [r.json_body()["temperature"] for r in completions(server)] == [temperature, second]


async def test_consensus_compares_lists_of_strings_as_sets(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=reply(["x", "y"]), big=reply(["y", "x"]))
    column = category(
        quality=consensus(BIG),
        type=AnswerType.JSON,
        json_schema={"type": "array", "items": {"type": "string"}},
    )
    _, view, _ = await one_cell(conn, data_dir, fleet, server, column)

    assert (view.value, view.flag) == ('["x","y"]', None)


@pytest.mark.parametrize(
    ("big", "third", "flag", "asked"),
    [
        (reply("good"), "not json", "only 2 of 3 answered", [SMALL, BIG, THIRD, THIRD, THIRD]),
        # A voter given up ends the cell: the ones after it are not asked.
        ("not json", reply("good"), "only 1 of 3 answered", [SMALL, BIG, BIG, BIG]),
    ],
)
async def test_i1_a_voter_given_up_leaves_the_answers_there_are(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    big: Says,
    third: Says,
    flag: str,
    asked: list[str],
) -> None:
    server = speaking(SMALL, BIG, THIRD, small=reply("good"), big=big, third=third)
    column = category(quality=consensus(BIG, THIRD))
    _, view, _ = await one_cell(conn, data_dir, fleet, server, column)

    assert (view.status, view.value, view.model, view.flag) == ("done", "good", SMALL, flag)
    assert calls(server) == asked


async def test_i1_a_consensus_whose_first_call_is_given_up_fails(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small="not json", big=reply("good"))
    column = category(quality=consensus(BIG))
    _, view, votes = await one_cell(conn, data_dir, fleet, server, column)

    assert (view.status, view.value) == ("failed", None)
    assert votes == []
    assert calls(server) == [SMALL, SMALL, SMALL]


_ENGINE_PROCESS = """
import asyncio, sys
from odt.engine import Engine

asyncio.run(Engine(sys.argv[1], tick_s=0.02).run_forever(asyncio.Event()))
"""


async def test_i6_an_engine_killed_in_the_middle_of_a_consensus_repeats_nothing(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    first = await fleet.add("one", speaking(SMALL, BIG, small=reply("good"), big=reply("bad")))
    second = speaking(THIRD, third=reply("good"))
    second.completion_delay_s = 60.0
    await fleet.add("two", second)
    project = make_project(conn, [category(quality=consensus(BIG, THIRD))], rows=1)
    run = create_run(conn, project, models=[SMALL])

    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", _ENGINE_PROCESS, str(data_dir)
    )
    try:
        await until(lambda: len(completions(second)) == 1, timeout=20)
    finally:
        process.send_signal(signal.SIGKILL)
        await process.wait()
    [view] = cell_views(conn, run.run_id)
    assert view.value is None
    assert len(repo_votes.list_for_cell(conn, view.id)) == 2

    second.completion_delay_s = 0.0
    await finish(data_dir, run.run_id)

    [view] = cell_views(conn, run.run_id)
    assert (view.status, view.value, view.flag) == ("done", "good", "disagreement: good 2, bad 1")
    assert calls(first) == [SMALL, BIG]  # neither was asked again
    assert len(completions(second)) == 2  # the one the kill lost, and its repeat
    assert len(repo_votes.list_for_cell(conn, view.id)) == 3


# --- verify -------------------------------------------------------------------

VERIFY = {"verify": {"by": [BIG]}}


async def test_verify_that_agrees_leaves_the_cell_unflagged(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=reply("good"), big=verdict(True, "fine"))
    _, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=VERIFY))

    assert (view.status, view.value, view.model, view.flag) == ("done", "good", SMALL, None)
    assert said(votes) == [("answer", "good", SMALL), ("verdict", "yes", BIG)]
    assert votes[1].explanation == "fine"

    check = completions(server)[1].json_body()
    system, user = (message["content"] for message in check["messages"])
    assert system.startswith(CHECK)
    assert user == (
        "Record:\n  note: synthetic note 00000\n  tag: y\n\n"
        "Task: Fill in a.\n\n"
        "Proposed answer: good\n\n"
        "Is the proposed answer right for this record?"
        " Reply with ok true or false and a short reason."
    )
    assert check["response_format"]["json_schema"]["schema"]["required"] == ["ok", "reason"]


async def test_verify_that_disagrees_flags_the_cell_and_keeps_its_answer(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=reply("good"), big=verdict(False, "no " * 100))
    run_id, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=VERIFY))

    assert (view.status, view.value, view.model) == ("done", "good", SMALL)
    assert view.flag == f"verify: {'no ' * 100}"[:200]
    assert said(votes)[1] == ("verdict", "no", BIG)
    assert run_summary(conn, run_id).needs_review == 1


async def test_i1_a_verifier_given_up_flags_the_answer_as_unverified(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small=reply("good"), big={"ok": "perhaps"})
    _, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=VERIFY))

    assert (view.status, view.value, view.model) == ("done", "good", SMALL)
    assert view.flag is not None and view.flag.startswith("unverified: ")
    assert calls(server) == [SMALL, BIG, BIG, BIG]
    assert said(votes) == [("answer", "good", SMALL)]


@pytest.mark.parametrize(
    ("columns_own", "checkers_own", "answer_body", "verdict_body"),
    [
        ({}, {}, ("none", 1024), ("low", 8000)),
        ({"max_tokens": 100}, {}, ("none", 100), ("low", 8000)),
        ({"think": Think.HIGH}, {"think": "off"}, ("high", 8000), ("none", 1024)),
        ({}, {"think": "medium", "max_tokens": 2048}, ("none", 1024), ("medium", 2048)),
        ({}, {"max_tokens": 100}, ("none", 1024), ("low", 512)),
    ],
    ids=["unsaid", "column limit", "checker off", "both said", "floor"],
)
async def test_the_verdict_call_thinks_and_is_limited_as_the_check_says(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    columns_own: dict[str, Any],
    checkers_own: dict[str, Any],
    answer_body: tuple[str, int],
    verdict_body: tuple[str, int],
) -> None:
    server = speaking(SMALL, BIG, small=reply("good"), big=verdict(True, "fine"))
    column = category(quality={"verify": {"by": [BIG], **checkers_own}}, **columns_own)
    _, view, _ = await one_cell(conn, data_dir, fleet, server, column)

    assert (view.status, view.flag) == ("done", None)
    bodies = [request.json_body() for request in completions(server)]
    assert [(body["reasoning_effort"], body["max_tokens"]) for body in bodies] == [
        answer_body,
        verdict_body,
    ]


@pytest.mark.parametrize(
    ("checkers_own", "flagged"), [({}, False), ({"think": "off"}, True)], ids=["unsaid", "off"]
)
async def test_i1_a_checker_that_must_think_is_read_unless_told_not_to(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    checkers_own: dict[str, Any],
    flagged: bool,
) -> None:
    def must_think(request: dict[str, Any]) -> Says:
        return "" if request["reasoning_effort"] == "none" else verdict(True, "fine")

    server = speaking(SMALL, BIG, small=reply("good"), big=must_think)
    column = category(quality={"verify": {"by": [BIG], **checkers_own}})
    _, view, votes = await one_cell(conn, data_dir, fleet, server, column)

    assert (view.status, view.value) == ("done", "good")
    assert (view.flag or "").startswith("unverified: ") is flagged
    assert [role for role, _, _ in said(votes)] == ["answer"] + ([] if flagged else ["verdict"])


async def test_i1_a_column_with_verify_and_no_first_answer_fails(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = speaking(SMALL, BIG, small="not json")
    _, view, votes = await one_cell(conn, data_dir, fleet, server, category(quality=VERIFY))

    assert (view.status, view.value) == ("failed", None)
    assert votes == []
    assert calls(server) == [SMALL, SMALL, SMALL]


# --- runs ---------------------------------------------------------------------


async def test_a_later_column_reads_the_decided_answer_and_a_rerun_starts_over(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    def small(request: dict[str, Any]) -> Says:
        if "Fill in b." in request["messages"][1]["content"]:
            return reply("noted")
        return reply("unsure", sure=True)

    server = speaking(SMALL, BIG, small=small, big=reply("bad"))
    await fleet.add("local", server)
    columns = [category(quality=CASCADE), spec("b")]
    project = make_project(conn, columns, rows=2)
    run = create_run(conn, project, models=[SMALL])
    await finish(data_dir, run.run_id)

    assert counts(conn, run.run_id) == {"done": 4}
    views = cell_views(conn, run.run_id)
    assert [v.value for v in views] == ["bad", "noted", "bad", "noted"]
    for request in completions(server):
        text = request.json_body()["messages"][1]["content"]
        if "Fill in b." in text:
            assert "  a: bad" in text

    first = views[0]
    rerun_cell(conn, first.id)
    assert repo_votes.list_for_cell(conn, first.id) == []
    assert not escalated(conn, first.id)
    await finish(data_dir, run.run_id)
    assert [v.role for v in repo_votes.list_for_cell(conn, first.id)] == ["answer", "escalation"]


async def test_i4_the_extra_models_run_only_on_allowed_machines(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    near = await fleet.add("near", speaking(SMALL, small=reply("unsure", sure=True)))
    far = await fleet.add("far", speaking(BIG, big=reply("bad")))
    other = await fleet.add("new", speaking(BIG, big=reply("bad")), trusted=False)
    project = make_project(
        conn,
        [category(quality=CASCADE)],
        rows=1,
        allowed_machines=[fleet.machine("near").id, fleet.machine("new").id],
    )
    run = create_run(conn, project, models=[SMALL])

    async with running_engine(data_dir):
        await until(lambda: _status(conn, run.run_id) == "waiting")
        waiting = repo_runs.get_run(conn, run.run_id)
        assert waiting is not None and waiting.wait_reason is not None
        assert BIG in waiting.wait_reason  # it names the model nobody has
    assert far.requests and completions(far) == []
    assert completions(other) == []

    repo_projects.update(
        conn, project, allowed_machines=[fleet.machine(n).id for n in ("near", "far")]
    )
    # The run froze its machines when it started: a new run is needed for more.
    again = create_run(conn, project, models=[SMALL])
    repo_runs.stop_run(conn, run.run_id)
    await finish(data_dir, again.run_id)

    assert counts(conn, again.run_id) == {"done": 1}
    assert len(completions(far)) == 1
    assert completions(other) == []
    assert len(completions(near)) == 2


def _status(conn: sqlite3.Connection, run_id: str) -> str:
    found = repo_runs.get_run(conn, run_id)
    assert found is not None
    return found.status


async def test_i4_a_router_is_told_which_machines_and_models_a_vote_may_use(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    router = FakeServer(mode="router")
    router.backends[0].model, router.backends[1].model = SMALL, BIG
    router.script = lambda model, request: reply("good")
    await fleet.add("door", router, trusted=True)
    repo_fleet.set_trusted(conn, fleet.machine("door", "alpha").id, True)
    repo_fleet.set_trusted(conn, fleet.machine("door", "beta").id, True)
    project = make_project(conn, [category(quality=consensus(BIG))], rows=1)
    run = create_run(conn, project, models=[SMALL])
    await finish(data_dir, run.run_id)

    assert [
        (r.headers["x-fleet-allow"], r.headers["x-fleet-models"]) for r in completions(router)
    ] == [("alpha", SMALL), ("beta", BIG)]


async def test_the_preview_lists_every_model_each_column_needs(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    await fleet.add("local", speaking(SMALL, BIG))
    columns = [
        category("a", quality={"cascade": {"to": [THIRD]}}),
        category("b", quality=consensus(BIG, "same")),
        category("c", quality=VERIFY),
        spec("d"),
    ]
    project = make_project(conn, columns, rows=2)

    preview = preview_run(conn, project, models=[SMALL])

    [machine] = {need.machines for need in preview.needs if need.machines}
    assert [(n.column, n.role, n.models, bool(n.machines)) for n in preview.needs] == [
        ("a", "answer", (SMALL,), True),
        ("a", "escalation", (THIRD,), False),
        ("b", "answer", (SMALL,), True),
        ("b", "voter", (BIG,), True),
        ("b", "voter", (SMALL,), True),
        ("c", "answer", (SMALL,), True),
        ("c", "verdict", (BIG,), True),
        ("d", "answer", (SMALL,), True),
    ]
    assert machine[0].startswith("local/")


def test_a_run_of_a_column_with_unusable_settings_is_refused(conn: sqlite3.Connection) -> None:
    project = make_project(conn, [category(quality={"consensus": {}})], rows=1)

    with pytest.raises(InvalidRequestError, match="'a': quality.consensus.voters"):
        create_run(conn, project, models=[SMALL])


# --- replies cut off at the token limit (§7) ----------------------------------

CUT = (
    "cut off at the token limit (7 tokens, max_tokens 1024):"
    " raise max_tokens, then start a new run"
)


def cuts_off(server: FakeServer, model: str) -> FakeServer:
    """``server``, whose replies from ``model`` stop at the token limit."""
    speaks = server.script
    assert speaks is not None

    def script(asked: str, request: dict[str, Any]) -> Says:
        server.finish_reason = "length" if asked == model else "stop"
        return "" if asked == model else speaks(asked, request)

    server.script = script
    return server


@pytest.mark.parametrize(
    ("quality", "first", "flag"),
    [
        (CASCADE, reply("unsure", sure=True), f"escalation failed: {CUT}"),
        ({"verify": {"by": [BIG]}}, reply("unsure"), "unverified: cut off at the token limit"),
        ({"consensus": {"voters": [BIG]}}, reply("unsure"), f"only 1 of 2 answered: {CUT}"),
    ],
    ids=["cascade", "verify", "consensus"],
)
async def test_i1_a_cut_off_later_call_is_not_repeated_and_the_flag_says_why(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    quality: dict[str, Any],
    first: dict[str, Any],
    flag: str,
) -> None:
    server = cuts_off(speaking(SMALL, BIG, small=first, big=None), BIG)
    run_id, view, _ = await one_cell(conn, data_dir, fleet, server, category(quality=quality))

    assert (view.status, view.value, view.model) == ("done", "unsure", SMALL)
    assert view.flag is not None and view.flag.startswith(flag)
    assert "raise max_tokens" in view.flag
    assert calls(server) == [SMALL, BIG]
    [found] = run_summary(conn, run_id).cut_off
    assert (found.column, found.cells) == ("a", 1)

    review_cell(conn, view.id, "accept")  # a person has seen to it
    assert run_summary(conn, run_id).cut_off == ()


async def test_a_cut_off_first_answer_escalates_at_once_and_is_not_counted(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = cuts_off(speaking(SMALL, BIG, small=None, big=reply("bad")), SMALL)
    run_id, view, _ = await one_cell(conn, data_dir, fleet, server, category(quality=CASCADE))

    assert (view.status, view.value, view.model, view.flag) == ("done", "bad", BIG, None)
    assert calls(server) == [SMALL, BIG]
    assert run_summary(conn, run_id).cut_off == ()
