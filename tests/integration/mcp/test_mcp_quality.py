"""Quality and gold through MCP and ``odt plan`` (PLANSPEC §3, DESIGN §25)."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from mcp_helpers import Agent, plan

from odt.cli import main
from odt.db import repo_fleet, repo_projects
from odt.engine import probe_host
from odt.testing import FakeServer

Work = Callable[[], Awaitable[None]]

SMALL, BIG = "fake-model", "big-model"
GOOD = ["good", "good", "bad"]
LABELS = [{"row": row, "value": value} for row, value in enumerate(GOOD, start=1)]


def mood(**quality: Any) -> dict[str, Any]:
    return {
        "name": "mood",
        "type": "category",
        "prompt": "What is the mood of the note?",
        "options": ["good", "bad"],
        "unsure": True,
        "quality": quality,
    }


def two_models(fake: FakeServer) -> None:
    """The big model is right; the small one is unsure of the second note and
    wrong about the third."""

    def script(model: str, request: dict[str, Any]) -> Any:
        text = request["messages"][1]["content"]
        row = next(
            i for i, note in enumerate(["arrived early", "torn", "nothing"]) if note in text
        )
        value = GOOD[row] if model == BIG else ["good", "unsure", "good"][row]
        return {"answer": value, "explanation": f"row {row}"}

    fake.model_tags = [SMALL, BIG]
    fake.script = script


async def reprobe(conn: sqlite3.Connection) -> None:
    """Probe the host again: it has more models than it had."""
    [host] = repo_fleet.list_hosts(conn)
    assert (await probe_host(conn, host.id)).ok


def sources(conn: sqlite3.Connection) -> list[tuple[int, str, str]]:
    found = conn.execute("SELECT row_idx, value, source FROM gold ORDER BY row_idx")
    return [(row[0], row[1], row[2]) for row in found]


async def test_a_plan_with_a_cascade_validates_submits_and_finishes(
    agent: Agent, host: str, conn: sqlite3.Connection, work: Work, fake: FakeServer
) -> None:
    two_models(fake)
    await reprobe(conn)
    value = plan(columns=[mood(cascade={"to": [BIG], "values": ["unsure"]})])

    told = await agent.call("capabilities")
    assert told["supports"]["quality"] is True
    checked = await agent.call("validate", plan=value)
    assert checked["ok"], checked["problems"]
    assert checked["preview"]["calls"] == 6
    assert checked["preview"]["needs"] == [
        {
            "column": "mood",
            "role": "answer",
            "models": [SMALL],
            "machines": ["local/local"],
        },
        {
            "column": "mood",
            "role": "escalation",
            "models": [BIG],
            "machines": ["local/local"],
        },
    ]

    submitted = await agent.call("submit", plan=value)
    await work()

    run = submitted["run"]["id"]
    assert (await agent.call("status", run=run))["status"] == "finished"
    page = await agent.call("results", run=run)
    assert [row["outputs"]["mood"]["value"] for row in page["rows"]] == ["good", "good", "good"]


async def test_an_arena_over_a_plans_gold_says_which_model_is_better(
    agent: Agent, host: str, conn: sqlite3.Connection, work: Work, fake: FakeServer
) -> None:
    two_models(fake)
    await reprobe(conn)
    gold = {"source": "human", "labels": LABELS}
    value = plan(columns=[mood(gold=gold)], run=None)

    submitted = await agent.call("submit", plan=value)

    # MCP cannot create a person's label, whatever the plan says (§21).
    assert sources(conn) == [(0, "good", "agent"), (1, "good", "agent"), (2, "bad", "agent")]
    assert submitted["gold"] == [
        {
            "column": "mood",
            "source": "agent",
            "stored": 3,
            "kept_human": 0,
            "skipped": 0,
            "rejected": 0,
            "rejected_rows": [],
        }
    ]

    made = await agent.call("arena", project="parcels", column="mood", models=[SMALL, BIG])
    assert (made["rows"], made["agent_gold"], made["human_gold"]) == (3, 3, 0)
    await work()

    report = await agent.call("arena_report", arena=made["id"])
    assert report["finished"] and "not accuracy" in report["note"]
    found = [(c["label"], c["agent"]["correct"], c["human"]) for c in report["contenders"]]
    assert found == [(BIG, 3, None), (SMALL, 1, None)]
    assert "127.0.0.1" not in json.dumps(report)


async def test_mcp_submit_leaves_a_persons_label_alone(
    agent: Agent, host: str, conn: sqlite3.Connection, folder: Path, capsys: Any
) -> None:
    mine = {"source": "human", "labels": [{"row": 1, "value": "good"}]}
    file = folder / "plan.json"
    file.write_text(json.dumps(plan(columns=[mood(gold=mine)], run=None)), encoding="utf-8")
    assert main(["plan", "submit", str(file)]) == 0  # a person's command keeps the source
    assert "1 labels stored as human" in capsys.readouterr().out
    assert sources(conn) == [(0, "good", "human")]

    theirs = {"source": "human", "labels": [{"row": 1, "value": "bad"}]}
    file.write_text(json.dumps(plan(columns=[mood(gold=theirs)], run=None)), encoding="utf-8")
    submitted = await agent.call("submit", path="plan.json")

    assert submitted["gold"][0]["kept_human"] == 1
    assert sources(conn) == [(0, "good", "human")]


async def test_answers_that_do_not_fit_are_counted_without_their_values(
    agent: Agent, host: str, conn: sqlite3.Connection
) -> None:
    records = [{"note": "arrived early", "key": "good"}, {"note": "torn", "key": "private text"}]
    value = plan(
        data={"records": records},
        context=["note"],
        columns=[mood(gold={"source": "agent", "column": "key"})],
        run=None,
    )

    submitted = await agent.call("submit", plan=value)

    assert submitted["gold"][0] | {"column": "mood"} == {
        "column": "mood",
        "source": "agent",
        "stored": 1,
        "kept_human": 0,
        "skipped": 0,
        "rejected": 1,
        "rejected_rows": [2],
    }
    assert "private text" not in json.dumps(submitted)


async def test_i4_an_arena_keeps_a_local_project_away_from_cloud_models(
    agent: Agent,
    host: str,
    conn: sqlite3.Connection,
    fake: FakeServer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ODT_ALLOW_CLOUD_MODELS", "1")  # even then
    fake.model_tags = [SMALL, "big:cloud"]
    await reprobe(conn)
    value = plan(run={"models": [SMALL], "machines": "this_computer"})
    await agent.call("submit", plan=value)
    [project] = repo_projects.list_projects(conn)
    before = int(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0])

    said = await agent.refused(
        "arena", project=project.id, column="mood", models=["big:cloud"], rows=2
    )

    assert "Ollama's cloud" in said
    assert int(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]) == before


async def test_an_arena_says_what_is_wrong(
    agent: Agent, host: str, conn: sqlite3.Connection
) -> None:
    await agent.call("submit", plan=plan())
    ask = {"project": "parcels", "column": "mood", "models": [SMALL]}

    assert "has no column" in await agent.refused("arena", **ask | {"column": "nope"})
    assert "no gold" in await agent.refused("arena", **ask)
    assert "at least one model" in await agent.refused("arena", **ask | {"models": [" "]})
    assert "no one project" in await agent.refused("arena", **ask | {"project": "nope"})
    assert "no arena" in await agent.refused("arena_report", arena="nope")


def test_odt_plan_validate_prints_what_quality_needs(
    data_dir: Path, folder: Path, host: str, capsys: Any
) -> None:
    file = folder / "plan.json"
    value = plan(columns=[mood(verify={"by": ["absent-model"]})])
    file.write_text(json.dumps(value), encoding="utf-8")
    os.chdir(folder.parent)

    assert main(["plan", "validate", str(file)]) == 0

    shown = capsys.readouterr().out
    assert "at most 6 model calls" in shown
    assert "mood, answer: fake-model: local/local" in shown
    assert "mood, verdict: absent-model: no machine has it; the run will wait" in shown
