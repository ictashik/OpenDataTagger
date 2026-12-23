"""The ``odt`` commands of DESIGN §12, against a fake server."""

from __future__ import annotations

import csv
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest
from cli_helpers import Result, Run

from odt.cli import main
from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_projects
from odt.domain.extra import is_image
from odt.engine import open_database, steps
from odt.engine.steps import PlainSteps
from odt.ingest import load_dataset
from odt.testing import FakeServer

_ODT = [sys.executable, "-m", "odt.cli"]


def _ok(result: Result) -> Result:
    assert result.code == 0, result.err or result.out
    return result


def _project(odt: Run, url: str, files: tuple[Path, Path]) -> None:
    data, config = files
    _ok(odt("host", "add", "local", url, "--kind", "ollama"))
    _ok(odt("project", "create", "notes", "--data", data, "--config", config))


def test_a_session_from_host_add_to_export(
    odt: Run, url: str, fake: FakeServer, files: tuple[Path, Path], tmp_path: Path
) -> None:
    data, config = files
    fake.honour_schema = False
    fake.reply_content = '{"answer": "calm", "explanation": "nothing happened"}'
    added = _ok(odt("host", "add", "local", url, "--kind", "ollama", "--slots", 2))
    assert "local/local" in added.out and "fake-model" in added.out
    [host] = _ok(odt("host", "list", "--json")).json()
    assert host["machines"][0]["trusted"] is True  # an ollama host on this computer
    assert host["machines"][0]["slots"] == 2
    assert "local/local" in _ok(odt("host", "list")).out
    _ok(odt("host", "probe", "local"))

    created = _ok(odt("project", "create", "notes", "--data", data, "--config", config))
    assert "3 rows; output columns: mood." in created.out
    [project] = _ok(odt("project", "list", "--json")).json()
    assert (project["name"], project["rows"], project["columns"]) == ("notes", 3, ["mood"])

    ran = _ok(odt("run", "notes", "--model", "fake-model", "--sample", 2, "--wait"))
    assert "2 rows, a sample of 2 x 1 column = 2 cells" in ran.out
    assert "local/local: will be used" in ran.out
    assert ran.out.index("local/local: will be used") < ran.out.index("Created run 1")
    assert ": finished" in ran.out

    [summary] = _ok(odt("status", "--json")).json()
    assert summary["status"] == "finished" and summary["counts"]["done"] == 2
    assert "2/2" in _ok(odt("status")).out
    assert "2 done" in _ok(odt("status", summary["id"][:8])).out

    out = tmp_path / "out.csv"
    _ok(odt("export", summary["id"], "--format", "csv", "--out", out, "--provenance"))
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert [row["id"] for row in rows] == ["1", "2"]
    assert all(row["mood"] == "calm" and row["mood_model"] == "fake-model" for row in rows)
    assert all(row["mood_machine"] == "local" for row in rows)

    again = odt("export", summary["id"], "--out", out)
    assert again.code == 1 and "already exists" in again.err


def test_a_run_without_an_engine_says_so_and_can_be_controlled(
    odt: Run, url: str, files: tuple[Path, Path], tmp_path: Path
) -> None:
    _project(odt, url, files)
    made = _ok(odt("run", "notes", "--model", "fake-model", "--json"))
    assert made.json()["status"] == "running"
    assert "No engine is running" in made.err and "3 cells" in made.err
    run = made.json()["id"]

    assert _ok(odt("pause", run, "--json")).json()["status"] == "paused"
    resumed = _ok(odt("resume", run))
    assert "No engine is running" in resumed.err
    assert _ok(odt("stop", run, "--json")).json()["counts"]["cancelled"] == 3
    refused = odt("pause", run)
    assert refused.code == 1 and "only a running or waiting run" in refused.err

    out = tmp_path / "partial.csv"
    partial = _ok(odt("export", run, "--out", out))
    assert "3 cells are empty" in partial.err


def test_failed_cells_give_a_failing_exit_code_and_can_be_retried(
    odt: Run, url: str, fake: FakeServer, files: tuple[Path, Path]
) -> None:
    _project(odt, url, files)
    fake.invalid_nth = 1
    failed = odt("run", "notes", "--model", "fake-model", "--wait", "--json")
    assert failed.code == 1
    assert failed.json()["status"] == "finished_with_errors"
    assert failed.json()["counts"]["failed"] == 3

    fake.invalid_nth = None
    retried = _ok(odt("retry-failed", failed.json()["id"], "--json"))
    assert retried.json()["status"] == "running"
    assert retried.json()["counts"]["pending"] == 3


