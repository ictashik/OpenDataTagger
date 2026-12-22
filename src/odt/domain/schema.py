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
"""

from typing import Any

from odt.contracts import AnswerType, ColumnSpec


def answer_schema(spec: ColumnSpec) -> dict[str, Any]:
    """The JSON schema fragment for one column's ``answer`` property."""
    match spec.type:
        case AnswerType.BOOL:
            return {"type": "string", "enum": ["yes", "no"]}
        case AnswerType.CATEGORY:
            return {"type": "string", "enum": list(spec.options)}
        case AnswerType.NUMBER:
            return {"type": "number"}
        case AnswerType.JSON:
            return dict(spec.json_schema) if spec.json_schema is not None else {}
        case AnswerType.TEXT:
            return {"type": "string"}


def build_schema(spec: ColumnSpec) -> dict[str, Any]:
    """The full response schema sent to the model for one cell (DESIGN §7)."""
    properties: dict[str, Any] = {"answer": answer_schema(spec)}
    required: list[str] = ["answer"]
    if spec.explain:
        properties["explanation"] = {"type": "string"}
        required.append("explanation")
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
