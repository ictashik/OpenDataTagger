"""``preview``: what a plan would do, without doing it; and ``capabilities``."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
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
from odt.domain.chunking import lookup_of, pending_block
from odt.domain.extra import ImageSettings, image_inputs_of, image_of, is_image
from odt.domain.quality import (
    Verify,
    calls_of,
    first_call_additions,
    item_limit,
    max_calls,
    quality_of,
)
from odt.engine.runs import CHAT, IMAGE
from odt.planspec.assets import (
    ReferenceData,
    attached_files,
    embedding_model,
    project_reference_problems,
)
from odt.planspec.checks import check
from odt.planspec.compiler import Compiled
from odt.planspec.data import SkippedFile
from odt.planspec.machines import (
    VECTORS,
    MachineChoice,
    judging_moment,
    machine_choices,
    narrow,
    requested_ids,
    unserved,
    wanted_models,
)
from odt.planspec.problems import PlanError, Problem
from odt.planspec.schema import SCHEMA
from odt.planspec.submit import NOTHING_ALLOWED, find_project, would_archive

#: Stands for the name an imported image file gets, which is its project's.
_IMPORTED = "<a copy of the image file>"


@dataclass(frozen=True)
class ColumnPreview:
    """``messages`` are those of the first row; where they quote an earlier
    output, ``<answer of name>`` stands for what is not yet generated. None when
    the first row does not meet the condition. ``note`` says so, and what else
    the messages do not show."""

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
    """At most: rows × the calls of every column, tries again not counted, nor
    the request for vectors before a lookup. A list verified item by item with no
    ``maxItems`` counts one item; its column's note says so."""
    machines: tuple[MachineChoice, ...] = ()  # empty without a database
    will_archive: tuple[str, ...] = ()
    """The project's columns the plan does not list, which ``apply`` would
    archive. Empty without a database."""
    skipped_files: tuple[SkippedFile, ...] = ()
    needs: tuple[Need, ...] = ()
    """Empty without a database or a run, and when every column takes one call
    of ``run.models``."""


def _image_note(image: ImageSettings, context: dict[str, str]) -> str:
    said = f"an image: this prompt is sent alone to the image model {image.model!r}"
    if image.check is None:
        return said
    asked = render_prompt(image.check.prompt, context)
    return (
        f"{said}; {' or '.join(image.check.models)} is then asked {asked!r} about each picture,"
        f" for at most {image.check.max_attempts} generations"
    )


def _columns(
    compiled: Compiled, inputs: Sequence[str], row: dict[str, str]
) -> tuple[ColumnPreview, ...]:
    values = dict(row)
    for name in compiled.data_images:  # the row will hold the copy's name
        if values.get(name, "").strip():
            values[name] = _IMPORTED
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
        notes: list[str] = []
        skipped = False
        if condition is not None and condition.field in inputs:
            if not evaluate_condition(condition, values):
                skipped = True
                notes.append(f"the first row does not meet the condition: it gets {condition.default!r}")
        elif condition is not None:
            compared = "" if condition.op.startswith("is_") else f" {condition.value!r}"
            notes.append(f"only where {condition.field} {condition.op}{compared}")
        image = image_of(spec) if is_image(spec) else None
        lookup = lookup_of(spec)
        if image is not None:
            schema: dict[str, Any] = {}
            notes.append(_image_note(image, context))
            if not skipped:  # the prompt is all an image server gets
                messages = ({"role": "user", "content": prompts[spec.name]},)
        else:
            additions = first_call_additions(spec)
            shown = spec
            if lookup is not None and lookup.options_from is not None:
                found = f"<{lookup.options_from} of a passage found>"
                shown = replace(spec, options=(found,))
            schema = build_schema(shown, additions.get("extra"))
            mode = quality_of(spec)
            if isinstance(mode, Verify) and mode.items and item_limit(spec) is None:
                notes.append(
                    "one check for each item of the answer: the calls can be more than counted"
                )
            sent = image_inputs_of(spec)
            if sent:
                pictures = ", ".join(map(repr, sent))
                notes.append(
                    f"sends the image of {pictures} with every call; the model must be able to see"
                )
            if not skipped:
                earlier = None
                if condition is not None and condition.send_context and condition.field in outputs:
                    earlier = ConditionContext(
                        column=condition.field,
                        prompt=prompts[condition.field],
                        answer=values[condition.field],
                        explanation=f"<explanation of {condition.field}>",
                    )
                before = () if lookup is None else (pending_block(lookup.top_k),)
                messages = build_messages(
                    spec,
                    record,
                    context,
                    earlier,
                    before_task=before,
                    after_task=additions.get("after_task", ()),
                )
        previews.append(ColumnPreview(spec, schema, messages, "; ".join(notes)))
        outputs.append(spec.name)
        values[spec.name] = f"<answer of {spec.name}>"
    return tuple(previews)


