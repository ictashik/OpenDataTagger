"""The MCP tools through the SDK's in-memory client, over stdio, and ``odt plan``."""

from __future__ import annotations

import asyncio
import csv
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp_helpers import Agent, plan, wait_until

from odt.cli import main
from odt.db import repo_fleet
from odt.engine import engine_is_running, probe_host, review_cell
from odt.mcp_server.server import build_server
from odt.testing import FakeServer, LoopbackServer

Work = Callable[[], Awaitable[None]]

TOOLS = [
    "arena",
    "arena_report",
    "capabilities",
    "export",
    "models",
    "pause",
    "projects",
    "results",
    "resume",
    "retry_failed",
    "runs",
    "status",
    "stop",
    "submit",
    "summary",
    "validate",
]
_ODT = [sys.executable, "-m", "odt.cli"]


def _runs(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0])


def _cell_id(conn: sqlite3.Connection, row: int) -> int:
    found = conn.execute("SELECT MIN(id) FROM cells WHERE row_idx = ?", (row,)).fetchone()
    return int(found[0])


async def test_the_tools_are_exactly_these(agent: Agent) -> None:
    async with Client(agent.server) as client:
        listed = await client.list_tools()
        assert client.server_info.name == "odt"
        assert "validate" in (client.instructions or "")
    assert sorted(tool.name for tool in listed.tools) == TOOLS


async def test_capabilities_and_models(agent: Agent, host: str) -> None:
    told = await agent.call("capabilities")
    assert told["supports"]["types"] and told["plan_schema"]["properties"]["columns"]
    assert told["uses"] and told["writing_a_good_plan"]

    found = await agent.call("models")
    [only] = found["hosts"]
    [machine] = only["machines"]
    assert (only["name"], only["kind"], machine["name_in_plan"]) == (
        "local",
        "ollama",
        "local/local",
    )
    assert machine["trusted"] and machine["healthy"] and machine["models"] == ["fake-model"]
    assert host not in json.dumps(found) and "127.0.0.1" not in json.dumps(found)
    assert "Extra inputs" not in await agent.refused("results", run="x", limit=0)


async def test_validate_shows_what_would_happen_and_changes_nothing(
    agent: Agent, host: str, conn: sqlite3.Connection
) -> None:
    good = await agent.call("validate", plan=plan())
    assert good["ok"] and good["problems"] == []
    assert good["preview"]["calls"] == 6 and good["preview"]["machines"]["used"] == ["local/local"]
    first = good["preview"]["columns"][0]
    assert any("the parcel arrived early" in m["content"] for m in first["messages"])

    bad = await agent.call("validate", plan=plan(columns=[{"name": "x", "type": "nope"}]))
    assert not bad["ok"] and bad["problems"][0]["pointer"].startswith("/columns/0")
    assert "exactly one" in await agent.refused("validate")
    assert "exactly one" in await agent.refused("validate", plan=plan(), path="p.json")
    assert _runs(conn) == 0 and conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0


async def test_submit_is_safe_to_repeat_and_says_no_engine_is_running(
    agent: Agent, host: str, folder: Path
) -> None:
    first = await agent.call("submit", plan=plan())
    assert first["run"]["status"] == "running" and first["cells"] == 6
    assert not first["existing"] and first["machines"]["used"] == ["local/local"]
    assert first["engine"].startswith("not running. Start it in a terminal: odt serve")
    again = await agent.call("submit", plan=plan())
    assert again["existing"] and again["run"]["id"] == first["run"]["id"]
    forced = await agent.call("submit", plan=plan(), force_new_run=True)
    assert forced["run"]["number"] == 2

    (folder / "jobs").mkdir()
    (folder / "jobs" / "notes.csv").write_text("note\nfine\n", encoding="utf-8")
    (folder / "jobs" / "plan.json").write_text(
        json.dumps(plan(name="from-file", data={"file": "notes.csv"})), encoding="utf-8"
    )
    filed = await agent.call("submit", path="jobs/plan.json")  # data beside the plan
    assert filed["rows"] == 1 and filed["cells"] == 2

    message = await agent.refused("submit", plan=plan(data={"file": "gone.csv"}))
    assert "/data/file" in message and "fix:" in message


