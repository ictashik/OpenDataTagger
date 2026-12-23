"""Gold labels (DESIGN §21): where they come from, who may change them, and the
queue of rows to label."""

from __future__ import annotations

from typing import Any

from arena_helpers import STRONG, World, data_csv, gold_of

from odt.db import repo_datasets, repo_gold
from odt.ingest import gold


def labels_of(world: World, project: str, column: str) -> list[tuple[int, str, str]]:
    found = world.gold(project, column)["labels"]
    return [(label["row"], label["value"], label["source"]) for label in found]


def test_an_agent_label_never_replaces_or_removes_a_persons(world: World) -> None:
    project = world.project(rows=4)
    column = world.column(project)
    world.label(project, column, [0])

    changes = gold.set_labels(
        world.conn, project, column, [(0, "bad"), (1, "good")], source="agent"
    )
    assert (changes.stored, changes.kept_human) == (1, 1)
    changes = gold.set_labels(world.conn, project, column, [(0, None)], source="agent")
    assert (changes.removed, changes.kept_human) == (0, 1)
    assert labels_of(world, project, column) == [(0, "good", "human"), (1, "good", "agent")]

    # A person replaces an agent's label, and then it is theirs.
    assert world.label(project, column, [1])["stored"] == 1
    assert labels_of(world, project, column)[1] == (1, "bad", "human")
    dataset = world.gold(project, column)["dataset_id"]
    assert not repo_gold.put(world.conn, column, dataset, 1, "good", "agent")


def test_an_agents_labels_are_scored_apart(world: World) -> None:
    project = world.project(rows=6)
    column = world.column(project)
    world.label(project, column, [0, 1])
    gold.set_labels(
        world.conn,
        project,
        column,
        [(row, gold_of(row)) for row in (2, 3, 4, 5)],
        source="agent",
    )
    assert world.gold(project, column)["arena"]["human"] == 2
    assert world.gold(project, column)["arena"]["agent"] == 4

    made = world.arena(project, column, STRONG)
    assert (made["human_gold"], made["agent_gold"]) == (2, 4)
    world.work()
    [contender] = world.ok("GET", f"/api/arenas/{made['id']}")["contenders"]
    # The model errs on row 3, which only the agent labelled.
    assert (contender["human"]["n"], contender["human"]["accuracy"]) == (2, 1.0)
    assert (contender["agent"]["n"], contender["agent"]["accuracy"]) == (4, 0.75)


