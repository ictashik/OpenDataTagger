"""``apply`` (PLANSPEC §4) and ``preview``."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import pytest
from planspec_helpers import Runs, add_machine, column, plan

from odt.db import repo_columns, repo_datasets, repo_fleet, repo_projects, repo_runs
from odt.planspec import Applied, PlanError, apply, preview


def _apply(
    conn: sqlite3.Connection, runs: Runs, value: dict[str, Any], **kwargs: Any
) -> Applied:
    return apply(value, conn, Path("."), create_run=runs, **kwargs)


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = ("projects", "datasets", "rows", "columns", "column_versions", "runs")
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}


def _allowed(conn: sqlite3.Connection, applied: Applied) -> tuple[str, ...] | None:
    project = repo_projects.get(conn, applied.project_id)
    assert project is not None
    return project.allowed_machines


def _machines_of(conn: sqlite3.Connection, run_id: str | None) -> set[str]:
    assert run_id is not None
    run = repo_runs.get_run(conn, run_id)
    assert run is not None
    return set(run.snapshot.machine_ids)


def test_applying_the_same_plan_twice_creates_nothing_new(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    first = _apply(conn, runs, plan(context=["note"]))
    before = _counts(conn)
    second = _apply(conn, runs, plan(context=["note"]))
    assert _counts(conn) == before
    assert (second.run_id, second.existing) == (first.run_id, True)
    assert second.dataset_id == first.dataset_id
    assert len(runs.calls) == 1
    forced = _apply(conn, runs, plan(context=["note"]), force_new_run=True)
    assert forced.run_id != first.run_id and not forced.existing


def test_a_plan_without_a_run_only_sets_the_project_up(
    conn: sqlite3.Connection, runs: Runs
) -> None:
    applied = apply(plan(run=None), conn, ".")
    assert applied.run_id is None and applied.rows == 3
    assert _counts(conn)["runs"] == 0
    with pytest.raises(ValueError, match="create_run"):
        apply(plan(), conn, ".")


def test_changed_and_missing_columns(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    a = column(name="a")
    b = column(name="b")
    first = _apply(conn, runs, plan(columns=[a, b]))
    ids = {c.name: c.id for c in repo_columns.list_columns(conn, first.project_id)}

    fewer = plan(columns=[column(name="a", prompt="Say more.")])
    second = _apply(conn, runs, fewer, archive_unlisted=True)
    columns = repo_columns.list_columns(conn, first.project_id, include_archived=True)
    assert {c.name: (c.id, c.archived) for c in columns} == {
        "a": (ids["a"], False),
        "b": (ids["b"], True),
    }
    assert [v.version for v in repo_columns.list_versions(conn, ids["a"])] == [1, 2]
    assert not second.existing

    third = _apply(conn, runs, plan(columns=[b, column(name="a", prompt="Say more.")]))
    listed = repo_columns.list_columns(conn, first.project_id)
    assert [(c.name, c.position) for c in listed] == [("b", 0), ("a", 1)]
    assert len(repo_columns.list_versions(conn, ids["a"])) == 2
    assert not third.existing


def test_new_data_is_a_new_dataset_and_old_data_is_found_again(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    old = plan()
    new = plan(data={"records": [{"note": "fourth"}]})
    first = _apply(conn, runs, old)
    second = _apply(conn, runs, new)
    assert second.project_id == first.project_id
    assert second.dataset_id != first.dataset_id and not second.existing
    third = _apply(conn, runs, old)
    assert (third.dataset_id, third.run_id, third.existing) == (first.dataset_id, first.run_id, True)
    current = repo_datasets.current_dataset(conn, first.project_id)
    assert current is not None and current.id == first.dataset_id
    assert len(repo_datasets.list_datasets(conn, first.project_id)) == 2


def test_sample_full_and_stopped_runs(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    sample = plan(run={"models": ["qwen3:8b"], "sample": 2, "priority": 4})
    first = _apply(conn, runs, sample)
    assert runs.calls[-1] == {
        "models": ("qwen3:8b",),
        "sample_rows": 2,
        "priority": 4,
        "start_after": None,
    }
    full = _apply(conn, runs, plan())
    assert full.run_id != first.run_id and runs.calls[-1]["sample_rows"] is None
    # a sample of every row is the full run
    assert _apply(conn, runs, plan(run={"models": ["qwen3:8b"], "sample": 99})).existing
    assert full.run_id is not None
    repo_runs.stop_run(conn, full.run_id)
    assert not _apply(conn, runs, plan()).existing
    assert not _apply(conn, runs, plan(run={"models": ["llama3.2:1b"]})).existing


def test_a_random_sample_is_not_the_plans_sample(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    sample = plan(run={"models": ["qwen3:8b"], "sample": 2})
    first = _apply(conn, runs, sample)
    assert _apply(conn, runs, sample).existing
    # the same size, but its rows were drawn: it is another run
    conn.execute("UPDATE runs SET sample_seed = 1 WHERE id = ?", (first.run_id,))
    second = _apply(conn, runs, sample)
    assert not second.existing and second.run_id != first.run_id


def test_i4_a_plan_cannot_widen_a_projects_machines(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    here = plan(run={"models": ["qwen3:8b"], "machines": "this_computer"})
    first = _apply(conn, runs, here)
    assert _allowed(conn, first) == (fleet["local"],)
    assert _machines_of(conn, first.run_id) == {fleet["local"]}
    used = {m.name: m.eligible for m in first.machines}
    assert used == {"local/local": True, "other/other": False, "stranger/stranger": False}

    # leaving machines out does not widen, and naming another is refused
    again = _apply(conn, runs, plan())
    assert again.existing and _allowed(conn, again) == (fleet["local"],)
    before = _counts(conn)
    with pytest.raises(PlanError) as caught:
        _apply(conn, runs, plan(run={"models": ["qwen3:8b"], "machines": ["other/other"]}))
    assert caught.value.problems[0].pointer == "/run/machines"
    both = {"models": ["qwen3:8b"], "machines": ["other/other", "local/local"]}
    assert _allowed(conn, _apply(conn, runs, plan(run=both))) == (fleet["local"],)
    assert _counts(conn) == before


def test_i4_narrowing_reuses_a_run_that_can_go_on_and_says_so(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    wide = _apply(conn, runs, plan())
    assert _machines_of(conn, wide.run_id) == {fleet["local"], fleet["other"]}
    narrow = _apply(
        conn, runs, plan(run={"models": ["qwen3:8b"], "machines": "this_computer"})
    )
    assert (narrow.run_id, narrow.existing) == (wide.run_id, True)
    assert _allowed(conn, narrow) == (fleet["local"],), "what the engine dispatches by"
    assert "run 1 was started with machines" in narrow.warnings[0]


def test_i4_a_run_with_no_allowed_machine_left_is_not_reused(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    repo_fleet.set_trusted(conn, fleet["local"], False)
    away = _apply(conn, runs, plan())
    assert _machines_of(conn, away.run_id) == {fleet["other"]}
    repo_fleet.set_trusted(conn, fleet["local"], True)
    here = _apply(conn, runs, plan(run={"models": ["qwen3:8b"], "machines": "this_computer"}))
    assert not here.existing
    assert _machines_of(conn, here.run_id) == {fleet["local"]}


def test_i4_an_untrusted_machine_stays_out_and_a_router_is_not_this_computer(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    add_machine(conn, "router", "http://localhost:4000", kind="router", name="faraway")
    applied = _apply(
        conn, runs, plan(run={"models": ["qwen3:8b"], "machines": ["stranger/stranger"]})
    )
    assert _machines_of(conn, applied.run_id) == set()
    here = _apply(
        conn,
        runs,
        plan(name="second", run={"models": ["qwen3:8b"], "machines": "this_computer"}),
    )
    assert _allowed(conn, here) == (fleet["local"],)


def test_unknown_machines_and_no_machine_here(conn: sqlite3.Connection, runs: Runs) -> None:
    for machines, where in ((["a/b"], "/run/machines/0"), ("this_computer", "/run/machines")):
        with pytest.raises(PlanError) as caught:
            _apply(conn, runs, plan(run={"models": ["m"], "machines": machines}))
        assert caught.value.problems[0].pointer == where
    assert _counts(conn)["projects"] == 0


def test_a_failed_run_creation_changes_nothing(conn: sqlite3.Connection) -> None:
    def broken(*_args: Any, **_kwargs: Any) -> str:
        raise RuntimeError("no engine")

    with pytest.raises(RuntimeError):
        apply(plan(), conn, ".", create_run=broken)
    assert _counts(conn) == dict.fromkeys(_counts(conn), 0)


def test_a_bad_plan_changes_nothing(conn: sqlite3.Connection, runs: Runs) -> None:
    with pytest.raises(PlanError):
        _apply(conn, runs, plan(columns=[column(name="note")]))
    assert _counts(conn)["projects"] == 0


def test_a_name_that_means_two_projects_or_an_image_project(
    conn: sqlite3.Connection, runs: Runs
) -> None:
    repo_projects.create(conn, "toy", mode="image")
    with pytest.raises(PlanError, match="image project"):
        _apply(conn, runs, plan())
    repo_projects.create(conn, "toy")
    with pytest.raises(PlanError, match="2 projects"):
        _apply(conn, runs, plan())


def test_preview_shows_the_first_row_and_writes_nothing(
    conn: sqlite3.Connection, fleet: dict[str, str]
) -> None:
    value = plan(
        columns=[
            column(name="kind", type="category", prompt="Kind of {note}?", options=["a", "b"]),
            column(
                name="why",
                prompt="Why is it {kind}?",
                condition={"field": "kind", "op": "==", "value": "a", "send_context": True},
            ),
            column(
                name="skipped",
                condition={"field": "note", "op": "==", "value": "second", "default": "none"},
            ),
        ],
        run={"models": ["qwen3:8b"], "sample": 2},
    )
    before = _counts(conn)
    shown = preview(value, ".", conn)
    assert _counts(conn) == before
    assert (shown.rows, shown.calls, shown.input_columns) == (2, 6, ("note",))
    first, second, third = shown.columns
    assert first.messages is not None
    assert first.messages[1]["content"] == (
        "Record:\n  note: first\n\nTask: Kind of first?\n\nOptions:\n- a\n- b"
    )
    assert second.messages is not None
    assert "Why is it <answer of kind>?" in second.messages[1]["content"]
    assert "Context from 'kind':" in second.messages[1]["content"]
    assert second.note == "only where kind == 'a'"
    assert third.messages is None and "'none'" in third.note
    assert [m.name for m in shown.machines if m.eligible] == ["local/local", "other/other"]
    assert {m.name: m.reason for m in shown.machines}["stranger/stranger"].startswith("not trusted")
    broken = preview(plan(columns=[column(name="note")]), ".", conn)
    assert broken.problems and broken.columns == ()


def test_preview_reports_what_apply_would_refuse(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    _apply(conn, runs, plan(run={"models": ["qwen3:8b"], "machines": "this_computer"}))
    elsewhere = plan(run={"models": ["qwen3:8b"], "machines": ["other/other"]})
    assert [p.pointer for p in preview(elsewhere, ".", conn).problems] == ["/run/machines"]
    repo_projects.create(conn, "toy")
    assert [p.pointer for p in preview(plan(), ".", conn).problems] == ["/name"]
