"""``preview``: what a plan would do, without doing it; and ``capabilities``."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from odt.contracts import ColumnSpec
from odt.domain import (
    ConditionContext,
    build_messages,
    build_schema,
    evaluate_condition,
    render_prompt,
    resolve_context,
)
from odt.planspec.checks import check
from odt.planspec.compiler import Compiled
from odt.planspec.data import SkippedFile
from odt.planspec.machines import MachineChoice, machine_choices, narrow, requested_ids
from odt.planspec.problems import PlanError, Problem
from odt.planspec.schema import SCHEMA
from odt.planspec.submit import NOTHING_ALLOWED, find_project


@dataclass(frozen=True)
class ColumnPreview:
    """``messages`` are those of the first row; where they quote an earlier
    output, ``<answer of name>`` stands for what is not yet generated. None when
    the first row does not meet the condition. ``note`` says which."""

    spec: ColumnSpec
    schema: dict[str, Any]
    messages: tuple[dict[str, str], ...] | None
    note: str = ""


@dataclass(frozen=True)
class Preview:
    problems: tuple[Problem, ...]
    input_columns: tuple[str, ...] = ()
    columns: tuple[ColumnPreview, ...] = ()
    rows: int = 0  # rows the run would cover
    calls: int = 0  # at most: rows × columns
    machines: tuple[MachineChoice, ...] = ()  # empty without a database
    skipped_files: tuple[SkippedFile, ...] = ()


def _columns(
    compiled: Compiled, inputs: Sequence[str], row: dict[str, str]
) -> tuple[ColumnPreview, ...]:
    values = dict(row)
    prompts: dict[str, str] = {}
    outputs: list[str] = []
    previews = []
    for spec in compiled.columns:
        names = resolve_context(spec.context, compiled.context_columns, inputs, outputs)
        context = {name: values[name] for name in names}
        prompts[spec.name] = render_prompt(spec.prompt, context)
        record = [(name, values[name]) for name in (*inputs, *outputs)]
        condition = spec.condition
        messages: tuple[dict[str, str], ...] | None = None
        note = ""
        if condition is not None and condition.field in inputs:
            if not evaluate_condition(condition, values):
                note = f"the first row does not meet the condition: it gets {condition.default!r}"
        elif condition is not None:
            compared = "" if condition.op.startswith("is_") else f" {condition.value!r}"
            note = f"only where {condition.field} {condition.op}{compared}"
        if not note.startswith("the first row"):
            earlier = None
            if condition is not None and condition.send_context and condition.field in outputs:
                earlier = ConditionContext(
                    column=condition.field,
                    prompt=prompts[condition.field],
                    answer=values[condition.field],
                    explanation=f"<explanation of {condition.field}>",
                )
            messages = build_messages(spec, record, context, earlier)
        previews.append(ColumnPreview(spec, build_schema(spec), messages, note))
        outputs.append(spec.name)
        values[spec.name] = f"<answer of {spec.name}>"
    return tuple(previews)


def _machines(
    conn: sqlite3.Connection, compiled: Compiled
) -> tuple[list[MachineChoice], list[Problem]]:
    """Which machines would take the work, and what ``apply`` would refuse."""
    problems: list[Problem] = []
    allowed: tuple[str, ...] | None = None
    try:
        project = find_project(conn, compiled)
        allowed = project.allowed_machines if project else None
    except PlanError as error:
        problems.extend(error.problems)
    if compiled.run is None:
        return [], problems
    requested, unknown = requested_ids(conn, compiled.run.machines)
    problems.extend(unknown)
    if requested is not None and not unknown and not narrow(allowed, requested):
        problems.append(NOTHING_ALLOWED)
    choices = machine_choices(
        conn, models=compiled.run.models, allowed=allowed, requested=requested
    )
    return choices, problems


def preview(
    plan: Any,
    base_dir: str | os.PathLike[str],
    conn: sqlite3.Connection | None = None,
    *,
    roots: Sequence[Path] | None = None,
) -> Preview:
    """Validate ``plan`` and show what it compiles to. With ``conn``, also which
    machines would take the work; nothing is written."""
    checked = check(plan, base_dir, roots=roots)
    compiled, loaded = checked.compiled, checked.loaded
    problems = list(checked.problems)
    if compiled is None or loaded is None or problems:
        return Preview(tuple(problems))
    table = loaded.table
    rows = len(table.rows)
    if compiled.run is not None:
        rows = min(rows, compiled.run.sample or rows)
    machines: list[MachineChoice] = []
    if conn is not None:
        machines, problems = _machines(conn, compiled)
    return Preview(
        problems=tuple(problems),
        input_columns=table.columns,
        columns=_columns(compiled, table.columns, table.rows[0]),
        rows=rows,
        calls=rows * len(compiled.columns),
        machines=tuple(machines),
        skipped_files=loaded.skipped,
    )


def capabilities() -> dict[str, Any]:
    """What this build's PlanSpec supports."""
    return {
        "planspec": SCHEMA["properties"]["planspec"]["const"],
        "types": list(SCHEMA["$defs"]["column"]["properties"]["type"]["enum"]),
        "sources": [rule["required"][0] for rule in SCHEMA["$defs"]["data"]["oneOf"]],
        "quality": False,
        "references": False,
        "images": False,
        "schedule": False,
    }
