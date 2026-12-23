"""The Arena of DESIGN §21, through the API and a real engine."""

from __future__ import annotations

from typing import Any

import pytest
from arena_helpers import ERRORS, ROWS, STRONG, WEAK, World, gold_of, judged, other, row_of

from odt.cli import main
from odt.db import repo_runs


def test_the_known_errors_of_two_models_give_exactly_their_accuracies(world: World) -> None:
    project = world.project()
    column = world.column(project)
    assert world.label(project, column)["stored"] == ROWS

    # The weak one is named first: the report must reorder.
    made = world.arena(project, column, WEAK, STRONG)
    assert (made["rows"], made["human_gold"], made["agent_gold"]) == (ROWS, ROWS, 0)
    assert not made["comparison"] and not made["finished"]
    world.work()
    report = world.ok("GET", f"/api/arenas/{made['id']}")

    assert report["finished"] and report["column"] == "sentiment"
    strong, weak = report["contenders"]
    assert (strong["label"], weak["label"]) == (STRONG, WEAK)
    for contender in (strong, weak):
        assert (contender["status"], contender["done"], contender["failed"]) == (
            "finished",
            ROWS,
            0,
        )
        assert contender["agent"] is None
        assert contender["seconds_per_cell"] > 0
        assert contender["tokens_per_cell"] == 11 + world.server.completion_tokens
        # One machine with one slot: the whole data is every row in turn.
        assert contender["projected_seconds"] == pytest.approx(
            contender["seconds_per_cell"] * ROWS
        )

    score = strong["human"]
    assert (score["n"], score["answered"], score["correct"]) == (30, 30, 27)
    assert score["accuracy"] == 0.9
    assert score["interval"] == pytest.approx([0.7438, 0.9654], abs=5e-5)
    assert score["kappa"] == pytest.approx(0.8)
    assert score["confusion"] == [
        {"gold": "bad", "answer": "bad", "count": 13},
        {"gold": "bad", "answer": "good", "count": 2},
        {"gold": "good", "answer": "bad", "count": 1},
        {"gold": "good", "answer": "good", "count": 14},
    ]
    score = weak["human"]
    assert (score["correct"], score["accuracy"]) == (18, 0.6)
    assert score["interval"] == pytest.approx([0.4232, 0.7541], abs=5e-5)
    assert score["kappa"] == pytest.approx(0.2)

    # Rows where anything disagrees come first.
    listed = world.ok("GET", f"/api/arenas/{made['id']}/rows?limit=500")
    assert listed["total"] == ROWS
    differing = sorted(ERRORS[STRONG] | ERRORS[WEAK])
    assert [row["row"] for row in listed["rows"][: len(differing)]] == differing
    assert [row["differs"] for row in listed["rows"]] == [True] * 13 + [False] * 17
    third = next(row for row in listed["rows"] if row["row"] == 3)
    assert third["data"]["note"] == "synthetic note 00003"
    assert (third["gold"], third["source"]) == (gold_of(3), "human")
    assert [(a["label"], a["value"], a["correct"]) for a in third["answers"]] == [
        (WEAK, other(gold_of(3)), False),
        (STRONG, other(gold_of(3)), False),
    ]
    page = world.ok("GET", f"/api/arenas/{made['id']}/rows?offset=12&limit=2")
    assert [row["row"] for row in page["rows"]] == [17, 12]

    assert [a["id"] for a in world.ok("GET", f"/api/projects/{project}/arenas")] == [made["id"]]


