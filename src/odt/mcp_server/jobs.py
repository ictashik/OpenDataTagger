"""A plan, validated or submitted (PLANSPEC §4), and which files may be used.

``odt plan`` and the MCP tools both come here, and from here to
``odt.planspec``, so neither has rules of its own.
"""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from odt import planspec
from odt.db import repo_columns, repo_projects
from odt.engine import create_run, engine_is_running, open_database, run_summary

#: A plan file larger than this is not a plan.
PLAN_BYTES = 20_000_000
#: Rows named one by one in a result.
_LISTED = 20

ENGINE_RUNNING = "running"
ENGINE_STOPPED = "not running. Start it in a terminal: odt serve (or odt engine)"


class JobError(Exception):
    """A request that cannot be carried out; the message says what to do next."""


def engine_state() -> str:
    return ENGINE_RUNNING if engine_is_running() else ENGINE_STOPPED


@contextlib.contextmanager
def database() -> Iterator[sqlite3.Connection]:
    """A connection of this call's own."""
    conn = open_database()
    try:
        yield conn
    finally:
        conn.close()


# --- the MCP server's folders -------------------------------------------------


@dataclass(frozen=True)
class Place:
    """Where the MCP server was started, and what it may read and write."""

    base: Path
    roots: tuple[Path, ...]
    broad: bool
    """The working folder is the home folder or above it, so it is no boundary:
    only ``ODT_PLAN_ROOTS`` counts, and relative paths are refused."""


def _holds_home(folder: Path) -> bool:
    home = Path.home().resolve()
    try:
        return any(os.path.samefile(part, folder) for part in (home, *home.parents))
    except OSError:
        return home.is_relative_to(folder)


def here(cwd: Path | None = None) -> Place:
    base = (cwd or Path.cwd()).resolve()
    broad = _holds_home(base)
    roots = planspec.plan_roots(base)
    return Place(base, roots[1:] if broad else roots, broad)


def absolute(place: Place, given: str) -> Path:
    """``given`` as an absolute path, links not yet followed."""
    path = Path(given).expanduser()
    if path.is_absolute():
        return path
    if place.broad:
        raise JobError(
            f"{given!r} is relative, and this server was started in your home folder or above"
            " it. Give an absolute path inside a folder listed in ODT_PLAN_ROOTS, or start"
            " opencode in the folder that holds the data."
        )
    return place.base / path


def new_file(place: Place, given: str, suffix: str) -> Path:
    """Where a file may be written: inside the roots, outside the data
    directory, ending in ``suffix``, and not there yet."""
    path = absolute(place, given)
    if path.suffix.lower() != suffix:
        raise JobError(f"the file name must end in {suffix}")
    try:
        parent = path.parent.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise JobError(f"there is no folder {str(path.parent)!r}; name one that exists") from None
    target = parent / path.name
    refused = planspec.path_refusal(target, place.roots)
    if refused:
        raise JobError(
            f"{given!r} may not be written: {refused}. Write it in the working folder, or in"
            " one listed in ODT_PLAN_ROOTS."
        )
    if os.path.lexists(target):
        raise JobError(f"{given!r} already exists and is never overwritten; give another name")
    return target


def read_plan(path: Path) -> Any:
    try:
        with path.open("rb") as handle:
            data = handle.read(PLAN_BYTES + 1)
    except OSError as error:
        raise JobError(f"the plan file cannot be read: {error.strerror}") from None
    if len(data) > PLAN_BYTES:
        raise JobError("the plan file is too large; keep the data in its own file")
    try:
        return json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        where = f" at line {error.lineno}" if isinstance(error, json.JSONDecodeError) else ""
        raise JobError(f"the plan file is not JSON{where}; fix it and try again") from None


def _plan_paths(plan: Any) -> list[str]:
    """The files and folders a plan names, not those its data does."""
    if not isinstance(plan, dict):
        return []
    found: list[Any] = []
    data = plan.get("data")
    if isinstance(data, dict):
        found.append(data.get("file"))
        for source in ("folder", "lines"):
            if isinstance(data.get(source), dict):
                found.append(data[source].get("path"))
    references = plan.get("references")
    if isinstance(references, dict) and isinstance(references.get("files"), list):
        found += references["files"]
    return [path for path in found if isinstance(path, str)]


def mcp_plan(place: Place, plan: Any, path: str | None) -> tuple[Any, Path]:
    """The plan of a tool call and the folder its relative paths start at."""
    if (plan is None) == (path is None):
        raise JobError("give exactly one of `plan` (the plan itself) or `path` (a .json file)")
    if path is None:
        for named in _plan_paths(plan):
            absolute(place, named)  # refused if relative and there is no boundary
        return plan, place.base
    if Path(path).suffix.lower() != ".json":
        raise JobError("a plan file ends in .json")
    file = planspec.checked_file(str(absolute(place, path)), place.base, place.roots)
    return read_plan(file), file.parent


