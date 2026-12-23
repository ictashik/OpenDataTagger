"""The plan against ``planspec.schema.json``, in words a person or an agent can
act on. The file beside this module is a copy of
``docs/v2/planspec/planspec.schema.json``; a test keeps the two equal."""

from __future__ import annotations

import json
import math
from importlib.resources import files
from typing import Any

import jsonschema
from referencing import Registry
from referencing.jsonschema import SchemaRegistry

from odt.planspec.problems import Problem, pointer

SCHEMA: dict[str, Any] = json.loads(
    files("odt.planspec").joinpath("planspec.schema.json").read_text(encoding="utf-8")
)

#: Never fetch anything a ``$ref`` names.
NO_RETRIEVAL: SchemaRegistry = Registry()

MAX_PROBLEMS = 50
_MAX_DEPTH = 40

_SOURCES = "records, file, folder, lines or count"
#: Keys of later milestones (PLANSPEC §7).
_LATER = frozenset({"schedule", "votes"})
#: What a column or its image settings must never carry (DESIGN D11).
_TOKENS = frozenset({"hf_token", "token"})
#: Keys that belong inside a column's ``quality``.
_QUALITY_KEYS = frozenset({"cascade", "consensus", "verify", "gold"})
_TYPE_NAMES = {
    "object": "an object",
    "array": "a list",
    "string": "text",
    "integer": "a whole number",
    "number": "a number",
    "boolean": "true or false",
    "null": "null",
}


def _not_text_or_number(value: Any, path: list[str | int], out: list[Problem]) -> None:
    """NaN, Infinity and half surrogate pairs: Python reads them, JSON and the
    database do not."""
    if len(path) > _MAX_DEPTH:
        out.append(Problem(pointer(*path), "nested too deeply", "flatten the plan"))
        return
    if isinstance(value, float) and not math.isfinite(value):
        out.append(Problem(pointer(*path), "not a finite number", "use an ordinary number"))
    elif isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            out.append(
                Problem(pointer(*path), "not valid text (half a surrogate pair)", "fix the text")
            )
    elif isinstance(value, dict):
        for key, item in value.items():
            _not_text_or_number(key, path, out)
            _not_text_or_number(item, [*path, str(key)], out)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            if len(out) >= MAX_PROBLEMS:
                return
            _not_text_or_number(item, [*path, index], out)


def _forbidden_keys(rule: Any) -> list[str]:
    """The keys a ``not`` clause of the schema refuses."""
    if not isinstance(rule, dict):
        return []
    if "required" in rule:
        return list(rule["required"])
    return [key for branch in rule.get("anyOf", []) for key in _forbidden_keys(branch)]


def _branch_errors(error: jsonschema.ValidationError) -> list[jsonschema.ValidationError]:
    """For a ``oneOf``: the errors of the branch whose type the value has."""
    branches: dict[Any, list[jsonschema.ValidationError]] = {}
    for inner in error.context or []:
        branches.setdefault(inner.relative_schema_path[0], []).append(inner)
    for errors in branches.values():
        if not any(e.validator == "type" and not e.relative_path for e in errors):
            return errors
    return []


