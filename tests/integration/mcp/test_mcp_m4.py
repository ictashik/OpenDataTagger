"""The M4 keys over MCP: every example plan of them validates, is submitted and
finishes against a fake model server and a fake image server (T49)."""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
from collections.abc import Awaitable, Callable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from mcp_helpers import Agent

from odt.cli import main
from odt.db import repo_fleet, repo_runs
from odt.engine import dispatcher, probe_host
from odt.engine import runs as engine_runs
from odt.mcp_server.server import build_server
from odt.planspec import machines as plan_machines
from odt.testing import FakeServer, LoopbackServer
from odt.testing.fake_sd import FakeSdServer

Work = Callable[[], Awaitable[None]]

REPOSITORY = Path(__file__).parents[3]
EXAMPLES = REPOSITORY / "docs" / "v2" / "planspec" / "examples"
FIXTURES = REPOSITORY / "tests" / "fixtures" / "planspec"
M4_EXAMPLES = [
    "codebook-coding",
    "code-list",
    "night-shift",
    "picture-cards",
    "photo-sorting",
    "posters",
]

CHAT = "qwen3:8b"
VISION = "qwen2.5vl:7b"
EMBED = "nomic-embed-text:latest"
PICTURES = "stabilityai/sdxl-turbo"


def says(model: str, request: dict[str, Any]) -> dict[str, Any] | None:
    """A sentence where free text is asked for; else what the schema wants."""
    properties = request["response_format"]["json_schema"]["schema"]["properties"]
    if properties.get("answer") != {"type": "string"}:
        return None
    said = {"answer": "a synthetic sentence", "explanation": "made up"}
    return {key: said[key] for key in properties}


def model_server() -> FakeServer:
    found = FakeServer(mode="ollama")
    found.model_tags = [CHAT, VISION, EMBED]
    found.honour_schema = True
    found.script = says
    return found


def image_server() -> FakeSdServer:
    found = FakeSdServer()
    found.model_ids = [PICTURES]
    return found


def add_host(conn: sqlite3.Connection, name: str, kind: str, url: str) -> None:
    added = repo_fleet.add_host(conn, name, kind, url)
    assert asyncio.run(probe_host(conn, added.id)).ok


async def also_add_host(conn: sqlite3.Connection, name: str, url: str) -> None:
    added = repo_fleet.add_host(conn, name, "ollama", url)
    assert (await probe_host(conn, added.id)).ok


@pytest.fixture
def models() -> FakeServer:
    return model_server()


@pytest.fixture
def pictures() -> FakeSdServer:
    return image_server()


@pytest.fixture
def studio(
    conn: sqlite3.Connection, models: FakeServer, pictures: FakeSdServer
) -> Iterator[None]:
    """This computer: a model server and an image server, both on loopback."""
    with LoopbackServer(models) as chat, LoopbackServer(pictures) as images:
        add_host(conn, "local", "ollama", chat.base_url)
        add_host(conn, "easel", "sd", images.base_url)
        yield


@pytest.fixture
def examples(folder: Path) -> Path:
    """The working folder, holding the example plans and their data."""
    shutil.copytree(FIXTURES, folder, dirs_exist_ok=True)
    for name in M4_EXAMPLES:
        shutil.copy(EXAMPLES / f"{name}.json", folder / f"{name}.json")
    return folder


def chats(server: FakeServer) -> list[dict[str, Any]]:
    return [r.json_body() for r in server.requests if r.path.endswith("/chat/completions")]


def embedded(server: FakeServer) -> list[str]:
    return [
        str(text)
        for r in server.requests
        if r.path == "/api/embed"
        for text in r.json_body()["input"]
    ]


def pictures_sent(body: dict[str, Any]) -> int:
    content = body["messages"][-1]["content"]
    if isinstance(content, str):
        return 0
    return sum(1 for part in content if part["type"] == "image_url")


async def finished(agent: Agent, work: Work, name: str) -> tuple[str, list[dict[str, Any]]]:
    """Validate, submit and run an example; the run's id and its rows."""
    path = f"{name}.json"
    checked = await agent.call("validate", path=path)
    assert checked["ok"], checked["problems"]
    submitted = await agent.call("submit", path=path)
    run = submitted["run"]["id"]
    await work()
    status = await agent.call("status", run=run)
    page = await agent.call("results", run=run, limit=50)
    errors = [o.get("error") for row in page["rows"] for o in row["outputs"].values()]
    assert status["status"] == "finished", (status["wait_reason"], errors)
    return run, page["rows"]


def test_there_is_a_run_for_every_example_of_an_m4_key() -> None:
    keys = ('"references"', '"retrieval"', '"image"', '"images"', '"schedule"')
    using = [
        path.stem
        for path in EXAMPLES.glob("*.json")
        if any(key in path.read_text(encoding="utf-8") for key in keys)
    ]
    assert sorted(using) == sorted(M4_EXAMPLES)


