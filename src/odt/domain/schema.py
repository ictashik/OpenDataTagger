"""Answer schemas for the wire format (DESIGN §7).

The schema is ``{"type":"object","properties":{…},"required":[…],
"additionalProperties":false}`` with ``answer`` and, when ``explain`` is set,
``explanation``. The ``answer`` schema depends on the column's answer type:

=============  ====================================================
``bool``       string, enum ``["yes", "no"]``
``category``   string, enum = the column's options
``number``     number; ``min``/``max`` are checked after parsing (§7)
``text``       string
``json``       the column's own ``json_schema``
=============  ====================================================

A column's ``json_schema`` is written as a whole document but sent as the
``answer`` property of one, so :func:`build_schema` rewrites its ``#/…``
references to keep them pointing inside it.
"""

from collections.abc import Mapping
from typing import Any

from odt.contracts import AnswerType, ColumnSpec

_ANSWER_POINTER = "#/properties/answer"
# Keywords whose value is data, never a schema.
_DATA_KEYWORDS = frozenset({"const", "enum", "default", "examples"})
# Keywords whose value maps a name of the author's choosing to a schema.
_SCHEMA_MAPS = frozenset(
    {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas", "dependencies"}
)


def _rebase_refs(schema: Any) -> Any:
    """A copy of *schema* whose ``#`` and ``#/…`` references start at the answer.

    A subschema with its own ``$id`` is left alone: its references already
    resolve from there. Anchors and other references are not pointers from the
    root, so they stay as written.
    """
    if isinstance(schema, list):
        return [_rebase_refs(item) for item in schema]
    if not isinstance(schema, dict) or "$id" in schema:
        return schema
    rebased: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "$ref" and isinstance(value, str) and (value == "#" or value.startswith("#/")):
            rebased[key] = _ANSWER_POINTER + value[1:]
        elif key in _DATA_KEYWORDS:
            rebased[key] = value
        elif key in _SCHEMA_MAPS and isinstance(value, dict):
            rebased[key] = {name: _rebase_refs(item) for name, item in value.items()}
        else:
            rebased[key] = _rebase_refs(value)
    return rebased


def answer_schema(spec: ColumnSpec) -> dict[str, Any]:
    """The JSON schema fragment for one column's ``answer`` property."""
    match spec.type:
        case AnswerType.BOOL:
            return {"type": "string", "enum": ["yes", "no"]}
        case AnswerType.CATEGORY:
            if not spec.options:  # they come from the passages looked up (§23)
                return {"type": "string"}
            return {"type": "string", "enum": list(spec.options)}
        case AnswerType.NUMBER:
            return {"type": "number"}
        case AnswerType.JSON:
            return dict(spec.json_schema) if spec.json_schema is not None else {}
        case AnswerType.TEXT:
            return {"type": "string"}


def build_schema(spec: ColumnSpec, extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The full response schema sent to the model for one cell (DESIGN §7).

    ``extra`` names further required properties and their schemas, after
    ``answer`` and ``explanation`` (§20's ``sure``).
    """
    answer = answer_schema(spec)
    if spec.type is AnswerType.JSON:
        answer = _rebase_refs(answer)
    properties: dict[str, Any] = {"answer": answer}
    required: list[str] = ["answer"]
    if spec.explain:
        properties["explanation"] = {"type": "string"}
        required.append("explanation")
    for name, schema in (extra or {}).items():
        properties[name] = schema
        required.append(name)
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