def _explain(error: jsonschema.ValidationError) -> list[Problem]:
    path = list(error.absolute_path)
    at = pointer(*path)
    value: Any = error.validator_value
    rule, found = error.validator, error.instance
    if rule == "additionalProperties" and isinstance(found, dict):
        allowed = dict(error.schema).get("properties", {}) if isinstance(error.schema, dict) else {}
        out = []
        for key in found:
            if key in allowed:
                continue
            if key in _LATER:
                fix = "this build does not support it yet (see capabilities); remove it"
            elif key in _TOKENS:
                fix = "remove it: a token is never kept in a plan; a person gives it to the server"
            elif key in _QUALITY_KEYS and path[:1] == ["columns"] and len(path) == 2:
                fix = "put it under the column's quality"
            else:
                fix = f"remove it; the keys allowed here are {', '.join(allowed)}"
            out.append(Problem(pointer(*path, key), f"unknown key {key!r}", fix))
        return out
    if rule == "required" and isinstance(found, dict):
        return [
            Problem(at, f"{key!r} is missing", f"add {key!r}") for key in value if key not in found
        ]
    if rule == "dependentRequired":
        return [Problem(at, "'list' only goes with 'fields'", "add 'fields' or remove 'list'")]
    if rule == "not" and path[-1:] == ["quality"]:
        modes = "cascade, consensus, verify"
        return [Problem(at, f"give one of {modes}, not two", "keep one of them")]
    if rule == "not" and isinstance(found, dict):
        kind = f"type {found.get('type')!r}"
        if "image" in found:
            kind = "an image column"
        return [
            Problem(pointer(*path, key), f"{key!r} does not go with {kind}", f"remove {key!r}")
            for key in _forbidden_keys(value)
            if key in found
        ]
    if rule == "oneOf":
        if path[-1:] == ["gold"]:
            return [Problem(at, "gold needs exactly one of 'labels' and 'column'", "keep one")]
        if path == ["data"]:
            return [Problem(at, "data needs exactly one source", f"give one of {_SOURCES}")]
        if isinstance(found, dict) and "type" in found and "prompt" in found:
            return [
                Problem(
                    at,
                    "a json column needs exactly one of 'fields' and 'json_schema'",
                    "keep one of them",
                )
            ]
        inner = [problem for e in _branch_errors(error) for problem in _explain(e)]
        if inner:
            return inner
        if path[-2:] == ["run", "machines"]:
            return [
                Problem(at, "not a choice of machines", 'use "this_computer" or ["host/machine"]')
            ]
        return [Problem(at, "not one of the accepted forms", "see the schema")]
    if rule == "enum":
        choices = ", ".join(json.dumps(choice) for choice in value)
        return [Problem(at, f"{found!r} is not allowed", f"use one of {choices}")]
    if rule == "const" and path[-1:] == ["explain"]:
        return [Problem(at, "an image column has no explanation", "leave explain out")]
    if rule == "const":
        return [Problem(at, f"must be {json.dumps(value)}", f"write {json.dumps(value)}")]
    if rule == "type":
        kinds = [value] if isinstance(value, str) else list(value)
        wanted = " or ".join(_TYPE_NAMES.get(kind, kind) for kind in kinds)
        return [Problem(at, f"must be {wanted}", f"give {wanted}")]
    if rule == "pattern":
        return [Problem(at, f"{found!r} is not a valid name", f"it must match {value}")]
    limits = {
        "minItems": "needs at least {} items",
        "maxItems": "takes at most {} items",
        "minimum": "must be at least {}",
        "maximum": "must be at most {}",
        "minLength": "needs at least {} characters",
        "maxLength": "takes at most {} characters",
        "minProperties": "needs at least {} keys",
    }
    if rule in limits:
        message = limits[str(rule)].format(value)
        return [Problem(at, message, message)]
    if rule == "uniqueItems":
        return [Problem(at, "the same item is listed twice", "list each item once")]
    return [Problem(at, error.message, "see the schema")]


def schema_problems(plan: Any) -> list[Problem]:
    """Every way ``plan`` breaks the schema (at most :data:`MAX_PROBLEMS`)."""
    problems: list[Problem] = []
    _not_text_or_number(plan, [], problems)
    if problems:
        return problems
    if not isinstance(plan, dict):
        return [Problem("", "a plan is a JSON object", "start with {")]
    validator = jsonschema.Draft202012Validator(SCHEMA, registry=NO_RETRIEVAL)
    for error in sorted(validator.iter_errors(plan), key=lambda e: list(map(str, e.absolute_path))):
        for problem in _explain(error):
            if problem not in problems:
                problems.append(problem)
        if len(problems) >= MAX_PROBLEMS:
            break
    return problems[:MAX_PROBLEMS]