@pytest.mark.usefixtures("studio")
async def test_a_codebook_is_looked_up_before_each_answer(
    agent: Agent,
    examples: Path,
    work: Work,
    models: FakeServer,
    conn: sqlite3.Connection,
) -> None:
    _run, rows = await finished(agent, work, "codebook-coding")

    assert [row["outputs"]["theme"]["value"] for row in rows] == ["delivery"] * 3
    assert all("Reference data:" in c["messages"][-1]["content"] for c in chats(models))
    assert any(text.startswith("# Codebook") for text in embedded(models))  # the index
    [sources] = conn.execute("SELECT DISTINCT sources FROM cells").fetchall()
    assert "codebook.md" in sources[0]


@pytest.mark.usefixtures("studio")
async def test_options_come_from_the_rows_of_a_code_list(
    agent: Agent, examples: Path, work: Work, models: FakeServer
) -> None:
    _run, rows = await finished(agent, work, "code-list")

    codes = {"S52", "S82", "E11", "R50", "R05"}
    assert {row["outputs"]["code"]["value"] for row in rows} <= codes
    for body in chats(models):
        offered = body["response_format"]["json_schema"]["schema"]["properties"]["answer"]["enum"]
        assert len(offered) == 3 and set(offered) <= codes


@pytest.mark.usefixtures("studio")
async def test_pictures_are_made_checked_and_captioned(
    agent: Agent,
    examples: Path,
    data_dir: Path,
    work: Work,
    models: FakeServer,
    pictures: FakeSdServer,
) -> None:
    run, rows = await finished(agent, work, "picture-cards")

    cards = [row["outputs"]["card"]["value"] for row in rows]
    assert all((data_dir / card).is_file() for card in cards)
    assert [row["outputs"]["caption"]["value"] for row in rows] == ["a synthetic sentence"] * 2
    assert len(pictures.generations) == 2  # each passed its first check
    checks = [c for c in chats(models) if "Does the picture show a" in json.dumps(c)]
    assert len(checks) == 2 and all(pictures_sent(c) == 1 for c in chats(models))
    summary = await agent.call("summary", run=run)
    assert summary["columns"][0]["type"] == "image"
    assert summary["columns"][0]["values"] == [] and summary["columns"][0]["answered"] == 2

    out = await agent.call("export", run=run, path="cards.csv")
    assert out["rows"] == 2
    assert "images/lighthouse.png" in (examples / "cards.csv").read_text(encoding="utf-8-sig")


@pytest.mark.usefixtures("studio")
async def test_photos_of_the_data_go_with_their_rows(
    agent: Agent, examples: Path, data_dir: Path, work: Work, models: FakeServer
) -> None:
    _run, rows = await finished(agent, work, "photo-sorting")

    assert [row["outputs"]["colour"]["value"] for row in rows] == ["red", "red"]
    assert [pictures_sent(body) for body in chats(models)] == [1, 1]
    kept = sorted(p for p in (data_dir / "files").rglob("*.png"))
    assert [p.parent.name for p in kept] == ["inputs", "inputs"]
    originals = sorted((FIXTURES / "photos").glob("*.png"), key=lambda p: p.read_bytes())
    assert sorted(p.read_bytes() for p in kept) == [p.read_bytes() for p in originals]


@pytest.mark.usefixtures("studio")
async def test_a_plan_of_images_needs_no_model_and_keeps_every_candidate(
    agent: Agent, examples: Path, data_dir: Path, work: Work, models: FakeServer
) -> None:
    await finished(agent, work, "posters")

    assert chats(models) == []
    assert len(list((data_dir / "files").rglob("*.png"))) == 4


@pytest.mark.usefixtures("studio")
async def test_capabilities_and_models_say_what_a_plan_can_use(agent: Agent) -> None:
    told = await agent.call("capabilities")
    keys = told["supports"]["keys"]
    assert {"references", "columns[].image", "data.images", "run.schedule"} <= set(keys)
    assert told["supports"]["references"] and told["supports"]["images"]
    assert told["supports"]["schedule"]
    hosts = {h["name"]: h for h in (await agent.call("models"))["hosts"]}
    assert hosts["easel"]["kind"] == "sd"
    assert PICTURES in hosts["easel"]["machines"][0]["models"]


