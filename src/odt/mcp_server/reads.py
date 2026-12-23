"""What the agent may look at. Nothing here changes anything, and no result
holds a host address, a token or the data directory's path (DESIGN §18)."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any
from urllib.parse import urlsplit

from odt.contracts import AnswerType, ColumnSpec
from odt.db import (
    repo_cells,
    repo_columns,
    repo_counts,
    repo_datasets,
    repo_fleet,
    repo_projects,
    repo_runs,
)
from odt.domain.extra import is_image
from odt.engine import default_data_dir, run_summary
from odt.mcp_server.jobs import JobError
from odt.planspec.compiler import UNSURE

#: Texts longer than this are cut, and say so.
TEXT_LIMIT = 2000
#: How many values of a column the summary lists, and how long each may be.
TOP_VALUES = 30
VALUE_LIMIT = 200

FILTERS = ("all", "failed", "blocked", "flagged", "unsure")

_ADDRESS = re.compile(
    r"\b[a-z][a-z0-9+.-]*://[^\s'\"<>]+|\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b", re.IGNORECASE
)


def cut(text: str | None, limit: int = TEXT_LIMIT) -> str | None:
    if text is None or len(text) <= limit:
        return text
    return f"{text[:limit]}… [cut: {len(text)} characters]"


def scrub(conn: sqlite3.Connection, text: str | None) -> str | None:
    """An error or a reason without anything that says where a host is."""
    if text is None:
        return None
    text = _ADDRESS.sub("<address>", text)
    for host in repo_fleet.list_hosts(conn):
        name = urlsplit(host.base_url).hostname
        if name and name != "localhost":
            text = re.sub(rf"(?<![\w.-]){re.escape(name)}(?::\d+)?(?![\w-])", "<address>", text)
    return text.replace(str(default_data_dir()), "<data directory>")


def find_project(conn: sqlite3.Connection, ref: str) -> repo_projects.Project:
    """A project by id or name."""
    found = repo_projects.get(conn, ref)
    if found is not None:
        return found
    named = [p for p in repo_projects.list_projects(conn) if p.name == ref]
    if len(named) != 1:
        raise JobError(f"there is no one project {ref!r}; call `projects` and use an id")
    return named[0]


def find_run(conn: sqlite3.Connection, run_id: str) -> repo_runs.Run:
    found = repo_runs.get_run(conn, run_id)
    if found is None:
        raise JobError(f"there is no run with id {run_id!r}; call `runs` for the ids")
    return found


def models(conn: sqlite3.Connection) -> dict[str, Any]:
    hosts = []
    for host in repo_fleet.list_hosts(conn):
        machines = [
            {
                "name": machine.name,
                "name_in_plan": f"{host.name}/{machine.name}",
                "trusted": machine.trusted,
                "drained": machine.drained,
                "healthy": machine.healthy,
                "models": list(machine.models),
                "slots": machine.slots,
                "seen_at": machine.seen_at,
            }
            for machine in repo_fleet.list_machines(conn, host.id)
        ]
        hosts.append(
            {"name": host.name, "kind": host.kind, "enabled": host.enabled, "machines": machines}
        )
    return {"hosts": hosts}


def projects(conn: sqlite3.Connection) -> dict[str, Any]:
    found = []
    for project in repo_projects.list_projects(conn):
        dataset = repo_datasets.current_dataset(conn, project.id)
        found.append(
            {
                "id": project.id,
                "name": project.name,
                "rows": dataset.row_count if dataset else 0,
                "columns": [c.name for c in repo_columns.list_columns(conn, project.id)],
                "runs": len(repo_runs.list_runs(conn, project.id)),
            }
        )
    return {"projects": found}


def runs(conn: sqlite3.Connection, project: str | None) -> dict[str, Any]:
    chosen = repo_projects.list_projects(conn) if project is None else [find_project(conn, project)]
    found = []
    for item in chosen:
        for run in repo_runs.list_runs(conn, item.id):
            counts = repo_cells.status_counts(conn, run.id)
            found.append(
                {
                    "id": run.id,
                    "project": item.name,
                    "number": run.number,
                    "status": run.status,
                    "models": list(run.snapshot.models),
                    "sample": run.sample_rows,
                    "cells": sum(counts.values()),
                    "done": counts.get("done", 0) + counts.get("skipped", 0),
                    "failed": counts.get("failed", 0),
                }
            )
    return {"runs": found}


def status(conn: sqlite3.Connection, run_id: str) -> dict[str, Any]:
    """The §11 RunSummary."""
    find_run(conn, run_id)
    value = asdict(run_summary(conn, run_id))
    value["wait_reason"] = scrub(conn, value["wait_reason"])
    value["machines"] = list(value["machines"])
    value["cut_off"] = list(value["cut_off"])
    return value


def _labels(spec: ColumnSpec) -> list[str]:
    """The options of a ``labels`` column, [] for any other."""
    schema = spec.json_schema or {}
    items = schema.get("items")
    if schema.get("type") == "array" and isinstance(items, dict) and schema.get("uniqueItems"):
        return [str(value) for value in items.get("enum", [])]
    return []


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def summary(conn: sqlite3.Connection, run_id: str) -> dict[str, Any]:
    """PLANSPEC §6: what each column holds."""
    run = find_run(conn, run_id)
    groups: dict[str, list[repo_counts.ValueGroup]] = {}
    for group in repo_counts.value_groups(conn, run_id):
        groups.setdefault(group.column_id, []).append(group)
    blocked_ids = repo_cells.blocked_pending_cell_ids(conn, run_id)
    blocked: dict[str, int] = {}
    for cell_id, column_id in repo_counts.pending_cells(conn, run_id):
        if cell_id in blocked_ids:
            blocked[column_id] = blocked.get(column_id, 0) + 1

    columns = []
    for column_id, _version, spec in run.snapshot.columns:
        labels = _labels(spec)
        values: dict[str, int] = {}
        by_status: dict[str, int] = {}
        numbers: list[tuple[float, int]] = []
        answered = unsure = 0
        for group in groups.get(column_id, []):
            if not (group.status == "failed" and group.edited):  # a person answered it
                by_status[group.status] = by_status.get(group.status, 0) + group.count
            if group.value is None:
                continue
            answered += group.count
            if is_image(spec):  # a file per cell: counting the names says nothing
                continue
            found = [group.value]
            if labels:
                try:
                    found = [str(item) for item in json.loads(group.value)]
                except (ValueError, TypeError):
                    pass
            for value in found:
                values[value] = values.get(value, 0) + group.count
            if UNSURE in found and (UNSURE in spec.options or UNSURE in labels):
                unsure += group.count
            number = _number(group.value) if spec.type is AnswerType.NUMBER else None
            if number is not None:
                numbers.append((number, group.count))
        top = sorted(values.items(), key=lambda item: (-item[1], item[0]))[:TOP_VALUES]
        column: dict[str, Any] = {
            "name": spec.name,
            "type": "labels" if labels else "image" if is_image(spec) else str(spec.type),
            "answered": answered,
            "distinct_values": len(values),
            "values": [{"value": cut(value, VALUE_LIMIT), "count": count} for value, count in top],
            "failed": by_status.get("failed", 0),
            "blocked": blocked.get(column_id, 0),
            "skipped": by_status.get("skipped", 0),
            "unsure": unsure,
            "pending": by_status.get("pending", 0)
            - blocked.get(column_id, 0)
            + by_status.get("leased", 0),
            "cancelled": by_status.get("cancelled", 0),
        }
        if numbers:
            count = sum(times for _, times in numbers)
            column |= {
                "min": min(value for value, _ in numbers),
                "mean": sum(value * times for value, times in numbers) / count,
                "max": max(value for value, _ in numbers),
            }
        columns.append(column)
    return {"run": run.id, "status": run.status, "columns": columns}


def results(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    row_filter: str,
    offset: int,
    limit: int,
    columns: Sequence[str] | None,
    include_inputs: bool,
) -> dict[str, Any]:
    """One page of rows. ``row`` counts from 1, as the data's rows do."""
    run = find_run(conn, run_id)
    names = {column_id: spec.name for column_id, _v, spec in run.snapshot.columns}
    unknown = set(columns or ()) - set(names.values())
    if unknown:
        raise JobError(
            f"there is no column {', '.join(sorted(unknown))}; the columns are"
            f" {', '.join(names.values())}"
        )
    if row_filter == "unsure":
        specs = run.snapshot.columns
        total, indices = repo_counts.rows_answering(
            conn,
            run_id,
            UNSURE,
            single=[cid for cid, _v, spec in specs if UNSURE in spec.options],
            listed=[cid for cid, _v, spec in specs if UNSURE in _labels(spec)],
            offset=offset,
            limit=limit,
        )
    else:
        total, indices = repo_cells.row_indices(conn, run_id, row_filter, offset, limit)

    page = []
    for index in indices:
        outputs: dict[str, Any] = {}
        for cell in repo_cells.cells_by_row_range(conn, run_id, index, index):
            name = names[cell.column_id]
            if columns and name not in columns:
                continue
            output = {
                "value": cut(cell.effective_value),
                "explanation": cut(cell.explanation),
                "status": "blocked" if cell.blocked else cell.status,
                "flag": cell.flag,
            }
            if cell.status == "failed":
                output["error"] = cut(scrub(conn, cell.error))
            if cell.review is not None:
                output["review"] = cell.review.action
            outputs[name] = output
        row: dict[str, Any] = {"row": index + 1, "outputs": outputs}
        if include_inputs:
            [(_, data)] = repo_datasets.get_rows(conn, run.dataset_id, offset=index, limit=1)
            row["inputs"] = {key: cut(value) for key, value in data.items()}
        page.append(row)
    return {"run": run.id, "total": total, "offset": offset, "rows": page}
