"""Votes, gold and arenas (migration 0004, DESIGN §19 and §21)."""

from __future__ import annotations

import sqlite3

import pytest

from odt.db import repo_arenas as arenas
from odt.db import repo_cells as cells
from odt.db import repo_gold as gold
from odt.db import repo_votes as votes

_BY = votes.Provenance("m1", "alpha", "synthetic", 11, 7, 120)


def _leased(conn: sqlite3.Connection, run_id: str, row: int = 0) -> int:
    cell = cells.cells_by_row_range(conn, run_id, row, row)[0]
    assert cells.lease(conn, run_id, cell.id, lease_seconds=60) is not None
    return cell.id


def _raw_vote(conn: sqlite3.Connection, cell_id: int, **changes: object) -> None:
    values: dict[str, object] = {
        "cell_id": cell_id,
        "role": "answer",
        "value": "yes",
        "machine_id": "m1",
        "machine_name": "alpha",
        "served_model": "synthetic",
        "prompt_tokens": 1,
        "completion_tokens": 1,
        "elapsed_ms": 1,
        "created_at": "2026-01-01T00:00:00",
    }
    values.update(changes)
    names, marks = ", ".join(values), ", ".join("?" * len(values))
    conn.execute(f"INSERT INTO votes ({names}) VALUES ({marks})", tuple(values.values()))


def test_a_vote_returns_the_cell_to_pending_in_the_same_write(
    conn: sqlite3.Connection, run_id: str
) -> None:
    cell_id = _leased(conn, run_id)
    conn.execute("UPDATE cells SET tries = 2 WHERE id = ?", (cell_id,))
    before = cells.get_cell(conn, cell_id).seq

    after = votes.record_and_requeue(
        conn,
        cell_id,
        ballot=votes.Ballot("answer", "yes", "why", sure=False),
        by=_BY,
        escalate=True,
    )

    assert after is not None
    assert (after.status, after.tries, after.value, after.machine_id) == ("pending", 0, None, None)
    assert after.seq > before
    [vote] = votes.list_for_cell(conn, cell_id)
    assert (vote.value, vote.explanation, vote.sure, vote.provenance) == ("yes", "why", False, _BY)
    assert votes.progress(conn, [cell_id]) == {cell_id: ((vote,), True)}


@pytest.mark.parametrize("status", ["pending", "done"])
def test_i1_only_a_leased_cell_takes_a_vote(
    conn: sqlite3.Connection, run_id: str, status: str
) -> None:
    cell_id = _leased(conn, run_id)
    if status == "pending":
        cells.requeue_cell(conn, cell_id)
    else:
        votes.finish(conn, cell_id, value="x", by=_BY)

    ballot = votes.Ballot("voter", "late")
    assert votes.record_and_requeue(conn, cell_id, ballot=ballot, by=_BY) is None
    assert votes.finish(conn, cell_id, value="late", by=_BY, ballot=ballot) is None
    assert votes.list_for_cell(conn, cell_id) == []
    with pytest.raises(sqlite3.IntegrityError, match="leased"):
        _raw_vote(conn, cell_id)


def test_i1_a_vote_needs_an_answer(conn: sqlite3.Connection, run_id: str) -> None:
    cell_id = _leased(conn, run_id)
    with pytest.raises(sqlite3.IntegrityError, match="votes.value"):
        _raw_vote(conn, cell_id, value=None)
    with pytest.raises(sqlite3.IntegrityError):
        _raw_vote(conn, cell_id, role="guess")


@pytest.mark.parametrize(
    "missing",
    [
        "machine_id",
        "machine_name",
        "served_model",
        "prompt_tokens",
        "completion_tokens",
        "elapsed_ms",
    ],
)
def test_i3_a_vote_needs_its_full_provenance(
    conn: sqlite3.Connection, run_id: str, missing: str
) -> None:
    cell_id = _leased(conn, run_id)
    with pytest.raises(sqlite3.IntegrityError, match=missing):
        _raw_vote(conn, cell_id, **{missing: None})
    with pytest.raises(ValueError, match="I3"):
        votes.record_and_requeue(conn, cell_id, ballot=votes.Ballot("answer", "yes"), by=None)


