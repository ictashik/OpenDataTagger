"""``validate``: the schema, then what a schema cannot say (PLANSPEC §3, "Checks
beyond the schema"). No model is called and no database is touched."""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema

from odt.contracts import AnswerType, ColumnSpec
from odt.domain import answer_schema
from odt.planspec.compiler import (
    THIS_COMPUTER,
    UNSURE,
    Compiled,
    added_sections,
    build,
    example_answer,
    options_of,
)
from odt.planspec.data import LoadedData, load_data
from odt.planspec.problems import PlanError, Problem, pointer
from odt.planspec.schema import NO_RETRIEVAL, schema_problems


@dataclass(frozen=True)
class Checked:
    """``compiled`` and ``loaded`` are None when the plan could not get that far."""

    problems: list[Problem]
    compiled: Compiled | None = None
    loaded: LoadedData | None = None


def is_cloud_model(tag: str) -> bool:
    """A tag Ollama serves from its cloud, whatever address the host has."""
    return tag.endswith(("-cloud", ":cloud"))


def _external_refs(schema: Any) -> bool:
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str) and not ref.startswith("#"):
            return True
        return any(_external_refs(value) for value in schema.values())
    if isinstance(schema, list):
        return any(_external_refs(item) for item in schema)
    return False


def _column_problems(index: int, column: dict[str, Any]) -> list[Problem]:
    """What is wrong inside one column, whatever the data holds."""
    problems: list[Problem] = []
    name = column["name"]
    if name != name.strip() or "\n" in name:
        at = pointer("columns", index, "name")
        problems.append(Problem(at, "the name starts or ends with space", "trim it"))
    seen: set[str] = set()
    for place, (value, _means) in enumerate(options_of(column)):
        at = pointer("columns", index, "options", place)
        folded = value.casefold()
        if folded in seen:
            problems.append(Problem(at, f"option {value!r} is listed twice", "list it once"))
        if column.get("unsure") and folded == UNSURE:
            problems.append(
                Problem(at, "'unsure' is added by \"unsure\": true", "remove this option")
            )
        seen.add(folded)
    if column.get("minimum", float("-inf")) > column.get("maximum", float("inf")):
        at = pointer("columns", index, "minimum")
        problems.append(Problem(at, "minimum is above maximum", "swap them"))
    for field, spec in column.get("fields", {}).items():
        at = pointer("columns", index, "fields", field)
        if not field:
            problems.append(Problem(at, "a field has no name", "name it"))
        if isinstance(spec, dict) and "options" in spec:
            if spec["type"] != "string":
                problems.append(Problem(at, "options go with string fields only", "use string"))
            if len(set(spec["options"])) != len(spec["options"]):
                problems.append(Problem(at, "an option is listed twice", "list it once"))
    if "json_schema" in column:
        at = pointer("columns", index, "json_schema")
        schema = column["json_schema"]
        try:
            jsonschema.validators.validator_for(schema).check_schema(schema)
        except jsonschema.SchemaError as error:
            problems.append(Problem(at, f"not a JSON schema: {error.message}", "fix the schema"))
        if _external_refs(schema):
            problems.append(
                Problem(at, "a $ref points outside the schema", "use #/$defs/… references only")
            )
    return problems


def _plan_problems(plan: dict[str, Any]) -> list[Problem]:
    problems: list[Problem] = []
    if plan["name"].strip() != plan["name"]:
        problems.append(Problem(pointer("name"), "the name ends with a line break", "remove it"))
    for index, column in enumerate(plan["columns"]):
        problems.extend(_column_problems(index, column))
    run = plan.get("run", {})
    for place, model in enumerate(run.get("models", [])):
        if not model.strip():
            problems.append(Problem(pointer("run", "models", place), "the tag is blank", "name it"))
    if run.get("machines") == THIS_COMPUTER:
        for place, model in enumerate(run["models"]):
            if is_cloud_model(model):
                at = pointer("run", "models", place)
                problems.append(
                    Problem(
                        at,
                        f"{model!r} runs in Ollama's cloud, not on this computer",
                        "use a local model, or drop machines: this_computer",
                    )
                )
    return problems