# --- validate and submit ------------------------------------------------------


def _column_json(column: planspec.ColumnPreview) -> dict[str, Any]:
    return {
        "name": column.spec.name,
        "spec": json.loads(repo_columns.encode_spec(column.spec)),
        "messages": None if column.messages is None else [dict(m) for m in column.messages],
        "note": column.note,
    }


def _machines_json(choices: Sequence[planspec.MachineChoice]) -> dict[str, Any]:
    return {
        "used": [choice.name for choice in choices if choice.eligible],
        "excluded": [
            {"name": choice.name, "reason": choice.reason}
            for choice in choices
            if not choice.eligible
        ],
    }


def _need_json(need: planspec.Need) -> dict[str, Any]:
    return {
        "column": need.column,
        "role": need.role,
        "models": list(need.models),
        "machines": [choice.name for choice in need.machines if choice.eligible],
    }


def validate(
    plan: Any, base: Path, roots: Sequence[Path] | None, *, relative_images: bool = True
) -> dict[str, Any]:
    """Every problem of a plan, or what it would do. Changes nothing.
    ``relative_images``: see ``planspec.check``."""
    with database() as conn:
        found = planspec.preview(
            plan, base, conn, roots=roots, relative_images=relative_images
        )
    preview = None
    if found.columns:
        preview = {
            "input_columns": list(found.input_columns),
            "rows": found.rows,
            "calls": found.calls,
            "will_archive": list(found.will_archive),
            "columns": [_column_json(column) for column in found.columns],
            "machines": _machines_json(found.machines),
            "needs": [_need_json(need) for need in found.needs],
            "skipped_files": [asdict(skipped) for skipped in found.skipped_files],
        }
    return {
        "ok": not found.problems,
        "problems": [asdict(problem) for problem in found.problems],
        "preview": preview,
    }


def _create_run(
    conn: sqlite3.Connection,
    project_id: str,
    dataset_id: str,
    *,
    models: tuple[str, ...],
    sample_rows: int | None,
    priority: int,
    start_after: str | None,
) -> str:
    """``planspec.CreateRun``: the engine runs the project's current dataset,
    which ``apply`` has just made ``dataset_id``."""
    created = create_run(
        conn,
        project_id,
        models=models,
        sample_rows=sample_rows,
        priority=priority,
        start_after=start_after,
    )
    assert created.preview.dataset_id == dataset_id
    return created.run_id


def _gold_json(labelled: planspec.AppliedGold) -> dict[str, Any]:
    """Rows, not values: a value of the answer column is the person's data,
    which a result gives only when asked (PLANSPEC §5)."""
    return {
        "column": labelled.column,
        "source": labelled.source,
        "stored": labelled.stored,
        "kept_human": labelled.kept_human,
        "skipped": labelled.skipped,
        "rejected": len(labelled.rejected),
        "rejected_rows": [item.row for item in labelled.rejected[:_LISTED]],
    }


def submit(
    plan: Any,
    base: Path,
    roots: Sequence[Path] | None,
    *,
    force_new_run: bool = False,
    gold_source: str | None = None,
    relative_images: bool = True,
    archive_unlisted: bool = False,
) -> dict[str, Any]:
    """Apply a plan (PLANSPEC §4). Raises ``PlanError`` and changes nothing.
    ``gold_source`` and ``relative_images``: see ``planspec.apply``."""
    with database() as conn:
        applied = planspec.apply(
            plan,
            conn,
            base,
            create_run=_create_run,
            force_new_run=force_new_run,
            roots=roots,
            gold_source=gold_source,
            relative_images=relative_images,
            archive_unlisted=archive_unlisted,
        )
        project = repo_projects.get(conn, applied.project_id)
        run = None if applied.run_id is None else run_summary(conn, applied.run_id)
    assert project is not None
    return {
        "project": {"id": project.id, "name": project.name},
        "run": None
        if run is None
        else {
            "id": run.id,
            "number": run.number,
            "status": run.status,
            "wait_reason": run.wait_reason,
        },
        "existing": applied.existing,
        "archived": list(applied.archived),
        "rows": applied.rows,
        "cells": 0 if run is None else run.counts.total,
        "skipped_files": [asdict(skipped) for skipped in applied.skipped_files],
        "warnings": list(applied.warnings),
        "gold": [_gold_json(labelled) for labelled in applied.gold],
        "references": [asdict(reference) for reference in applied.references],
        "image_files": applied.image_files,
        "machines": _machines_json(applied.machines),
        "engine": engine_state(),
    }