def _most_calls(spec: ColumnSpec) -> int:
    """The most calls one cell takes, tries again not counted."""
    image = image_of(spec) if is_image(spec) else None
    if image is None:
        return max_calls(quality_of(spec), spec)
    if image.check is None:
        return 1
    # every attempt is a generation, and each of its pictures may be checked
    return image.check.max_attempts * (1 + image.num_images)


def _machines(
    conn: sqlite3.Connection,
    compiled: Compiled,
    references: Sequence[ReferenceData],
    moment: datetime | None,
) -> tuple[list[MachineChoice], list[Problem]]:
    """Which machines would take the work, and what ``apply`` would refuse."""
    problems: list[Problem] = []
    project = None
    try:
        project = find_project(conn, compiled)
    except PlanError as error:
        problems.extend(error.problems)
    allowed = project.allowed_machines if project else None
    problems.extend(project_reference_problems(conn, project, compiled, references))
    if compiled.run is None:
        return [], problems
    requested, unknown = requested_ids(conn, compiled.run.machines)
    problems.extend(unknown)
    if requested is not None and not unknown:
        if not narrow(allowed, requested):
            problems.append(NOTHING_ALLOWED)
        else:
            problems.extend(unserved(conn, compiled, requested, allowed))
    vectors = embedding_model(compiled, attached_files(conn, project))
    choices = machine_choices(
        conn,
        **wanted_models(compiled, vectors),
        allowed=allowed,
        requested=requested,
        moment=moment,
    )
    return choices, problems


def _needs(
    conn: sqlite3.Connection, compiled: Compiled, moment: datetime | None
) -> tuple[Need, ...]:
    """Who would give each answer of a plan whose columns take more than one
    call of ``run.models``."""
    run = compiled.run
    if run is None:
        return ()
    modes = [quality_of(spec) for spec in compiled.columns]
    images = [image_of(spec) if is_image(spec) else None for spec in compiled.columns]
    lookups = [lookup_of(spec) for spec in compiled.columns]
    if not any(modes) and not any(images) and not any(lookups):
        return ()
    requested, unknown = requested_ids(conn, run.machines)
    if unknown:
        return ()
    try:
        project = find_project(conn, compiled)
    except PlanError:
        return ()
    allowed = project.allowed_machines if project else None
    vectors = embedding_model(compiled, attached_files(conn, project))

    def need(column: str, role: str, models: tuple[str, ...], kind: str) -> Need:
        choices = machine_choices(
            conn,
            models=models if kind == CHAT else (),
            image_models=models if kind == IMAGE else (),
            vector_models=models if kind == VECTORS else (),
            allowed=allowed,
            requested=requested,
            moment=moment,
        )
        return Need(column, role, models, tuple(choices))

    found: list[Need] = []
    for spec, mode, image, lookup in zip(compiled.columns, modes, images, lookups, strict=True):
        if image is None:
            found += [
                need(spec.name, role, models, CHAT) for role, models in calls_of(mode, run.models)
            ]
        else:
            found.append(need(spec.name, "answer", (image.model,), IMAGE))
            if image.check is not None:
                found.append(need(spec.name, "verdict", image.check.models, CHAT))
        if lookup is not None and vectors is not None:
            found.append(need(spec.name, "embedding", (vectors,), VECTORS))
    return tuple(found)


def preview(
    plan: Any,
    base_dir: str | os.PathLike[str],
    conn: sqlite3.Connection | None = None,
    *,
    roots: Sequence[Path] | None = None,
    relative_images: bool = True,
) -> Preview:
    """Validate ``plan`` and show what it compiles to. With ``conn``, also which
    machines would take the work; nothing is written."""
    checked = check(plan, base_dir, roots=roots, relative_images=relative_images)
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
        moment = judging_moment(compiled.run.start_after if compiled.run else None)
        machines, problems = _machines(conn, compiled, checked.references, moment)
        needs = _needs(conn, compiled, moment)
    return Preview(
        problems=tuple(problems),
        input_columns=table.columns,
        will_archive=() if conn is None else would_archive(conn, compiled),
        columns=_columns(compiled, table.columns, table.rows[0]),
        rows=rows,
        calls=rows * sum(_most_calls(spec) for spec in compiled.columns),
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
        "references": True,
        "images": True,
        "schedule": True,
        "keys": [
            "columns[].quality",
            "references",
            "columns[].retrieval",
            "columns[].image",
            "columns[].images",
            "data.images",
            "run.schedule",
        ],
    }
