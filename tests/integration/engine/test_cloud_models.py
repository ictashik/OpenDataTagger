"""Rows stay on the machines: a tag served from Ollama's cloud is refused at run
creation and at every dispatch, unless the operator allows it (I4, DESIGN §15)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from engine_helpers import (
    MODEL,
    Fleet,
    completions,
    counts,
    finish,
    make_project,
    running_engine,
    spec,
    until,
)

from odt.config import ALLOW_CLOUD_ENV
from odt.contracts import AnswerType
from odt.db import repo_fleet
from odt.engine import InvalidRequestError, create_run, preview_run, run_summary
from odt.engine.bench import run_bench
from odt.testing import FakeServer

CLOUD = "big:cloud"


@pytest.fixture(autouse=True)
def not_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ALLOW_CLOUD_ENV, raising=False)


def server(*tags: str) -> FakeServer:
    fake = FakeServer(mode="ollama")
    fake.model_tags = list(tags)
    return fake


@pytest.mark.parametrize(
    ("models", "quality"),
    [
        ([CLOUD], {}),
        ([MODEL, "v-cloud"], {}),
        ([MODEL], {"quality": {"verify": {"by": [CLOUD]}}}),
        ([MODEL], {"quality": {"cascade": {"to": [CLOUD]}}}),
        ([MODEL], {"quality": {"consensus": {"voters": ["same", CLOUD]}}}),
    ],
)
async def test_i4_no_run_is_made_with_a_cloud_model(
    conn: sqlite3.Connection,
    fleet: Fleet,
    monkeypatch: pytest.MonkeyPatch,
    models: list[str],
    quality: dict[str, object],
) -> None:
    await fleet.add("local", server(MODEL, CLOUD, "v-cloud"))
    column = spec("a", type=AnswerType.CATEGORY, options=("x", "y"), extra=quality)
    project = make_project(conn, [column])

    for ask in (preview_run, create_run):
        with pytest.raises(InvalidRequestError, match=f"Ollama's cloud.*{ALLOW_CLOUD_ENV}"):
            ask(conn, project, models=models)

    monkeypatch.setenv(ALLOW_CLOUD_ENV, "1")
    assert create_run(conn, project, models=models).status == "running"


@pytest.mark.parametrize("quality", [{}, {"quality": {"verify": {"by": [CLOUD]}}}])
async def test_i4_an_older_run_waits_and_sends_no_row_to_the_cloud(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    monkeypatch: pytest.MonkeyPatch,
    quality: dict[str, object],
) -> None:
    fake = await fleet.add("local", server(MODEL, CLOUD))
    project = make_project(conn, [spec("a", extra=quality)], rows=2)
    monkeypatch.setenv(ALLOW_CLOUD_ENV, "1")
    run = create_run(conn, project, models=[MODEL if quality else CLOUD]).run_id
    monkeypatch.delenv(ALLOW_CLOUD_ENV)

    async with running_engine(data_dir):
        await until(lambda: run_summary(conn, run).status == "waiting")

    assert "Ollama's cloud" in str(run_summary(conn, run).wait_reason)
    assert CLOUD not in [r.json_body()["model"] for r in completions(fake)]
    assert "failed" not in counts(conn, run)


@pytest.mark.parametrize("mode", ["ollama", "router"])
async def test_i4_of_a_runs_tags_only_the_local_one_is_offered(
    conn: sqlite3.Connection,
    data_dir: Path,
    fleet: Fleet,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    if mode == "ollama":
        fake = await fleet.add("host", server(CLOUD, MODEL))
    else:
        fake = FakeServer(mode="router")
        fake.backends[0].model, fake.backends[1].model = CLOUD, MODEL
        await fleet.add("host", fake)
        for machine in repo_fleet.list_machines(conn):
            repo_fleet.set_trusted(conn, machine.id, True)
    project = make_project(conn, [spec("a")], rows=3)
    monkeypatch.setenv(ALLOW_CLOUD_ENV, "1")
    run = create_run(conn, project, models=[CLOUD, MODEL]).run_id
    monkeypatch.delenv(ALLOW_CLOUD_ENV)

    await finish(data_dir, run)

    assert counts(conn, run) == {"done": 3}
    assert {r.json_body()["model"] for r in completions(fake)} == {MODEL}
    if mode == "router":
        assert {r.headers["x-fleet-models"] for r in completions(fake)} == {MODEL}


async def test_i4_a_cloud_model_under_another_name_is_not_listed(
    conn: sqlite3.Connection, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = server(MODEL, "copy-of-a-cloud-model", CLOUD)
    fake.remote_tags = {"copy-of-a-cloud-model", CLOUD}
    monkeypatch.setenv(ALLOW_CLOUD_ENV, "1")

    await fleet.add("local", fake)

    assert fleet.machine("local").models == (MODEL, CLOUD)  # its name says what it is


async def test_i4_bench_sends_a_cloud_model_nothing(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    fake = await fleet.add("local", server(CLOUD))

    report = await run_bench(conn, CLOUD, 2)

    assert report.machines == () and "Ollama's cloud" in report.skipped[0].reason
    assert completions(fake) == []