def test_labels_are_checked_and_written_like_answers(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    answer = world.ok(
        "POST",
        f"/api/projects/{project}/gold",
        json={
            "column_id": column,
            "labels": [
                {"row": 0, "value": " GOOD "},
                {"row": 1, "value": "neither"},
                {"row": 3, "value": "good"},
            ],
        },
    )
    assert (answer["stored"], answer["rejected_count"]) == (1, 2)
    assert [r["row"] for r in answer["rejected"]] == [1, 3]
    assert labels_of(world, project, column) == [(0, "good", "human")]

    removed = world.ok(
        "POST",
        f"/api/projects/{project}/gold",
        json={"column_id": column, "labels": [{"row": 0, "value": None}]},
    )
    assert removed["removed"] == 1 and labels_of(world, project, column) == []

    path = f"/api/projects/{project}/gold"
    world.refused("POST", path, json={"column_id": column})
    world.refused("POST", path, json={"column_id": column, "labels": [], "from_column": "truth"})
    world.refused("POST", path, json={"column_id": "nope", "labels": []})
    world.refused("GET", f"{path}?column_id=nope")


def test_the_queue_is_a_stable_sample_of_what_is_not_labelled(world: World) -> None:
    project = world.project()
    column = world.column(project)
    path = f"/api/projects/{project}/gold/queue?column_id={column}"
    first = world.ok("GET", f"{path}&limit=5")
    assert (first["total"], first["labelled"], first["columns"]) == (30, 0, ["note", "truth"])
    order = [row["row"] for row in first["rows"]]
    assert order != sorted(order)
    assert first["rows"][0]["data"]["note"] == f"synthetic note {order[0]:05d}"
    assert set(first["rows"][0]) == {"row", "data"}  # no model's answer
    assert world.ok("GET", f"{path}&limit=5") == first

    world.label(project, column, order[:2])
    then = world.ok("GET", f"{path}&limit=3")
    assert then["labelled"] == 2
    assert [row["row"] for row in then["rows"]] == order[2:]


def test_the_answers_a_run_was_reviewed_on_become_labels(world: World) -> None:
    project = world.project(rows=5)
    column = world.column(project)
    run = world.ok("POST", f"/api/projects/{project}/runs", json={"models": [STRONG]})
    world.work()
    cells = world.ok("GET", f"/api/runs/{run['id']}/cells?row_from=0&row_to=100")
    ids = {cell["row_idx"]: cell["id"] for cell in cells}

    def review(row: int, **body: Any) -> None:
        world.ok("POST", f"/api/cells/{ids[row]}/review", json=body)

    review(0, action="accept")
    review(1, action="edit", value="good")
    review(2, action="reject")
    answer = world.ok(
        "POST",
        f"/api/projects/{project}/gold",
        json={"column_id": column, "from_run": run["id"]},
    )
    assert (answer["stored"], answer["skipped"]) == (2, 1)
    assert labels_of(world, project, column) == [(0, "good", "human"), (1, "good", "human")]


def test_a_data_column_can_be_the_answer_key_if_the_model_does_not_see_it(
    world: World,
) -> None:
    project = world.project(rows=4)
    column = world.column(project)  # its context is the note alone
    path = f"/api/projects/{project}/gold"
    answer = world.ok("POST", path, json={"column_id": column, "from_column": "truth"})
    assert answer["stored"] == 4
    assert [value for _, value, _ in labels_of(world, project, column)] == [
        "good",
        "bad",
        "good",
        "bad",
    ]
    world.refused("POST", path, json={"column_id": column, "from_column": "nothing"})


def test_an_answer_key_the_model_can_see_is_refused(world: World) -> None:
    project = world.project(rows=3)
    sees_all = world.column(project, "everything", context=None)
    first = world.column(project, "peeker", context=["truth"])
    after = world.column(
        project, "after", prompt="Given {peeker}, judge {note}.", context=["peeker", "note"]
    )
    path = f"/api/projects/{project}/gold"
    # Its own context, and the context of a column it depends on.
    for column, seer in ((sees_all, "everything"), (first, "peeker"), (after, "peeker")):
        said = world.refused("POST", path, json={"column_id": column, "from_column": "truth"})
        assert f"fills '{seer}' is shown 'truth'" in said
    assert world.count("gold") == 0


def test_gold_belongs_to_the_data_it_was_given_for(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    world.label(project, column, range(3))
    old = world.gold(project, column)["dataset_id"]
    world.ok(
        "POST",
        f"/api/projects/{project}/dataset",
        files={"file": ("more.csv", data_csv(5))},
    )
    now = world.gold(project, column)
    assert now["dataset_id"] != old
    assert (now["rows"], now["labelled"], now["labels"]) == (5, 0, [])
    assert now["arena"] == {"dataset_id": old, "human": 3, "agent": 0}
    # An arena scores the newest data that has gold.
    made = world.arena(project, column, STRONG)
    assert (made["dataset_id"], made["dataset_rows"], made["rows"]) == (old, 3, 3)


def test_labels_can_be_pinned_to_an_earlier_dataset(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    path = f"/api/projects/{project}/gold"
    first = repo_datasets.list_datasets(world.conn, project)[0].id
    world.label(project, column, [0, 1])
    assert world.gold(project, column)["dataset_id"] == first

    # More data arrives, and the project's current data is no longer the first.
    world.ok("POST", f"/api/projects/{project}/dataset", files={"file": ("more.csv", data_csv(5))})
    assert world.gold(project, column)["dataset_id"] != first

    pinned = world.ok(
        "POST",
        path,
        json={
            "column_id": column,
            "dataset_id": first,
            "labels": [{"row": 0, "value": "good"}, {"row": 1, "value": None}],
        },
    )
    assert pinned["dataset_id"] == first and pinned["removed"] == 1
    assert [label.row_idx for label in repo_gold.list_labels(world.conn, column, first)] == [0]
    current = world.gold(project, column)["dataset_id"]
    assert repo_gold.list_labels(world.conn, column, current) == []

    response = world.client.post(
        path, json={"column_id": column, "dataset_id": "nope", "labels": []}
    )
    assert response.status_code == 404


def test_a_data_column_of_an_earlier_dataset_can_be_the_answer_key(world: World) -> None:
    project = world.project(rows=3)
    column = world.column(project)
    path = f"/api/projects/{project}/gold"
    first = repo_datasets.list_datasets(world.conn, project)[0].id
    world.ok("POST", f"/api/projects/{project}/dataset", files={"file": ("more.csv", data_csv(5))})

    answer = world.ok(
        "POST", path, json={"column_id": column, "dataset_id": first, "from_column": "truth"}
    )
    # The first dataset has 3 rows; the current one has 5.
    assert (answer["dataset_id"], answer["stored"]) == (first, 3)
    assert [label.value for label in repo_gold.list_labels(world.conn, column, first)] == [
        "good",
        "bad",
        "good",
    ]
    current = world.gold(project, column)["dataset_id"]
    assert repo_gold.list_labels(world.conn, column, current) == []

    said = world.refused(
        "POST", path, json={"column_id": column, "from_run": "nope", "dataset_id": first}
    )
    assert "from_run's labels are of the run's data; give no dataset_id" in said