async def test_end_to_end_with_an_engine_in_another_process(
    agent: Agent, host: str, folder: Path, data_dir: Path
) -> None:
    (folder / "notes.csv").write_text("note\nfine\ntorn\n", encoding="utf-8")
    inline = await agent.call("submit", plan=plan())
    filed = await agent.call("submit", plan=plan(name="filed", data={"file": "notes.csv"}))
    assert inline["engine"].startswith("not running")

    engine = subprocess.Popen([*_ODT, "engine"], stderr=subprocess.DEVNULL)
    try:
        wait_until(lambda: engine_is_running(data_dir))
        for submitted in (inline, filed):
            run = submitted["run"]["id"]
            for _ in range(300):
                status = await agent.call("status", run=run)
                if status["status"] == "finished":
                    break
                await asyncio.sleep(0.05)
            assert status["status"] == "finished" and status["engine"] == "running"
    finally:
        engine.send_signal(signal.SIGTERM)
        engine.wait(timeout=20)

    run = filed["run"]["id"]
    told = await agent.call("summary", run=run)
    mood, damaged = told["columns"]
    assert mood["values"] == [{"value": "good", "count": 2}] and mood["answered"] == 2
    assert damaged["values"] == [{"value": "yes", "count": 2}]
    assert (mood["failed"], mood["pending"], mood["unsure"]) == (0, 0, 0)

    page = await agent.call("results", run=run)
    assert page["total"] == 2 and page["rows"][0]["row"] == 1
    assert page["rows"][0]["outputs"]["mood"]["value"] == "good"
    assert "inputs" not in page["rows"][0] and "torn" not in json.dumps(page)
    one = await agent.call(
        "results", run=run, offset=1, limit=1, columns=["damaged"], include_inputs=True
    )
    assert one["rows"] == [
        {
            "row": 2,
            "outputs": {
                "damaged": {"value": "yes", "explanation": "", "status": "done", "flag": None}
            },
            "inputs": {"note": "torn"},
        }
    ]

    made = await agent.call("export", run=run, path="out.csv", provenance=True)
    assert made["rows"] == 2 and made["unfinished_cells"] == 0
    rows = list(csv.DictReader((folder / "out.csv").open(encoding="utf-8")))
    assert [(row["note"], row["mood"], row["mood_model"]) for row in rows] == [
        ("fine", "good", "fake-model"),
        ("torn", "good", "fake-model"),
    ]
    assert [r["project"] for r in (await agent.call("runs", project="filed"))["runs"]] == ["filed"]
    assert len((await agent.call("runs"))["runs"]) == 2
    assert {p["name"] for p in (await agent.call("projects"))["projects"]} == {"parcels", "filed"}


async def test_summary_and_results_count_labels_numbers_unsure_and_reviews(
    agent: Agent, host: str, fake: FakeServer, conn: sqlite3.Connection, work: Work
) -> None:
    fake.honour_schema = False
    fake.reply_content = '{"answer": ["late", "torn"], "explanation": "' + "x" * 2100 + '"}'
    tags = {"name": "tags", "type": "labels", "prompt": "Which?", "options": ["late", "torn"]}
    tags["unsure"] = True
    labelled = await agent.call("submit", plan=plan(columns=[tags]))
    await work()
    run = labelled["run"]["id"]
    [column] = (await agent.call("summary", run=run))["columns"]
    assert column["type"] == "labels" and column["unsure"] == 0
    assert column["values"] == [{"value": "late", "count": 3}, {"value": "torn", "count": 3}]
    page = await agent.call("results", run=run, limit=1)
    assert page["rows"][0]["outputs"]["tags"]["explanation"].endswith("[cut: 2100 characters]")

    review_cell(conn, _cell_id(conn, 1), "edit", '["unsure"]')
    assert (await agent.call("summary", run=run))["columns"][0]["unsure"] == 1
    unsure = await agent.call("results", run=run, filter="unsure")
    assert unsure["total"] == 1 and unsure["rows"][0]["row"] == 2
    assert unsure["rows"][0]["outputs"]["tags"]["review"] == "edit"
    assert (await agent.call("results", run=run, filter="flagged"))["total"] == 0

    fake.reply_content = '{"answer": 4}'
    score = {"name": "score", "type": "number", "prompt": "Score it", "explain": False}
    numbered = await agent.call("submit", plan=plan(name="scores", columns=[score]))
    await work()
    [column] = (await agent.call("summary", run=numbered["run"]["id"]))["columns"]
    assert (column["min"], column["mean"], column["max"]) == (4, 4, 4)

    assert "there is no run" in await agent.refused("summary", run="nope")
    assert "there is no run" in await agent.refused("results", run="nope")
    assert "the columns are score" in await agent.refused(
        "results", run=numbered["run"]["id"], columns=["mood"]
    )
    assert "no one project" in await agent.refused("runs", project="nope")