@pytest.mark.usefixtures("studio")
async def test_a_scheduled_plan_waits_until_its_time_and_then_finishes(
    agent: Agent,
    examples: Path,
    work: Work,
    models: FakeServer,
    conn: sqlite3.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The example starts at 2030-01-01T00:00:00+00:00; the test holds the
    clock, so nothing waits for real time."""
    held = [datetime(2029, 6, 1, tzinfo=timezone.utc)]

    def clock() -> datetime:
        return held[0]

    monkeypatch.setattr(engine_runs, "local_now", clock)
    monkeypatch.setattr(dispatcher, "local_now", clock)
    monkeypatch.setattr(plan_machines, "local_now", clock)

    submitted = await agent.call("submit", path="night-shift.json")
    run = submitted["run"]
    assert run is not None
    stored = repo_runs.get_run(conn, run["id"])
    assert stored is not None and stored.start_after is not None
    assert datetime.fromisoformat(stored.start_after) == datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert run["status"] == "waiting"
    assert run["wait_reason"] == f"scheduled to start at {stored.start_after}"

    await work()
    assert chats(models) == []  # nothing is leased before the start

    held[0] = datetime(2030, 6, 1, tzinfo=timezone.utc)
    await work()
    status = await agent.call("status", run=run["id"])
    assert status["status"] == "finished"
    page = await agent.call("results", run=run["id"], limit=10)
    assert len(page["rows"]) == 2

    again = await agent.call("submit", path="night-shift.json")
    assert again["run"]["id"] == run["id"] and again["existing"]


@pytest.mark.usefixtures("studio")
async def test_a_submit_says_what_it_attached_and_copied(agent: Agent, examples: Path) -> None:
    coded = await agent.call("submit", path="codebook-coding.json")
    assert coded["references"] == [
        {"filename": "codebook.md", "passages": 1, "status": "pending", "added": True}
    ]
    sorted_ = await agent.call("submit", path="photo-sorting.json")
    assert sorted_["image_files"] == 2 and sorted_["references"] == []


@pytest.mark.usefixtures("studio")
async def test_a_path_outside_the_roots_is_refused(
    agent: Agent, examples: Path, tmp_path: Path, data_dir: Path, conn: sqlite3.Connection
) -> None:
    (tmp_path / "elsewhere.md").write_text("Words.\n", encoding="utf-8")
    shutil.copy(FIXTURES / "photos" / "red.png", tmp_path / "elsewhere.png")
    coded = json.loads((examples / "codebook-coding.json").read_text(encoding="utf-8"))
    coded["references"]["files"] = [str(tmp_path / "elsewhere.md")]
    sorting = json.loads((examples / "photo-sorting.json").read_text(encoding="utf-8"))
    (examples / "photos.csv").write_text("note,photo\nfirst,../elsewhere.png\n", encoding="utf-8")

    for tool in ("validate", "submit"):
        if tool == "validate":
            refused = json.dumps(await agent.call(tool, plan=coded))
            photos = json.dumps(await agent.call(tool, plan=sorting))
        else:
            refused = await agent.refused(tool, plan=coded)
            photos = await agent.refused(tool, plan=sorting)
        assert "outside the folders" in refused and "outside the folders" in photos
        assert "elsewhere" not in photos  # a value of the data is not repeated

    assert conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0
    assert not (data_dir / "files").exists()


async def test_in_the_home_folder_references_and_images_need_absolute_paths(
    data_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    shutil.copytree(FIXTURES, home / "data", dirs_exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("ODT_PLAN_ROOTS", str(home / "data"))
    agent = Agent(build_server(home))
    records = [{"photo": "data/photos/red.png"}]
    sorting = json.loads((EXAMPLES / "photo-sorting.json").read_text(encoding="utf-8"))
    sorting |= {"data": {"records": records, "images": ["photo"]}, "context": []}

    found = await agent.call("validate", plan=sorting)
    assert "relative" in found["problems"][0]["message"]
    records[0]["photo"] = str(home / "data" / "photos" / "red.png")
    found = await agent.call("validate", plan=sorting)
    assert [p["pointer"] for p in found["problems"]] == ["/run/machines"]  # no hosts here

    coded = json.loads((EXAMPLES / "codebook-coding.json").read_text(encoding="utf-8"))
    coded["data"] = {"count": 1}
    assert "relative" in await agent.refused("validate", plan=coded)


async def test_i4_a_plans_files_stay_on_the_machines_it_names(
    agent: Agent, examples: Path, work: Work, conn: sqlite3.Connection
) -> None:
    here, elsewhere = model_server(), model_server()
    with LoopbackServer(here) as first, LoopbackServer(elsewhere) as second:
        await also_add_host(conn, "local", first.base_url)
        await also_add_host(conn, "other", second.base_url)
        coded = json.loads((examples / "codebook-coding.json").read_text(encoding="utf-8"))
        coded["run"]["machines"] = ["local/local"]
        (examples / "named.json").write_text(json.dumps(coded), encoding="utf-8")

        await finished(agent, work, "named")

        assert embedded(here) and chats(here)
        assert embedded(elsewhere) == [] and chats(elsewhere) == []


@pytest.mark.usefixtures("studio")
def test_odt_plan_prints_images_and_references(
    examples: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["plan", "validate", str(examples / "picture-cards.json")]) == 0
    shown = capsys.readouterr().out
    assert "== card (image)" in shown and "at most 3 generations" in shown
    assert main(["plan", "submit", str(examples / "codebook-coding.json")]) == 0
    assert "Reference file 'codebook.md': added, 1 passages, pending." in capsys.readouterr().out
    assert main(["plan", "submit", str(examples / "photo-sorting.json")]) == 0
    assert "2 image files of the data are kept in the project." in capsys.readouterr().out
