"""The ``arena`` and ``arena_report`` tools (PLANSPEC §7, DESIGN §21): compare
models on one column, against the gold set.

An arena is made of ordinary runs, so a project's machines bind it as they do
any run (I4). The report only reads (I5).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from odt.config import is_cloud_model
from odt.db import repo_columns, repo_projects, write
from odt.domain.extra import ExtraError, image_of
from odt.domain.quality import calls_of, quality_of
from odt.engine.arena import Contender, create_arena, report
from odt.mcp_server import jobs, reads
from odt.planspec.compiler import THIS_COMPUTER
from odt.planspec.machines import requested_ids

#: Said with every report that scores against an agent's labels.
AGENT_GOLD_NOTE = "agent gold is an agent's labels: agreement with it is not accuracy"


def _column(
    conn: sqlite3.Connection, project: repo_projects.Project, name: str
) -> repo_columns.Column:
    known = repo_columns.list_columns(conn, project.id)
    for column in known:
        if column.name == name:
            return column
    listed = ", ".join(column.name for column in known) or "none yet"
    raise jobs.JobError(f"{project.name!r} has no column {name!r}; its columns are: {listed}")


def _refuse_cloud(
    conn: sqlite3.Connection, project: repo_projects.Project, models: Sequence[str]
) -> None:
    """A project kept on this computer is not sent to Ollama's cloud through a
    model tag (PLANSPEC §5: the rows would leave the computer after all)."""
    if not project.allowed_machines:
        return
    here, _ = requested_ids(conn, THIS_COMPUTER)
    if here is None or not set(project.allowed_machines) <= here:
        return
    tags = list(models)
    for column in repo_columns.list_columns(conn, project.id):
        version = repo_columns.latest_version(conn, column.id)
        if version is not None:  # and the models its settings name
            calls = calls_of(quality_of(version.spec), ())
            tags += [tag for _role, named in calls for tag in named]
            try:  # an arena's column may depend on a checked image column
                image = image_of(version.spec)
            except ExtraError:  # such a run is refused when it is created
                image = None
            if image is not None and image.check is not None:
                tags += image.check.models
    for tag in tags:
        if is_cloud_model(tag):
            raise jobs.JobError(
                f"{tag!r} runs in Ollama's cloud, and this project keeps its rows on this"
                " computer; name a local model"
            )


def start(
    conn: sqlite3.Connection,
    project_ref: str,
    column_name: str,
    models: Sequence[str],
    rows: int | None,
) -> dict[str, Any]:
    """One contender per model; what :func:`show` says, straight after."""
    tags = [model.strip() for model in models if model.strip()]
    if not tags:
        raise jobs.JobError("name at least one model tag")
    with write(conn):
        project = reads.find_project(conn, project_ref)
        column = _column(conn, project, column_name)
        _refuse_cloud(conn, project, tags)
        made = create_arena(
            conn, project.id, column.id, [Contender((tag,)) for tag in tags], rows=rows
        )
    return show(conn, made.arena.id)


def show(conn: sqlite3.Connection, arena_id: str) -> dict[str, Any]:
    """The §21 report, with no host address in it."""
    value = asdict(report(conn, arena_id))
    for contender in value["contenders"]:
        contender["wait_reason"] = reads.scrub(conn, contender["wait_reason"])
    if value["agent_gold"]:
        value["note"] = AGENT_GOLD_NOTE
    return value | {"engine": jobs.engine_state()}
