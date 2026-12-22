"""The messages a cell would send, before any run (§11 ``…/preview``).

The columns are the latest versions, as a run started now would freeze them.
An earlier output the column needs is taken from the newest run that answered it
for this row; if none has, ``‹name›`` stands in and the reply says so.
"""

from __future__ import annotations

import sqlite3

from fastapi import HTTPException

from odt.api import models
from odt.db import repo_cells, repo_columns, repo_datasets, repo_projects, repo_runs
from odt.domain import (
    ConditionContext,
    build_messages,
    build_schema,
    column_dependencies,
    evaluate_condition,
    render_prompt,
    resolve_context,
)


def _answers(
    conn: sqlite3.Connection, project_id: str, dataset_id: str, row_idx: int
) -> dict[str, repo_cells.CellView]:
    """column_id → the newest answered cell of this row."""
    found: dict[str, repo_cells.CellView] = {}
    for run in reversed(repo_runs.list_runs(conn, project_id)):
        if run.dataset_id != dataset_id:
            continue
        for view in repo_cells.cells_by_row_range(conn, run.id, row_idx, row_idx):
            edited = view.review is not None and view.review.action == "edit"
            if view.status in ("done", "skipped") or edited:
                found.setdefault(view.column_id, view)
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
            columns.append((column.id, version.spec))
    position = next((i for i, (found, _) in enumerate(columns) if found == column_id), None)
    if position is None:
        raise HTTPException(404, "the project has no such column")
    spec = columns[position][1]
    earlier = columns[:position]
    needed = column_dependencies(
        spec.context,
        project.context_columns,
        dataset.columns,
        [other.name for _, other in earlier],
        spec.condition.field if spec.condition else "",
    )

    answers = _answers(conn, project.id, dataset.id, row_idx)
    record = [(name, row.get(name, "")) for name in dataset.columns]
    missing: list[str] = []
    for found, other in earlier:
        view = answers.get(found)
        if view is not None:
            record.append((other.name, view.effective_value or ""))
        elif other.name in needed:
            missing.append(other.name)
            record.append((other.name, f"‹{other.name}›"))
    values = dict(record)

    def context_of(index: int) -> dict[str, str]:
        names = resolve_context(
            columns[index][1].context,
            project.context_columns,
            dataset.columns,
            [other.name for _, other in columns[:index]],
        )
        return {name: values[name] for name in names if name in values}

    condition_context = None
    condition = spec.condition
    if condition is not None and condition.send_context:
        for index, (found, other) in enumerate(earlier):
            view = answers.get(found)
            if other.name != condition.field.strip() or view is None or view.status != "done":
                continue
            action = view.review.action if view.review else None
            if action != "reject":
                condition_context = ConditionContext(
                    column=other.name,
                    prompt=render_prompt(other.prompt, context_of(index)),
                    answer=view.effective_value or "",
                    explanation="" if action == "edit" else view.explanation or "",
                )
    would_skip = None
    if condition is None:
        would_skip = False
    elif condition.field.strip() not in missing:
        would_skip = not evaluate_condition(condition, values)
    return models.PreviewOut.model_validate(
        {
            "messages": list(build_messages(spec, record, context_of(position), condition_context)),
            "schema": build_schema(spec),
            "missing": missing,
            "would_skip": would_skip,
        }
    )
