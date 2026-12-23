"""``odt gold`` and ``odt arena`` (DESIGN §26)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from arena_helpers import STRONG, WEAK, World

from odt.cli import main


def odt(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    capsys.readouterr()
    code = main(list(argv))
    said = capsys.readouterr()
    return code, said.out, said.err


def test_gold_from_a_file_and_from_a_column(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    project = world.project(rows=4)
    column = world.column(project)
    labels = tmp_path / "labels.csv"
    labels.write_text("row,value\n1,good\n2,bad\n3,\nx,good\n4,neither\n5,good\n", encoding="utf-8")
    target = ("synthetic", "--column", "sentiment")

    code, out, _ = odt(capsys, "gold", "set", *target, "--file", str(labels))
    assert code == 1  # something was not stored
    assert "2 labels stored" in out and "row x" in out and "row 4" in out and "row 5" in out

    code, out, _ = odt(capsys, "gold", "show", *target)
    assert code == 0 and "2 of 4 rows" in out and "2 by a person" in out

    code, out, _ = odt(capsys, "gold", "set", *target, "--from-column", "truth", "--json")
    assert code == 0 and json.loads(out)["stored"] == 4
    code, out, _ = odt(capsys, "gold", "show", *target, "--json")
    assert [(x["row"], x["value"]) for x in json.loads(out)] == [
        (1, "good"),
        (2, "bad"),
        (3, "good"),
        (4, "bad"),
    ]
    api = world.ok("GET", f"/api/projects/{project}/gold?column_id={column}")
    assert [x["row"] for x in api["labels"]] == [0, 1, 2, 3]  # the API keeps its own

    labels.write_text("row,value\n0,bad\n1,bad\n", encoding="utf-8")  # counted from 0
    code, _, err = odt(capsys, "gold", "set", *target, "--file", str(labels))
    assert code != 0 and "from 1" in err
    code, out, _ = odt(capsys, "gold", "show", *target, "--json")
    assert [x["value"] for x in json.loads(out)] == ["good", "bad", "good", "bad"]

    labels.write_text("answer\ngood\n", encoding="utf-8")
    code, _, err = odt(capsys, "gold", "set", *target, "--file", str(labels))
    assert code != 0 and "row and value" in err
    code, _, err = odt(capsys, "gold", "show", "synthetic", "--column", "nope")
    assert code != 0 and "sentiment" in err


def test_gold_from_a_runs_reviews(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    project = world.project(rows=3)
    world.column(project)
    run = world.ok("POST", f"/api/projects/{project}/runs", json={"models": [STRONG]})
    world.work()
    [first, *_] = world.ok("GET", f"/api/runs/{run['id']}/cells?row_from=0&row_to=100")
    world.ok("POST", f"/api/cells/{first['id']}/review", json={"action": "accept"})

    code, out, _ = odt(
        capsys, "gold", "set", "synthetic", "--column", "sentiment", "--from-run", run["id"][:8]
    )
    assert code == 0 and "1 labels stored" in out


def test_an_arena_from_the_command_line(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    project = world.project(rows=6)
    world.column(project)
    target = ("synthetic", "--column", "sentiment")
    odt(capsys, "gold", "set", *target, "--from-column", "truth")

    code, out, err = odt(
        capsys, "arena", *target, "--model", WEAK, "--model", STRONG, "--wait"
    )
    assert code == 0, err
    assert "Accuracy against 6 labels by people" in out
    table = out[out.index("Accuracy against") :]
    # Rows 0..5 are all wrong for the weak model; the strong one errs on row 3.
    assert table.index(STRONG) < table.index(WEAK)
    assert "83.3%" in table and "0.0%" in table and "5/6" in table
    assert "not accuracy" not in out

    [listed] = world.ok("GET", f"/api/projects/{project}/arenas")
    code, out, _ = odt(capsys, "arena", "report", listed["id"], "--json")
    assert code == 0
    report = json.loads(out)
    assert [c["label"] for c in report["contenders"]] == [STRONG, WEAK]
    assert report["contenders"][0]["human"]["correct"] == 5

    for argv in (("report",), ("synthetic",), ("report", "nope"), (*target, "extra")):
        code, _, err = odt(capsys, "arena", *argv)
        assert code != 0 and err, argv