def test_arena_runs_are_absent_from_run_lists(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    project = world.project(rows=4)
    column = world.column(project)
    world.label(project, column, range(4))
    made = world.arena(project, column, STRONG)

    assert len(repo_runs.list_arena_runs(world.conn, made["id"])) == 1
    assert repo_runs.list_runs(world.conn, project) == []
    assert world.ok("GET", f"/api/projects/{project}/runs") == []
    run_id = made["contenders"][0]["run_id"]
    assert run_id not in world.client.get("/api/status").text
    assert run_id not in world.client.get(f"/api/projects/{project}").text
    assert main(["status", "--json"]) == 0
    assert run_id not in capsys.readouterr().out


def test_a_failed_answer_counts_as_wrong(world: World) -> None:
    good = judged({})

    def script(model: str, request: dict[str, Any]) -> Any:
        return "not an answer" if row_of(request) == 2 else good(model, request)

    world.server.script = script
    project = world.project(rows=5)
    column = world.column(project)
    world.label(project, column, range(5))
    made = world.arena(project, column, STRONG)
    world.work()

    [contender] = world.ok("GET", f"/api/arenas/{made['id']}")["contenders"]
    assert (contender["failed"], contender["answered"]) == (1, 4)
    score = contender["human"]
    assert (score["n"], score["answered"], score["failed"], score["correct"]) == (5, 4, 1, 4)
    assert score["accuracy"] == 0.8
    assert {"gold": "good", "answer": "(no answer)", "count": 1} in score["confusion"]
    [first, *_] = world.ok("GET", f"/api/arenas/{made['id']}/rows")["rows"]
    [answer] = first["answers"]
    assert (first["row"], answer["status"], answer["value"], answer["correct"]) == (
        2,
        "failed",
        None,
        False,
    )


def test_a_review_of_an_arena_answer_does_not_raise_its_score(world: World) -> None:
    project = world.project(rows=4)
    column = world.column(project)
    world.label(project, column, range(4))
    made = world.arena(project, column, STRONG)
    world.work()
    before = world.ok("GET", f"/api/arenas/{made['id']}")["contenders"][0]["human"]
    assert before["correct"] == 3

    wrong = world.ok("GET", f"/api/arenas/{made['id']}/rows")["rows"][0]
    world.ok(
        "POST",
        f"/api/cells/{wrong['answers'][0]['cell_id']}/review",
        json={"action": "edit", "value": wrong["gold"]},
    )
    assert world.ok("GET", f"/api/arenas/{made['id']}")["contenders"][0]["human"] == before


def test_without_gold_an_arena_is_a_comparison(world: World) -> None:
    project = world.project()
    column = world.column(project)
    path = f"/api/projects/{project}/arenas"
    body = {"column_id": column, "contenders": [{"models": [WEAK]}, {"models": [STRONG]}]}
    assert "no gold" in world.refused("POST", path, json=body)
    assert world.count("arenas") == world.count("runs") == 0

    made = world.arena(project, column, WEAK, STRONG, rows=8)
    assert made["comparison"] and made["rows"] == 8
    assert [c["label"] for c in made["contenders"]] == [WEAK, STRONG]
    world.work()
    report = world.ok("GET", f"/api/arenas/{made['id']}")
    assert all(c["human"] is None and c["agent"] is None for c in report["contenders"])
    listed = world.ok("GET", f"/api/arenas/{made['id']}/rows")
    assert listed["total"] == 8
    for row in listed["rows"]:
        first, second = row["answers"]
        assert first["correct"] is None and row["gold"] is None
        assert row["differs"] is (first["value"] != second["value"])
    assert [r["differs"] for r in listed["rows"]] == sorted(
        (r["differs"] for r in listed["rows"]), reverse=True
    )


def test_given_rows_and_a_number_of_rows(world: World) -> None:
    project = world.project()
    column = world.column(project)
    world.label(project, column, [1, 2, 5, 8, 13])

    chosen = world.arena(project, column, STRONG, rows=[8, 0, 8])
    assert (chosen["rows"], chosen["human_gold"]) == (2, 1)
    assert not chosen["comparison"]
    # A number takes that many of the gold rows.
    fewer = world.arena(project, column, STRONG, rows=3)
    assert (fewer["rows"], fewer["human_gold"]) == (3, 3)
    path = f"/api/projects/{project}/arenas"
    for rows in (0, [], [ROWS]):
        body = {"column_id": column, "contenders": [{"models": [STRONG]}], "rows": rows}
        world.refused("POST", path, json=body)
    assert world.count("arenas") == 2


def test_contenders_get_labels_that_tell_them_apart(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    world.label(project, column, range(3))
    versions = world.ok("GET", f"/api/projects/{project}/columns")[0]
    made = world.arena(
        project,
        column,
        contenders=[
            {"models": [STRONG]},
            {"models": [STRONG]},
            {"models": [STRONG], "column_version_id": versions["version_id"]},
            {"models": [WEAK, STRONG], "label": "either"},
        ],
    )
    assert [c["label"] for c in made["contenders"]] == [
        STRONG,
        f"{STRONG} #2",
        f"{STRONG} (v1)",
        "either",
    ]


def test_nothing_is_made_when_one_contender_cannot_be(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    world.label(project, column, range(3))
    body = {
        "column_id": column,
        "contenders": [{"models": [STRONG]}, {"models": [WEAK], "column_version_id": "nope"}],
    }
    world.refused("POST", f"/api/projects/{project}/arenas", json=body)
    assert world.count("arenas") == world.count("runs") == world.count("cells") == 0


def test_an_arena_also_fills_what_the_column_depends_on(world: World) -> None:
    def script(model: str, request: dict[str, Any]) -> Any:
        if "topic" in request["messages"][1]["content"].splitlines()[0]:
            return {"answer": "a parcel", "explanation": "it says so"}
        return {"answer": "good", "explanation": "a parcel is good"}

    world.server.script = script
    project = world.project(rows=2)
    world.column(project, "topic", type="text", options=[])
    column = world.column(
        project, prompt="Given {topic}, the sentiment.", context=["topic"]
    )
    world.label(project, column, range(2))
    made = world.arena(project, column, STRONG)
    world.work()

    [contender] = world.ok("GET", f"/api/arenas/{made['id']}")["contenders"]
    assert (contender["total"], contender["done"]) == (2, 2)
    assert contender["human"]["correct"] == 1  # row 0 is good, row 1 is bad
    assert world.count("cells") == 4
    # The cost is that of the scored column alone.
    assert contender["tokens_per_cell"] == 11 + world.server.completion_tokens


def test_gold_that_no_longer_fits_the_column_is_refused(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    world.label(project, column, range(3))
    world.ok("PATCH", f"/api/columns/{column}", json={"options": ["fine", "poor"]})
    body = {"column_id": column, "contenders": [{"models": [STRONG]}]}
    said = world.refused("POST", f"/api/projects/{project}/arenas", json=body)
    assert "label it again" in said
    assert world.count("arenas") == 0


def test_an_arena_outlives_its_column_and_goes_with_its_project(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    world.label(project, column, range(3))
    made = world.arena(project, column, STRONG)
    world.work()
    before = world.ok("GET", f"/api/arenas/{made['id']}")

    world.ok("PATCH", f"/api/columns/{column}", json={"archived": True})
    assert world.ok("GET", f"/api/arenas/{made['id']}") == before
    assert world.ok("GET", f"/api/projects/{project}/arenas") == [before]

    world.ok("DELETE", f"/api/projects/{project}")
    world.refused("GET", f"/api/arenas/{made['id']}")
    for table in ("arenas", "gold", "runs", "cells"):
        assert world.count(table) == 0, table


def test_a_version_of_another_type_cannot_be_a_contender(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    [first] = world.ok("GET", f"/api/projects/{project}/columns")
    world.ok("PATCH", f"/api/columns/{column}", json={"type": "text", "options": []})
    world.label(project, column, range(3))
    said = world.refused(
        "POST",
        f"/api/projects/{project}/arenas",
        json={
            "column_id": column,
            "contenders": [{"models": [STRONG], "column_version_id": first["version_id"]}],
        },
    )
    assert "cannot be compared" in said
    assert world.count("arenas") == 0


def test_a_number_column_reports_its_error(world: World) -> None:
    def script(model: str, request: dict[str, Any]) -> Any:
        return {"answer": row_of(request) + 1, "explanation": "counted"}

    world.server.script = script
    project = world.project(rows=4)
    column = world.column(project, "position", type="number", options=[])
    world.ok(
        "POST",
        f"/api/projects/{project}/gold",
        json={"column_id": column, "labels": [{"row": r, "value": "1"} for r in range(4)]},
    )
    made = world.arena(project, column, STRONG)
    world.work()
    [contender] = world.ok("GET", f"/api/arenas/{made['id']}")["contenders"]
    score = contender["human"]
    # Answers 1, 2, 3, 4 against 1: one right, errors 0, 1, 2, 3.
    assert (score["correct"], score["mae"]) == (1, 1.5)
    assert score["kappa"] is None and score["confusion"] is None