def test_finish_writes_the_flag_and_the_provenance_together(
    conn: sqlite3.Connection, run_id: str
) -> None:
    cell_id = _leased(conn, run_id)
    other = votes.Provenance("m2", "beta", "second", 3, 4, 5)

    done = votes.finish(
        conn,
        cell_id,
        value="yes",
        by=_BY,
        flag="disagreement: yes 1, no 1",
        tries=1,
        ballot=votes.Ballot("voter", "no"),
        ballot_by=other,
    )

    assert done is not None
    assert (done.status, done.value, done.flag, done.machine_name, done.tries) == (
        "done",
        "yes",
        "disagreement: yes 1, no 1",
        "alpha",
        1,
    )
    assert [v.provenance for v in votes.list_for_cell(conn, cell_id)] == [other]


def test_a_re_run_clears_the_votes_the_flag_and_escalated_by_trigger(
    conn: sqlite3.Connection, run_id: str
) -> None:
    cell_id = _leased(conn, run_id)
    votes.record_and_requeue(
        conn, cell_id, ballot=votes.Ballot("answer", "a"), by=_BY, escalate=True
    )
    cells.lease(conn, run_id, cell_id, lease_seconds=60)
    votes.finish(conn, cell_id, value="b", by=_BY, flag="look")

    conn.execute("UPDATE cells SET status = 'pending', value = NULL WHERE id = ?", (cell_id,))

    assert votes.progress(conn, [cell_id]) == {cell_id: ((), False)}
    assert cells.get_cell(conn, cell_id).flag is None


def test_an_agent_label_never_replaces_a_human_label(
    conn: sqlite3.Connection, column_ids: dict[str, str], dataset_id: str
) -> None:
    column = column_ids["a"]
    assert gold.put(conn, column, dataset_id, 0, "first", "agent")
    assert gold.put(conn, column, dataset_id, 0, "second", "agent")
    assert gold.put(conn, column, dataset_id, 0, "third", "human")
    assert not gold.put(conn, column, dataset_id, 0, "fourth", "agent")

    label = gold.get(conn, column, dataset_id, 0)
    assert label is not None and (label.value, label.source) == ("third", "human")
    with pytest.raises(sqlite3.IntegrityError, match="never replaces"):
        conn.execute("UPDATE gold SET source = 'agent', value = 'x'")
    assert gold.put(conn, column, dataset_id, 0, "fifth", "human")
    assert [v.value for v in gold.list_labels(conn, column, dataset_id)] == ["fifth"]
    assert gold.remove(conn, column, dataset_id, 0)
    assert not gold.remove(conn, column, dataset_id, 0)


def test_gold_is_for_rows_the_dataset_has(
    conn: sqlite3.Connection, column_ids: dict[str, str], dataset_id: str
) -> None:
    assert gold.newest_dataset(conn, column_ids["a"]) is None
    with pytest.raises(sqlite3.IntegrityError):
        gold.put(conn, column_ids["a"], dataset_id, 99, "x", "human")
    with pytest.raises(sqlite3.IntegrityError):
        gold.put(conn, column_ids["a"], dataset_id, 0, "x", "model")
    gold.put(conn, column_ids["a"], dataset_id, 2, "x", "human")
    assert gold.newest_dataset(conn, column_ids["a"]) == dataset_id


def test_an_arena_round_trips(
    conn: sqlite3.Connection, project_id: str, column_ids: dict[str, str], dataset_id: str
) -> None:
    entries = {2: arenas.GoldEntry("yes", "human")}
    made = arenas.create(conn, project_id, column_ids["a"], dataset_id, [2, 0], entries)

    assert arenas.get(conn, made.id) == made
    assert made.rows == (2, 0)
    assert arenas.list_for_project(conn, project_id) == [made]
    assert arenas.get(conn, "no such arena") is None
