"""The messages a cell would send, before any run (§11 ``…/preview``).

The engine builds them, from the latest column versions as a run started now
would freeze them. An earlier output the column needs is taken from the newest
run that answered it for this row; if none has, ``‹name›`` stands in and the
reply says so.
"""

from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from odt.api import models
from odt.contracts import RunSnapshot
from odt.db import repo_cells, repo_columns, repo_datasets, repo_projects, repo_runs
from odt.domain import column_dependencies, evaluate_condition
from odt.domain.chunking import lookup_of, pending_block
from odt.domain.extra import ExtraError, images_waited_for
from odt.domain.quality import first_call_additions
from odt.engine.runs import build_prompt


def _answers(
    conn: sqlite3.Connection, project_id: str, dataset_id: str, row_idx: int
) -> dict[str, repo_cells.RowCell]:
    """column_id → the newest answered cell of this row."""
    found: dict[str, repo_cells.RowCell] = {}
    for run in reversed(repo_runs.list_runs(conn, project_id)):
        if run.dataset_id != dataset_id:
            continue
        for cell in repo_cells.row_cells(conn, run.id, row_idx):
            if cell.status in ("done", "skipped") or cell.review == "edit":
                found.setdefault(cell.column_id, cell)
    return found


def preview_cell(
    conn: sqlite3.Connection, project: repo_projects.Project, column_id: str, row_idx: int
) -> models.PreviewOut:
    dataset = repo_datasets.current_dataset(conn, project.id)
    if dataset is None:
        raise HTTPException(422, "the project has no data yet")
    if row_idx >= dataset.row_count:
        raise HTTPException(404, "no such row")
    row = repo_datasets.get_rows(conn, dataset.id, row_idx, 1)[0][1]
    columns = []
    for column in repo_columns.list_columns(conn, project.id):
        version = repo_columns.latest_version(conn, column.id)
        if version is not None:
            columns.append((column.id, version.id, version.spec))
    position = next((i for i, entry in enumerate(columns) if entry[0] == column_id), None)
    if position is None:
        raise HTTPException(404, "the project has no such column")
    spec = columns[position][2]
    needed = column_dependencies(
        spec.context,
        project.context_columns,
        dataset.columns,
        [other.name for _, _, other in columns[:position]],
        spec.condition.field if spec.condition else "",
        images_waited_for(spec),
    )

    outputs = _answers(conn, project.id, dataset.id, row_idx)
    values = dict(row)
    missing: list[str] = []
    for found, _, other in columns[:position]:
        if found in outputs:
            values[other.name] = outputs[found].effective_value or ""
        elif other.name in needed:
            missing.append(other.name)
            outputs[found] = repo_cells.RowCell(found, "done", f"‹{other.name}›", None, None)
    additions = first_call_additions(spec)
    try:
        wanted = lookup_of(spec)
    except ExtraError:  # an unsaved draft being previewed
        wanted = None
    if wanted is not None:
        additions["before_task"] = (pending_block(wanted.top_k),)
    prompt = build_prompt(
        RunSnapshot(tuple(columns), project.context_columns, (), ()),
        position,
        dataset.columns,
        row,
        outputs,
        **additions,
    )
    would_skip = None
    if spec.condition is None:
        would_skip = False
    elif spec.condition.field.strip() not in missing:
        would_skip = not evaluate_condition(spec.condition, values)
    return models.PreviewOut.model_validate(
        {
            "messages": list(prompt.messages),
            "schema": prompt.schema,
            "missing": missing,
            "would_skip": would_skip,
        }
    )
