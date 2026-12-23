"""Which rows a sample takes (issue #92, §5 Sampling): the first N, or N drawn
at random from a seed the run keeps."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from engine_helpers import (
    MODEL,
    Fleet,
    cell_views,
    completions,
    finish,
    make_project,
    spec,
    user_text,
)

from odt.db import repo_cells, repo_runs
from odt.engine import InvalidRequestError, create_run, preview_run, resume_run, runs

ECHO = spec("echo", prompt="Repeat {note}.")


def rows_of(conn: sqlite3.Connection, run_id: str) -> list[int]:
    return [view.row_idx for view in cell_views(conn, run_id)]


def seed_of(conn: sqlite3.Connection, run_id: str) -> int | None:
    run = repo_runs.get_run(conn, run_id)
    assert run is not None
    return run.sample_seed


def test_the_draw_of_a_seed_is_fixed() -> None:
    # A change here would make an old seed name other rows.
    assert runs.sampled_row_idxs(7, 100, 5) == [6, 19, 41, 50, 83]


async def test_two_runs_with_one_seed_ask_the_same_random_rows(
    conn: sqlite3.Connection, data_dir: Path, fleet: Fleet
) -> None:
    server = await fleet.add("local")
    project = make_project(conn, [ECHO], rows=100)
    wanted = [6, 19, 41, 50, 83]
    made = [
        create_run(
            conn, project, models=[MODEL], sample_rows=5, sample_mode="random", sample_seed=7
        )
        for _ in range(2)
    ]
    await finish(data_dir)

    for created in made:
        assert rows_of(conn, created.run_id) == wanted
        assert seed_of(conn, created.run_id) == 7
        assert created.preview.sample_seed == 7
        assert (created.preview.rows, created.preview.cells) == (5, 5)
    asked = sorted(user_text(request) for request in completions(server))
    assert len(asked) == 10
    assert all(f"synthetic note {idx:05d}" in asked[2 * i] for i, idx in enumerate(wanted))


async def test_a_random_sample_without_a_seed_stores_the_one_it_drew(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    await fleet.add("local")
    project = make_project(conn, [ECHO], rows=200)
    created = create_run(conn, project, models=[MODEL], sample_rows=8, sample_mode="random")

    seed = seed_of(conn, created.run_id)
    assert seed is not None and 0 <= seed < runs.SAMPLE_SEED_SPACE
    assert created.preview.sample_seed == seed
    assert rows_of(conn, created.run_id) == runs.sampled_row_idxs(seed, 200, 8)
    again = create_run(
        conn, project, models=[MODEL], sample_rows=8, sample_mode="random", sample_seed=seed
    )
    assert rows_of(conn, again.run_id) == rows_of(conn, created.run_id)


async def test_the_first_rows_and_a_full_run_are_as_before(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    await fleet.add("local")
    project = make_project(conn, [ECHO], rows=6)
    first = create_run(conn, project, models=[MODEL], sample_rows=3)
    named = create_run(conn, project, models=[MODEL], sample_rows=3, sample_mode="first")
    full = create_run(conn, project, models=[MODEL])

    assert rows_of(conn, first.run_id) == rows_of(conn, named.run_id) == [0, 1, 2]
    assert rows_of(conn, full.run_id) == [0, 1, 2, 3, 4, 5]
    assert [seed_of(conn, run.run_id) for run in (first, named, full)] == [None] * 3


async def test_a_random_sample_larger_than_the_data_takes_every_row(
    conn: sqlite3.Connection, fleet: Fleet
) -> None:
    await fleet.add("local")
    project = make_project(conn, [ECHO], rows=4)
    created = create_run(conn, project, models=[MODEL], sample_rows=50, sample_mode="random")

    assert rows_of(conn, created.run_id) == [0, 1, 2, 3]
    assert created.preview.rows == 4


async def test_i6_an_interrupted_creation_completes_on_the_same_random_rows(
    conn: sqlite3.Connection, fleet: Fleet, monkeypatch: pytest.MonkeyPatch
) -> None:
    await fleet.add("local")
    project = make_project(conn, [ECHO], rows=100)
    write_cells = repo_cells.materialise
    calls: list[int] = []

    def stop_after_one_chunk(
        connection: sqlite3.Connection, run_id: str, items: Sequence[Any]
    ) -> None:
        if calls:
            raise KeyboardInterrupt
        calls.append(1)
        write_cells(connection, run_id, items)

    monkeypatch.setattr(runs, "CHUNK_CELLS", 2)
    monkeypatch.setattr(runs.cells, "materialise", stop_after_one_chunk)
    with pytest.raises(KeyboardInterrupt):
        create_run(
            conn, project, models=[MODEL], sample_rows=5, sample_mode="random", sample_seed=7
        )
    monkeypatch.undo()
    [run] = repo_runs.list_runs(conn, project)
    assert (run.status, rows_of(conn, run.id)) == ("draft", [6, 19])

    resume_run(conn, run.id)
    assert rows_of(conn, run.id) == [6, 19, 41, 50, 83]


@pytest.mark.parametrize(
    ("words", "options"),
    [
        ("first or random", {"sample_rows": 2, "sample_mode": "last"}),
        ("needs sample_rows", {"sample_mode": "random"}),
        ("needs sample_mode random", {"sample_rows": 2, "sample_seed": 1}),
        ("sample_seed is 0 to", {"sample_rows": 2, "sample_mode": "random", "sample_seed": -1}),
        ("sample_seed is 0 to", {"sample_rows": 2, "sample_mode": "random", "sample_seed": 2**31}),
    ],
)
def test_a_sample_that_cannot_be_drawn_is_refused(
    conn: sqlite3.Connection, words: str, options: dict[str, Any]
) -> None:
    project = make_project(conn, [ECHO], rows=4)
    for call in (preview_run, create_run):
        with pytest.raises(InvalidRequestError, match=words):
            call(conn, project, models=[MODEL], **options)
    assert repo_runs.list_runs(conn, project) == []
