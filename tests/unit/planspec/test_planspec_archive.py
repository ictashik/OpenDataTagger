"""Columns a plan does not list are archived only when the submission says so (PLANSPEC §4),
and it is said by name: ``preview`` before, ``apply`` after (issue #94)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from planspec_helpers import Runs, column, plan

from odt.db import repo_columns
from odt.planspec import PlanError, apply, preview


def _active(conn: sqlite3.Connection, project_id: str) -> list[str]:
    return [c.name for c in repo_columns.list_columns(conn, project_id)]


def _refusal(conn: sqlite3.Connection, submitted: dict[str, Any], runs: Runs | None = None) -> str:
    """What ``apply`` says when it may not archive: one problem, at ``/columns``."""
    with pytest.raises(PlanError) as refused:
        apply(submitted, conn, Path("."), create_run=runs)
    [problem] = refused.value.problems
    assert problem.pointer == "/columns"
    assert "--archive-unlisted" in problem.fix
    return problem.message


def test_preview_and_apply_name_the_columns_the_plan_leaves_out(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    a, b, c = column(name="a"), column(name="b"), column(name="c")
    new = preview(plan(columns=[a]), ".", conn)
    assert new.will_archive == ()  # there is no project yet
    first = apply(plan(columns=[c, a, b]), conn, Path("."), create_run=runs)
    assert first.archived == ()

    only_a = plan(columns=[a])
    assert preview(only_a, ".", conn).will_archive == ("c", "b")  # in the project's order
    assert _active(conn, first.project_id) == ["c", "a", "b"]  # a preview changes nothing
    assert "'c', 'b'" in _refusal(conn, only_a, runs)
    assert _active(conn, first.project_id) == ["c", "a", "b"]  # a refusal changes nothing
    applied = apply(only_a, conn, Path("."), create_run=runs, archive_unlisted=True)
    assert applied.archived == ("c", "b")
    assert _active(conn, first.project_id) == ["a"]

    assert preview(only_a, ".", conn).will_archive == ()
    assert apply(only_a, conn, Path("."), create_run=runs).archived == ()


def test_a_persons_column_is_named_even_when_an_old_run_is_returned(
    conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    first = apply(plan(), conn, Path("."), create_run=runs)
    [kind] = repo_columns.list_columns(conn, first.project_id)
    version = repo_columns.latest_version(conn, kind.id)
    assert version is not None
    mine = replace(version.spec, name="mine")
    repo_columns.create_column(conn, first.project_id, "mine", 1, mine)

    assert "'mine'" in _refusal(conn, plan(), runs)
    again = apply(plan(), conn, Path("."), create_run=runs, archive_unlisted=True)

    assert (again.run_id, again.existing) == (first.run_id, True)
    assert again.archived == ("mine",)


def test_a_plan_without_a_run_names_them_too(conn: sqlite3.Connection) -> None:
    apply(plan(columns=[column(name="a"), column(name="b")], run=None), conn, Path("."))
    renamed = plan(columns=[column(name="a"), column(name="B")], run=None)

    assert preview(renamed, ".", conn).will_archive == ("b",)
    assert "'b'" in _refusal(conn, renamed)
    assert apply(renamed, conn, Path("."), archive_unlisted=True).archived == ("b",)
    # without a database, a preview cannot know
    assert preview(renamed, ".").will_archive == ()
