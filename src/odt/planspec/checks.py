"""``validate``: the schema, then what a schema cannot say (PLANSPEC §3, "Checks
beyond the schema"). No model is called and no database is touched."""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema

from odt.config import cloud_models_allowed, cloud_refusal, is_cloud_model
from odt.contracts import AnswerType, ColumnSpec
from odt.domain import answer_schema, column_dependencies, resolve_context
from odt.domain.quality import QualityError, calls_of, quality_of
from odt.engine.runs import InvalidRequestError, canonical_value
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
    here = run.get("machines") == THIS_COMPUTER
    for at, model in _named_models(plan):
        if not is_cloud_model(model):
            continue
        if not cloud_models_allowed():
            problems.append(Problem(at, cloud_refusal(model), "use a local model"))
        elif here:  # allowed, but this plan says where its rows stay
            problems.append(
                Problem(
                    at,
                    f"{model!r} runs in Ollama's cloud, not on this computer",
                    "use a local model, or drop machines: this_computer",
                )
            )
    return problems


#: Where a column's quality settings name models.
_QUALITY_MODELS = (("cascade", "to"), ("consensus", "voters"), ("verify", "by"))


def _named_models(plan: dict[str, Any]) -> list[tuple[str, str]]:
    """``(pointer, tag)`` of every model a plan's run would call."""
    found = [
        (pointer("run", "models", place), model)
        for place, model in enumerate(plan.get("run", {}).get("models", []))
    ]
    for index, column in enumerate(plan["columns"]):
        for mode, key in _QUALITY_MODELS:
            listed = column.get("quality", {}).get(mode, {}).get(key, [])
            found += [
                (pointer("columns", index, "quality", mode, key, place), model)
                for place, model in enumerate(listed)
            ]
    return found


def _quality_problems(compiled: Compiled) -> list[Problem]:
    """§20's own rules, at the place in the plan that breaks them."""
    problems: list[Problem] = []
    for index, spec in enumerate(compiled.columns):
        try:
            calls_of(quality_of(spec), ())
        except QualityError as error:
            at = pointer("columns", index, *error.field.split("."))
            problems.append(Problem(at, error.problem, "change or remove it"))
    return problems


def _shown_to(
    compiled: Compiled, inputs: Sequence[str], index: int, data_column: str
) -> str | None:
    """The name of a column whose model would see ``data_column``: the labelled
    column itself, or one whose answer it is given (§21)."""
    names = [spec.name for spec in compiled.columns]
    wanted = {index}
    for i in range(index, -1, -1):  # dependencies point backwards
        if i not in wanted:
            continue
        spec = compiled.columns[i]
        needed = column_dependencies(
            spec.context,
            compiled.context_columns,
            inputs,
            names[:i],
            spec.condition.field if spec.condition is not None else "",
        )
        wanted.update(names.index(name) for name in needed if name in names[:i])
    for i in sorted(wanted):
        spec = compiled.columns[i]
        if data_column in resolve_context(
            spec.context, compiled.context_columns, inputs, names[:i]
        ):
            return names[i]
    return None


def _gold_problems(compiled: Compiled, loaded: LoadedData) -> list[Problem]:
    """``quality.gold`` against the data: the rows exist, the values are answers
    of the column, and an answer key is nothing a model is shown."""
    problems: list[Problem] = []
    inputs, total = loaded.table.columns, len(loaded.table.rows)
    names = [spec.name for spec in compiled.columns]
    for gold in compiled.gold:
        index = names.index(gold.column)
        spec = compiled.columns[index]
        here = ("columns", index, "quality", "gold")
        if gold.data_column is not None:
            at = pointer(*here, "column")
            if gold.data_column not in inputs:
                problems.append(
                    Problem(
                        at,
                        f"{gold.data_column!r} is not an input column",
                        f"use one of {', '.join(inputs)}",
                    )
                )
            elif seen_by := _shown_to(compiled, inputs, index, gold.data_column):
                problems.append(
                    Problem(
                        at,
                        f"the model that fills {seen_by!r} is shown {gold.data_column!r}, so it"
                        " cannot be the answer key",
                        'give "context" (for the plan or for that column) without it',
                    )
                )
            continue
        seen: set[int] = set()
        for place, (row, value) in enumerate(gold.labels or ()):
            at = pointer(*here, "labels", place, "row")
            if row >= total:
                problems.append(
                    Problem(
                        at,
                        f"the data has {total} rows; there is no row {row + 1}",
                        "give the row number results returns, from 1",
                    )
                )
            elif row in seen:
                problems.append(Problem(at, "the row is labelled twice", "label it once"))
            seen.add(row)
            try:
                canonical_value(spec, value)
            except InvalidRequestError as error:
                at = pointer(*here, "labels", place, "value")
                problems.append(
                    Problem(at, f"not an answer of this column: {error}", "give a valid answer")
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
        problems.extend(_quality_problems(compiled))
        problems.extend(_example_problems(plan, compiled))
        try:
            loaded = load_data(plan, base_dir, roots=roots)
        except PlanError as error:
            return Checked([*problems, *error.problems], compiled)
        problems.extend(_name_problems(plan, loaded.table.columns))
        problems.extend(_placeholder_problems(plan, loaded.table.columns))
        if not problems:  # the gold checks take the columns to be sound
            problems.extend(_gold_problems(compiled, loaded))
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