def test_a_router_is_excluded_until_a_machine_is_trusted(
    odt: Run, files: tuple[Path, Path]
) -> None:
    from odt.testing import LoopbackServer

    data, config = files
    with LoopbackServer(FakeServer(mode="router")) as running:
        added = _ok(odt("host", "add", "fleet", running.base_url, "--kind", "router", "--json"))
        machines = added.json()["machines"]
        assert machines and not any(machine["trusted"] for machine in machines)
        _ok(odt("project", "create", "notes", "--data", data, "--config", config))
        name, model = machines[0]["name"], machines[0]["models"][0]

        made = _ok(odt("run", "notes", "--model", model))
        assert f"fleet/{name}: excluded: not trusted" in made.out
        assert "The run will wait: no trusted machine" in made.out
        assert "waiting" in made.out

        label = f"fleet/{name}"
        assert _ok(odt("machine", "trust", label, "--json")).json()["trusted"] is True
        assert _ok(odt("machine", "drain", label, "--json")).json()["drained"] is True
        assert _ok(odt("machine", "resume", label, "--json")).json()["drained"] is False
        assert _ok(odt("machine", "untrust", label, "--json")).json()["trusted"] is False


def test_a_host_that_does_not_answer_is_saved_and_can_be_corrected(
    odt: Run, url: str, dead_url: str
) -> None:
    missed = odt("host", "add", "local", dead_url, "--kind", "ollama")
    assert missed.code == 1 and "did not answer" in missed.err
    assert "never answered" in _ok(odt("host", "list")).out
    assert odt("host", "probe", "local").code == 1

    _ok(odt("host", "add", "local", url, "--kind", "ollama"))
    [host] = _ok(odt("host", "list", "--json")).json()
    assert host["url"] == url and len(host["machines"]) == 1
    taken = odt("host", "add", "local", url, "--kind", "ollama")
    assert taken.code == 1 and "already a host" in taken.err


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["host", "add", "a/b", "http://127.0.0.1:1", "--kind", "ollama"], "contain '/'"),
        (["host", "add", "a", "127.0.0.1:1", "--kind", "ollama"], "must look like"),
        (["host", "add", "a", "http://u:p@127.0.0.1:1", "--kind", "ollama"], "not accepted"),
        (["host", "add", "a", "http://127.0.0.1:1", "--kind", "router", "--slots", "2"], "ollama"),
        (["host", "probe", "nobody"], "no host called"),
        (["machine", "trust", "no/body"], "there is no machine"),
        (["run", "nothing", "--model", "m"], "there is no project"),
        (["status", "abcdef"], "there is no run"),
        (["stop", "abcdef"], "there is no run"),
        (["project", "create", "p", "--data", "missing.csv"], "there is no file"),
        (["import-v1", "missing-folder"], "no projects.csv"),
    ],
)
def test_what_cannot_be_done_exits_with_1_and_says_why(
    odt: Run, argv: list[str], message: str
) -> None:
    result = odt(*argv)
    assert result.code == 1
    assert message in result.err


def test_project_create_refuses_a_taken_name_and_an_empty_config(
    odt: Run, files: tuple[Path, Path], tmp_path: Path
) -> None:
    data, config = files
    _ok(odt("project", "create", "notes", "--data", data))
    assert "already a project" in odt("project", "create", "notes", "--data", data).err
    empty = tmp_path / "empty.csv"
    empty.write_text("a,b\n1,2\n", encoding="utf-8")
    refused = odt("project", "create", "other", "--data", data, "--config", empty)
    assert refused.code == 1 and "no output columns" in refused.err
    assert len(_ok(odt("project", "list", "--json")).json()) == 1
    no_columns = odt("run", "notes", "--model", "m")
    assert no_columns.code == 1 and "no output columns" in no_columns.err


def test_import_v1_brings_projects_over(odt: Run, tmp_path: Path) -> None:
    folder = tmp_path / "v1"
    (folder / "media").mkdir(parents=True)
    (folder / "media" / "d.csv").write_text("a\n1\n", encoding="utf-8")
    (folder / "projects.csv").write_text(
        "project_id,name,csv_path\np1,old,d.csv\n", encoding="utf-8"
    )
    (folder / "d.csv").write_text("a\n1\n", encoding="utf-8")
    imported = _ok(odt("import-v1", folder))
    assert "imported: old (1 rows)" in imported.out
    assert _ok(odt("import-v1", folder, "--json")).json()["projects"][0]["status"] == "existing"

    (folder / "projects.csv").write_text(
        "project_id,name,csv_path\np2,gone,no.csv\n", encoding="utf-8"
    )
    assert odt("import-v1", folder).code == 1


def test_run_wait_follows_an_engine_in_another_process(
    odt: Run, url: str, files: tuple[Path, Path]
) -> None:
    _project(odt, url, files)
    engine = subprocess.Popen([*_ODT, "engine"], stderr=subprocess.PIPE, text=True)
    try:
        assert engine.stderr is not None
        assert "working for" in engine.stderr.readline()
        _wait_for_engine(odt)
        second = odt("engine")
        assert second.code == 1 and "already running" in second.err
        ran = _ok(odt("run", "notes", "--model", "fake-model", "--wait"))
        assert ": finished" in ran.out
    finally:
        engine.send_signal(signal.SIGTERM)
        assert engine.wait(timeout=20) == 0
        engine.communicate()


