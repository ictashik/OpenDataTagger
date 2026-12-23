"""The CLI and the server both write (DESIGN §5): an action taken by one must
survive what the other was about to do. Also the person's actions on a run and
on cells (§6). Synthetic data only."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from odt.contracts import ColumnSpec, RunSnapshot
from odt.db import open_db
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_reviews as reviews
from odt.db import repo_runs as runs

ANSWER = {
    "value": "alpha",
    "machine_id": "machine-1",
    "machine_name": "synthetic-1",
    "served_model": "synthetic",
    "prompt_tokens": 10,
    "completion_tokens": 2,
    "elapsed_ms": 5,
}


@dataclass
class Setup:
    """A running run of two columns (``b`` depends on ``a``) over two rows;
    ``engine`` and ``person`` are two connections to the same database."""

    engine: sqlite3.Connection
    person: sqlite3.Connection
    run_id: str
    a: list[int]
    b: list[int]

    def lease(self, cell_id: int) -> cells.Cell | None:
        return cells.lease(self.engine, self.run_id, cell_id, lease_seconds=60.0)

    def complete(self, cell_id: int) -> None:
        assert self.lease(cell_id) is not None
        assert cells.complete_cell(self.engine, cell_id, **ANSWER) is not None

    def fail(self, cell_id: int) -> None:
        assert self.lease(cell_id) is not None
        assert cells.fail_cell(self.engine, cell_id, error="timeout", tries=3) is not None

    def status(self) -> str:
        run = runs.get_run(self.engine, self.run_id)
        assert run is not None
        return run.status

    def feed(self) -> int:
        """The newest seq a client following the feed has seen."""
        return max(view.seq for view in cells.changes_since(self.engine, self.run_id, 0))

    def changed(self, since: int) -> dict[int, bool]:
        """``{cell_id: blocked}`` for what the feed sends after ``since``."""
        return {v.id: v.blocked for v in cells.changes_since(self.engine, self.run_id, since)}


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[Setup]:
    engine = open_db(tmp_path / "odt.sqlite3")
    person = open_db(tmp_path / "odt.sqlite3")
    project = projects.create(engine, "synthetic")
    dataset = datasets.create_dataset(engine, project.id, "s.csv", ["notes"], 2, "0" * 64)
    versions = [
        columns.create_column(engine, project.id, name, position, ColumnSpec(name=name, prompt="?"))
        for position, name in enumerate("ab")
    ]
    run = runs.create_run(
        engine,
        project.id,
        dataset.id,
        1,
        RunSnapshot(
            columns=tuple((v.column_id, v.id, v.spec) for v in versions),
            context_columns=None,
            models=("synthetic",),
            machine_ids=("machine-1",),
        ),
    )
    cells.materialise(engine, run.id, [(i, v.column_id, v.id) for i in range(2) for v in versions])
    runs.set_status(engine, run.id, "running")
    ids = [int(row[0]) for row in engine.execute("SELECT id FROM cells ORDER BY id")]
    try:
        yield Setup(engine, person, run.id, a=ids[0::2], b=ids[1::2])
    finally:
        engine.close()
        person.close()


# --- one writer acting on what the other did ------------------------------------


@pytest.mark.parametrize("action", ["pause_run", "stop_run"])
def test_nothing_is_leased_after_another_process_paused_or_stopped(setup, action: str) -> None:
    assert getattr(runs, action)(setup.person, setup.run_id) is not None
    assert setup.lease(setup.a[0]) is None


def test_a_stale_status_change_does_not_overwrite_a_stop(setup: Setup) -> None:
    runs.stop_run(setup.person, setup.run_id)
    moved = runs.set_status(
        setup.engine, setup.run_id, "waiting", wait_reason="x", expected=("running",)
    )
    assert moved is None
    assert setup.status() == "stopped"


def test_run_actions_follow_the_state_machine(setup: Setup) -> None:
    conn, run_id = setup.engine, setup.run_id
    assert runs.resume_run(conn, run_id) is None  # running: nothing to resume
    assert runs.pause_run(conn, run_id).status == "paused"
    assert runs.pause_run(conn, run_id) is None
    assert runs.retry_failed_run(conn, run_id).status == "paused"  # stays paused
    assert runs.resume_run(conn, run_id).status == "running"
    runs.set_status(conn, run_id, "finished")
    assert runs.stop_run(conn, run_id) is None
    assert runs.pause_run(conn, run_id) is None
    assert setup.status() == "finished"


def test_list_runs_by_status(setup: Setup) -> None:
    found = runs.list_runs_by_status(setup.person, ("running", "waiting"))
    assert [run.id for run in found] == [setup.run_id]
    assert runs.list_runs_by_status(setup.person, ("paused",)) == []
    assert runs.list_runs_by_status(setup.person, ()) == []


# --- cells ------------------------------------------------------------------------


def test_requeue_returns_one_leased_cell_to_pending(setup: Setup) -> None:
    """§10: the retry rows of the outcome table."""
    setup.lease(setup.a[0])
    setup.lease(setup.a[1])
    cell = cells.requeue_cell(setup.engine, setup.a[0], tries=1, error="invalid")
    assert cell is not None
    assert (cell.status, cell.tries, cell.error, cell.value) == ("pending", 1, "invalid", None)
    assert cell.lease_expires_at is None
    assert cells.get_cell(setup.engine, setup.a[1]).status == "leased"
    # A free retry (unreachable, no_capacity) keeps tries.
    setup.lease(setup.a[0])
    assert cells.requeue_cell(setup.engine, setup.a[0]).tries == 1
    # A late reply after a stop changes nothing.
    runs.stop_run(setup.person, setup.run_id)
    assert cells.requeue_cell(setup.engine, setup.a[1], tries=1) is None
    assert cells.get_cell(setup.engine, setup.a[1]).status == "cancelled"


def test_rerun_reopens_a_finished_run_and_forgets_the_old_answer(setup: Setup) -> None:
    for cell_id in setup.a + setup.b:
        setup.complete(cell_id)
    setup.engine.execute("UPDATE cells SET flag = 'look'")
    runs.set_status(setup.engine, setup.run_id, "finished", finished_at="2026-01-01T00:00:00")
    cell = cells.rerun_cell(setup.person, setup.a[0])
    assert cell is not None
    assert (cell.prompt_tokens, cell.completion_tokens, cell.elapsed_ms, cell.flag) == (None,) * 4
    run = runs.get_run(setup.engine, setup.run_id)
    assert (run.status, run.finished_at) == ("running", None)
    assert setup.lease(setup.a[0]) is not None


def test_retry_failed_keeps_a_persons_answer(setup: Setup) -> None:
    setup.fail(setup.a[0])
    setup.fail(setup.a[1])
    reviews.add_review(setup.person, setup.a[0], "edit", "human")
    runs.set_status(setup.engine, setup.run_id, "finished_with_errors")

    assert runs.retry_failed_run(setup.person, setup.run_id).status == "running"
    edited, retried = (cells.get_cell_view(setup.engine, cell_id) for cell_id in setup.a)
    assert (edited.status, edited.effective_value) == ("failed", "human")
    assert (retried.status, retried.tries) == ("pending", 0)


# --- blocked is computed, so the feed has to carry it (§6, §11) ------------------


def test_the_feed_sends_the_cells_a_change_blocks_or_unblocks(setup: Setup) -> None:
    conn, a, b = setup.engine, setup.a[0], setup.b[0]
    setup.lease(a)
    seen = setup.feed()
    cells.fail_cell(conn, a, error="timeout")
    assert setup.changed(seen) == {a: False, b: True}

    seen = setup.feed()
    reviews.add_review(setup.person, a, "edit", "human")
    assert setup.changed(seen) == {a: False, b: False}

    seen = setup.feed()
    reviews.add_review(setup.person, a, "accept")  # no longer an edit
    assert setup.changed(seen) == {a: False, b: True}

    seen = setup.feed()
    cells.rerun_cell(setup.person, a)
    assert setup.changed(seen) == {a: False, b: False}


def test_the_feed_sends_the_cells_a_bulk_retry_unblocks(setup: Setup) -> None:
    setup.fail(setup.a[0])
    seen = setup.feed()
    runs.retry_failed_run(setup.person, setup.run_id)
    assert setup.changed(seen) == {setup.a[0]: False, setup.b[0]: False}


def test_removing_reviews_reaches_the_feed(setup: Setup) -> None:
    setup.fail(setup.a[0])
    reviews.add_review(setup.person, setup.a[0], "edit", "human")
    seen = setup.feed()
    assert reviews.delete_for_cell(setup.person, setup.a[0]) == 1
    assert setup.changed(seen) == {setup.a[0]: False, setup.b[0]: True}
