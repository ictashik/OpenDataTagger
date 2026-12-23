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
from odt.domain.quality import (
    Verify,
    calls_of,
    first_call_additions,
    item_limit,
    max_calls,
    quality_of,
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
class Need:
    """One model a column with quality settings needs, and which machines would
    answer with it."""

    column: str
    role: str
    models: tuple[str, ...]
    machines: tuple[MachineChoice, ...]


@dataclass(frozen=True)
class Preview:
    problems: tuple[Problem, ...]
    input_columns: tuple[str, ...] = ()
    columns: tuple[ColumnPreview, ...] = ()
    rows: int = 0  # rows the run would cover
    calls: int = 0
    """At most: rows × the calls of every column, tries again not counted. A list
    verified item by item with no ``maxItems`` counts one item; its column's note
    says so."""
    machines: tuple[MachineChoice, ...] = ()  # empty without a database
    skipped_files: tuple[SkippedFile, ...] = ()
    needs: tuple[Need, ...] = ()
    """Empty without a database, a run or any quality setting."""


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
            additions = first_call_additions(spec)
            messages = build_messages(
                spec, record, context, earlier, after_task=additions.get("after_task", ())
            )
        schema = build_schema(spec, first_call_additions(spec).get("extra"))
        mode = quality_of(spec)
        if isinstance(mode, Verify) and mode.items and item_limit(spec) is None:
            unbounded = "one check for each item of the answer: the calls can be more than counted"
            note = f"{note}; {unbounded}" if note else unbounded
        previews.append(ColumnPreview(spec, schema, messages, note))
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


def _needs(conn: sqlite3.Connection, compiled: Compiled) -> tuple[Need, ...]:
    """Who would give each answer of a plan with quality settings."""
    run = compiled.run
    modes = [quality_of(spec) for spec in compiled.columns]
    if run is None or not any(modes):
        return ()
    requested, unknown = requested_ids(conn, run.machines)
    if unknown:
        return ()
    try:
        project = find_project(conn, compiled)
    except PlanError:
        return ()
    allowed = project.allowed_machines if project else None
    return tuple(
        Need(
            spec.name,
            role,
            models,
            tuple(machine_choices(conn, models=models, allowed=allowed, requested=requested)),
        )
        for spec, mode in zip(compiled.columns, modes, strict=True)
        for role, models in calls_of(mode, run.models)
    )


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
    needs: tuple[Need, ...] = ()
    if conn is not None:
        machines, problems = _machines(conn, compiled)
        needs = _needs(conn, compiled)
    return Preview(
        problems=tuple(problems),
        input_columns=table.columns,
        columns=_columns(compiled, table.columns, table.rows[0]),
        rows=rows,
        calls=rows * sum(max_calls(quality_of(spec), spec) for spec in compiled.columns),
        machines=tuple(machines),
        skipped_files=loaded.skipped,
        needs=needs,
    )


def capabilities() -> dict[str, Any]:
    """What this build's PlanSpec supports."""
    return {
        "planspec": SCHEMA["properties"]["planspec"]["const"],
        "types": list(SCHEMA["$defs"]["column"]["properties"]["type"]["enum"]),
        "sources": [rule["required"][0] for rule in SCHEMA["$defs"]["data"]["oneOf"]],
        "quality": True,
        "references": False,
        "images": False,
        "schedule": False,
    }