def _wait_for_engine(odt: Run) -> None:
    deadline = time.monotonic() + 10
    while "engine: running" not in odt("status").out:
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_without_a_command_it_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    listed = capsys.readouterr().out
    for command in ("host", "machine", "project", "run", "status", "retry-failed", "engine"):
        assert command in listed


def test_serve_is_registered_when_the_api_provides_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def add_parser(subparsers):  # type: ignore[no-untyped-def]
        subparsers.add_parser("serve").set_defaults(func=lambda args: 3)

    module = types.ModuleType("odt.api.serve")
    module.add_parser = add_parser  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "odt.api.serve", module)
    assert main(["serve"]) == 3


def test_the_cli_works_without_the_api(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setitem(sys.modules, "odt.api.serve", None)  # as if it were not there
    assert main([]) == 0
    with pytest.raises(SystemExit) as refused:
        main(["serve"])
    assert refused.value.code == 2


def test_an_image_server_is_a_kind_of_host(odt: Run, dead_url: str) -> None:
    added = odt("host", "add", "pictures", dead_url, "--kind", "sd", "--slots", 2)
    assert "Added host pictures (sd)." in added.out
    [host] = _ok(odt("host", "list", "--json")).json()
    assert (host["name"], host["kind"]) == ("pictures", "sd")


def test_a_run_of_image_columns_names_no_model(
    odt: Run, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§12. The steps that make images are stood in for; no run is worked on."""
    claims = types.SimpleNamespace(
        steps_for=lambda column: PlainSteps() if is_image(column) else None
    )
    monkeypatch.setattr(steps, "_extensions", lambda: (claims,))
    conn = open_database(data_dir)
    try:
        project = repo_projects.create(conn, "pictures", "image")
        load_dataset(conn, project.id, b"note\nsynthetic\n", filename="notes.csv")
        spec = ColumnSpec(name="p", prompt="{note}", extra={"image": {"model": "example/model"}})
        repo_columns.create_column(conn, project.id, "p", 0, spec)
        notes = repo_projects.create(conn, "notes")
        load_dataset(conn, notes.id, b"note\nsynthetic\n", filename="notes.csv")
        repo_columns.create_column(conn, notes.id, "mood", 0, ColumnSpec("mood", "Mood?"))
    finally:
        conn.close()

    ran = _ok(odt("run", "pictures"))

    assert "1 cells, with example/model." in ran.out
    assert "Created run 1" in ran.out
    refused = odt("run", "notes")
    assert refused.code == 1 and "at least one model" in refused.err


def test_status_names_the_columns_cut_off_at_the_token_limit(
    odt: Run, url: str, fake: FakeServer, files: tuple[Path, Path]
) -> None:
    data, config = files
    fake.finish_reason = "length"
    _ok(odt("host", "add", "local", url, "--kind", "ollama"))
    _ok(odt("project", "create", "notes", "--data", data, "--config", config))
    odt("run", "notes", "--model", "fake-model", "--wait")

    [summary] = _ok(odt("status", "--json")).json()
    assert summary["cut_off"] == [{"column": "mood", "cells": 3}]
    said = _ok(odt("status", summary["id"])).out
    assert "cut off at the token limit: 3 cells of mood; raise max_tokens" in said


def test_a_random_sample_is_printed_with_the_seed_that_takes_it_again(
    odt: Run, url: str, files: tuple[Path, Path]
) -> None:
    _project(odt, url, files)
    wanted = ("run", "notes", "--model", "fake-model", "--sample", 2, "--wait")
    ran = _ok(odt(*wanted, "--sample-mode", "random", "--sample-seed", 5))
    assert "a random sample of 2" in ran.out
    assert "--sample 2 --sample-mode random --sample-seed 5" in ran.out

    [summary] = _ok(odt("status", "--json")).json()
    shown = _ok(odt("status", summary["id"]))
    assert "rows: a random sample of 2, seed 5" in shown.out
    out = files[0].parent / "sample.csv"
    _ok(odt("export", summary["id"], "--out", out))
    # seed 5 takes the second and third of the three rows
    assert [row["id"] for row in csv.DictReader(out.open(encoding="utf-8"))] == ["2", "3"]

    first = _ok(odt(*wanted, "--json")).json()
    assert "rows: the first 2" in _ok(odt("status", first["id"])).out

    alone = odt(*wanted, "--sample-seed", 5)
    assert alone.code == 1 and "--sample-seed needs --sample-mode random" in alone.err
    every = odt("run", "notes", "--model", "fake-model", "--sample-mode", "random")
    assert every.code == 1 and "--sample-mode random needs --sample N" in every.err