async def test_run_control_and_retry(
    agent: Agent, host: str, fake: FakeServer, conn: sqlite3.Connection, work: Work
) -> None:
    fake.invalid_nth = 1
    run = (await agent.call("submit", plan=plan()))["run"]["id"]
    assert (await agent.call("pause", run=run))["status"] == "paused"
    assert (await agent.call("resume", run=run))["status"] == "running"
    await work()
    assert (await agent.call("status", run=run))["status"] == "finished_with_errors"
    failed = await agent.call("results", run=run, filter="failed")
    assert failed["total"] == 3 and failed["rows"][0]["outputs"]["mood"]["error"]
    assert "cannot be stopped" in await agent.refused("stop", run=run)
    assert "only a running or waiting run" in await agent.refused("pause", run=run)
    assert "use retry failed" in await agent.refused("resume", run=run)

    retried = await agent.call("retry_failed", run=run)
    assert retried["status"] == "running" and retried["counts"]["pending"] == 6
    stopped = await agent.call("stop", run=run)
    assert stopped["status"] == "stopped" and stopped["counts"]["cancelled"] == 6
    for name in ("status", "pause", "resume", "stop", "retry_failed"):
        assert "call `runs`" in await agent.refused(name, run="nope")

    other = (await agent.call("submit", plan=plan(name="other")))["run"]["id"]
    await work()
    cell = conn.execute(
        "SELECT MIN(id) FROM cells WHERE run_id = ? AND status = 'failed'", (other,)
    ).fetchone()[0]
    review_cell(conn, cell, "edit", "good")
    assert "person's review" in await agent.refused("retry_failed", run=other)
    assert (await agent.call("status", run=other))["counts"]["failed"] == 3  # none retried


async def test_export_refuses_what_it_must_not_write(
    agent: Agent, host: str, folder: Path, data_dir: Path, tmp_path: Path
) -> None:
    run = (await agent.call("submit", plan=plan()))["run"]["id"]
    (folder / "there.csv").write_text("keep me", encoding="utf-8")
    (folder / "away").symlink_to(tmp_path)
    (folder / "private").symlink_to(data_dir)
    (folder / "dangling.csv").symlink_to(tmp_path / "elsewhere.csv")
    for path, why in (
        ("there.csv", "already exists"),
        ("dangling.csv", "already exists"),
        (str(tmp_path / "out.csv"), "may not be written"),
        ("../out.csv", "may not be written"),
        ("away/out.csv", "may not be written"),
        ("private/out.csv", "may not be written"),
        (str(data_dir / "out.csv"), "may not be written"),
        ("nowhere/out.csv", "there is no folder"),
        ("out.txt", "must end in .csv"),
    ):
        assert why in await agent.refused("export", run=run, path=path), path
    assert "there is no run" in await agent.refused("export", run="nope", path="x.csv")
    assert (folder / "there.csv").read_text(encoding="utf-8") == "keep me"
    assert not list(tmp_path.glob("*.csv")) and not list(data_dir.glob("*.csv"))
    made = await agent.call("export", run=run, path="out.jsonl", format="jsonl")
    assert made["unfinished_cells"] == 6