def _name_problems(plan: dict[str, Any], inputs: Sequence[str]) -> list[Problem]:
    """Output names, ``context`` and ``condition.field`` against the columns."""
    problems: list[Problem] = []
    names = [column["name"] for column in plan["columns"]]
    for place, name in enumerate(plan.get("context", [])):
        if name not in inputs:
            problems.append(
                Problem(
                    pointer("context", place),
                    f"{name!r} is not an input column",
                    f"use one of {', '.join(inputs)}",
                )
            )
    earlier: list[str] = []
    for index, column in enumerate(plan["columns"]):
        name = column["name"]
        at = pointer("columns", index, "name")
        if name in inputs:
            problems.append(Problem(at, f"the data already has a column {name!r}", "rename it"))
        elif name in earlier:
            problems.append(Problem(at, f"two output columns are called {name!r}", "rename one"))
        elif any(name == f"{other}_exp" for other in names):
            problems.append(
                Problem(at, f"{name!r} is where another column's explanation goes", "rename it")
            )
        elif f"{name}_exp" in inputs:
            problems.append(
                Problem(at, f"the data already has a column {name + '_exp'!r}", "rename it")
            )
        known = [*inputs, *earlier]
        for place, wanted in enumerate(column.get("context", [])):
            if wanted not in known:
                problems.append(
                    Problem(
                        pointer("columns", index, "context", place),
                        f"{wanted!r} is not an input column or an earlier output",
                        f"use one of {', '.join(known)}",
                    )
                )
        field = column.get("condition", {}).get("field")
        if field is not None and field not in known:
            problems.append(
                Problem(
                    pointer("columns", index, "condition", "field"),
                    f"{field!r} is not an input column or an earlier output",
                    f"use one of {', '.join(known)}",
                )
            )
        earlier.append(name)
    return problems


def _placeholder_problems(plan: dict[str, Any], inputs: Sequence[str]) -> list[Problem]:
    """Added text must hold no ``{column}``: the engine would substitute it."""
    problems: list[Problem] = []
    columns = [*inputs, *(column["name"] for column in plan["columns"])]
    for index, column in enumerate(plan["columns"]):
        for key, text in added_sections(column):
            for name in dict.fromkeys(columns):
                if "{" + name + "}" in text:
                    problems.append(
                        Problem(
                            pointer("columns", index, key),
                            f"{{{name}}} here would be replaced by the row's {name!r}",
                            "write it without braces, or put it in the prompt",
                        )
                    )
    return problems


def _fits(answer: Any, spec: ColumnSpec) -> str:
    """Why ``answer`` is not an answer of this column, or ""."""
    try:
        jsonschema.validate(answer, answer_schema(spec), registry=NO_RETRIEVAL)
    except jsonschema.ValidationError as error:
        return error.message
    except Exception as error:  # a broken json_schema is reported on its own
        return f"the column's schema cannot check it ({type(error).__name__})"
    if spec.type is AnswerType.NUMBER:
        if spec.minimum is not None and answer < spec.minimum:
            return f"{answer} is below the minimum"
        if spec.maximum is not None and answer > spec.maximum:
            return f"{answer} is above the maximum"
    return ""


def _example_problems(plan: dict[str, Any], compiled: Compiled) -> list[Problem]:
    problems: list[Problem] = []
    for index, (column, spec) in enumerate(zip(plan["columns"], compiled.columns, strict=True)):
        for place, example in enumerate(column.get("examples", [])):
            why = _fits(example_answer(column, example["answer"]), spec)
            if why:
                at = pointer("columns", index, "examples", place, "answer")
                problems.append(
                    Problem(at, f"not an answer of this column: {why}", "give a valid answer")
                )
    return problems


def check(
    plan: Any,
    base_dir: str | os.PathLike[str],
    *,
    roots: Sequence[Path] | None = None,
) -> Checked:
    """Validate, and keep what was built on the way. Never raises on bad input."""
    try:
        problems = schema_problems(plan)
        if problems:
            return Checked(problems)
        problems = _plan_problems(plan)
        compiled = build(plan)
        problems.extend(_example_problems(plan, compiled))
        try:
            loaded = load_data(plan, base_dir, roots=roots)
        except PlanError as error:
            return Checked([*problems, *error.problems], compiled)
        problems.extend(_name_problems(plan, loaded.table.columns))
        problems.extend(_placeholder_problems(plan, loaded.table.columns))
        return Checked(problems, compiled, loaded)
    except Exception as error:  # "never raises on bad input"
        return Checked(
            [Problem("", f"the plan could not be checked ({type(error).__name__})", "simplify it")]
        )


def validate(
    plan: Any,
    base_dir: str | os.PathLike[str],
    *,
    roots: Sequence[Path] | None = None,
) -> list[Problem]:
    """Everything wrong with ``plan``; an empty list means it can be applied."""
    return check(plan, base_dir, roots=roots).problems
