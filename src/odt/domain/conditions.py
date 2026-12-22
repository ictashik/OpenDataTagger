"""Condition evaluation for output columns (DESIGN §7).

Ported from v1 ``evaluate_condition`` (``AthensMT/tagger_app/utils.py``):
the six operators ``==``, ``!=``, ``contains``, ``not_contains``, ``is_empty``
and ``is_not_empty`` compare case-insensitively on trimmed strings. The v2
deliberate difference: context values are the strings read from the CSV — no
type coercion, empty stays empty, never ``nan``.
"""

from collections.abc import Mapping

from odt.contracts import Condition


def evaluate_condition(condition: Condition, context: Mapping[str, str]) -> bool:
    """Whether a cell with this condition may run, given the row's values.

    ``context`` holds the row's string values keyed by column name; a column
    missing from the context reads as the empty string. An empty condition
    field means "no condition" and passes. As in v1, an unrecognised operator
    passes rather than failing the cell.
    """
    field = condition.field.strip()
    if not field:
        return True
    actual = context.get(field, "").strip()
    op = condition.op.strip()
    cval = condition.value.strip()
    if op == "==":
        return actual.lower() == cval.lower()
    if op == "!=":
        return actual.lower() != cval.lower()
    if op == "contains":
        return cval.lower() in actual.lower()
    if op == "not_contains":
        return cval.lower() not in actual.lower()
    if op == "is_empty":
        return actual == ""
    if op == "is_not_empty":
        return actual != ""
    return True