async def test_plans_and_data_outside_the_roots_are_refused(
    agent: Agent, host: str, folder: Path, data_dir: Path, tmp_path: Path
) -> None:
    (tmp_path / "outside.csv").write_text("note\nsecret\n", encoding="utf-8")
    (tmp_path / "outside.json").write_text(json.dumps(plan()), encoding="utf-8")
    (folder / "link.csv").symlink_to(tmp_path / "outside.csv")
    (folder / "link.json").symlink_to(tmp_path / "outside.json")
    (data_dir / "inside.csv").write_text("note\ntoken\n", encoding="utf-8")
    for given in ("../outside.csv", "link.csv", str(data_dir / "inside.csv")):
        message = await agent.refused("submit", plan=plan(data={"file": given}))
        assert "may not be read" in message and "secret" not in message, given
    for given in ("link.json", str(tmp_path / "outside.json")):
        assert "may not be read" in await agent.refused("validate", path=given), given
    assert "ends in .json" in await agent.refused("validate", path="plan.txt")
    (folder / "broken.json").write_text("{", encoding="utf-8")
    assert "not JSON" in await agent.refused("validate", path="broken.json")


async def test_started_in_the_home_folder_only_plan_roots_count(
    data_dir: Path, folder: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = folder / "shared"
    shared.mkdir()
    (shared / "notes.csv").write_text("note\nfine\n", encoding="utf-8")
    (folder / "own.csv").write_text("note\nfine\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(folder))
    bare = Agent(build_server(folder))
    own = await bare.call("validate", plan=plan(data={"file": str(folder / "own.csv")}))
    assert not own["ok"] and "may not be read" in own["problems"][0]["message"]

    monkeypatch.setenv("ODT_PLAN_ROOTS", str(shared))
    agent = Agent(build_server(folder))
    for given in ({"file": "shared/notes.csv"}, {"folder": {"path": "shared"}}):
        assert "is relative" in await agent.refused("validate", plan=plan(data=given))
    assert "is relative" in await agent.refused("validate", path="shared/plan.json")
    run = await agent.call("submit", plan=plan(data={"file": str(shared / "notes.csv")}))
    assert "is relative" in await agent.refused("export", run=run["run"]["id"], path="o.csv")
    await agent.call("export", run=run["run"]["id"], path=str(shared / "o.csv"))


async def test_i4_a_plan_cannot_widen_where_data_goes(
    agent: Agent, host: str, conn: sqlite3.Connection
) -> None:
    with LoopbackServer(FakeServer(mode="router")) as router:
        added = repo_fleet.add_host(conn, "fleet", "router", router.base_url)
        assert (await probe_host(conn, added.id)).ok
    backends = repo_fleet.list_machines(conn, added.id)
    local = repo_fleet.list_machines(conn, repo_fleet.get_host_by_name(conn, "local").id)[0].id

    await agent.call("submit", plan=plan())
    [snapshot] = conn.execute("SELECT snapshot FROM runs").fetchone()
    assert json.loads(snapshot)["machine_ids"] == [local]  # untrusted never gets in

    narrowed = plan(run={"models": ["fake-model"], "machines": "this_computer"})
    await agent.call("submit", plan=narrowed)
    repo_fleet.set_trusted(conn, backends[0].id, True)
    wider = plan(run={"models": ["fake-model"], "machines": [f"fleet/{backends[0].name}"]})
    assert "allows none" in await agent.refused("submit", plan=wider)
    await agent.call("submit", plan=plan(), force_new_run=True)
    for [found] in conn.execute("SELECT snapshot FROM runs").fetchall():
        assert json.loads(found)["machine_ids"] == [local]


async def test_reading_changes_nothing(
    agent: Agent, host: str, conn: sqlite3.Connection, folder: Path
) -> None:
    run = (await agent.call("submit", plan=plan()))["run"]["id"]
    before = list(conn.iterdump())
    for name in ("capabilities", "models", "projects", "runs"):
        await agent.call(name)
    for name in ("status", "summary", "results"):
        await agent.call(name, run=run)
    await agent.call("validate", plan=plan(name="not made"))
    assert list(conn.iterdump()) == before

    # An arena's report reads too (I5).
    made = await agent.call(
        "arena", project="parcels", column="mood", models=["fake-model"], rows=2
    )
    before = list(conn.iterdump())
    await agent.call("arena_report", arena=made["id"])
    assert list(conn.iterdump()) == before


async def test_every_tool_works_without_a_socket(
    agent: Agent, host: str, work: Work, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = (await agent.call("submit", plan=plan()))["run"]["id"]
    await work()

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a socket was used")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket.socket, "bind", refuse)
    for name in ("capabilities", "models", "projects", "runs"):
        await agent.call(name)
    await agent.call("validate", plan=plan())
    fresh = (await agent.call("submit", plan=plan(name="offline")))["run"]["id"]
    for name in ("status", "summary", "results"):
        await agent.call(name, run=run)
    for name in ("pause", "resume", "stop"):
        await agent.call(name, run=fresh)
    made = await agent.call(
        "arena", project="parcels", column="mood", models=["fake-model"], rows=2
    )
    await agent.call("arena_report", arena=made["id"])
    await agent.call("retry_failed", run=run)
    await agent.call("export", run=run, path="offline.csv")


def test_over_stdio_every_stdout_line_is_json_rpc(data_dir: Path, folder: Path) -> None:
    server = subprocess.Popen(
        [*_ODT, "mcp"],
        cwd=folder,
        env=os.environ.copy(),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert server.stdin is not None and server.stdout is not None
    lines: list[str] = []

    def send(message: dict[str, Any], *, reply: bool = True) -> dict[str, Any]:
        assert server.stdin is not None and server.stdout is not None
        server.stdin.write(json.dumps({"jsonrpc": "2.0"} | message) + "\n")
        server.stdin.flush()
        if not reply:
            return {}
        lines.append(server.stdout.readline())
        return dict(json.loads(lines[-1]))

    try:
        hello = send(
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            }
        )
        assert hello["result"]["serverInfo"]["name"] == "odt"
        send({"method": "notifications/initialized"}, reply=False)
        listed = send({"id": 2, "method": "tools/list"})
        assert sorted(tool["name"] for tool in listed["result"]["tools"]) == TOOLS
        called = send({"id": 3, "method": "tools/call", "params": {"name": "models"}})
        assert not called["result"].get("isError")
        rest, _ = server.communicate(timeout=20)
    finally:
        server.kill()
    lines += rest.splitlines()
    assert all(json.loads(line)["jsonrpc"] == "2.0" for line in lines if line.strip())
    assert server.returncode == 0


def test_odt_plan_validates_and_submits(
    data_dir: Path, folder: Path, host: str, capsys: pytest.CaptureFixture[str]
) -> None:
    (folder / "notes.csv").write_text("note\nfine\n", encoding="utf-8")
    file = folder / "plan.json"
    file.write_text(json.dumps(plan(data={"file": "notes.csv"})), encoding="utf-8")
    os.chdir(folder.parent)  # the plan's folder is the base, not this one

    assert main(["plan", "validate", str(file)]) == 0
    shown = capsys.readouterr().out
    assert "at most 2 model calls" in shown and "local/local: will be used" in shown
    assert "--- user" in shown and "fine" in shown
    assert main(["plan", "submit", str(file)]) == 0
    assert "Run 1 (id " in capsys.readouterr().out
    assert main(["plan", "submit", str(file), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["existing"] is True

    file.write_text(json.dumps(plan(columns=[])), encoding="utf-8")
    for action in ("validate", "submit"):
        assert main(["plan", action, str(file)]) == 1
        assert "/columns" in capsys.readouterr().err
    assert main(["plan", "validate", str(folder / "gone.json")]) == 1
    assert "cannot be read" in capsys.readouterr().err
