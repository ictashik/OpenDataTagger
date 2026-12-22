"""Condition evaluation (DESIGN §7, v1 ``evaluate_condition``).

Table-driven port of the v1 behaviour: six operators, case-insensitive,
trimmed. Synthetic data only.
"""

import pytest

from odt.contracts import Condition
from odt.domain.conditions import evaluate_condition

# (op, context value or None for "column missing", condition value, expected)
OPERATOR_CASES = [
    pytest.param("==", "Hello", "hello", True, id="eq-case-insensitive"),
    pytest.param("==", " hello ", "hello", True, id="eq-both-trimmed"),
    pytest.param("==", "world", "hello", False, id="eq-different"),
    pytest.param("==", None, "", True, id="eq-missing-column-is-empty"),
    pytest.param("!=", "world", "hello", True, id="ne-different"),
    pytest.param("!=", "Hello", "hello", False, id="ne-case-insensitive"),
    pytest.param("!=", None, "", False, id="ne-missing-column-is-empty"),
    pytest.param("contains", "Hello World", "lo wo", True, id="contains-case-insensitive"),
    pytest.param("contains", "Hello", "xyz", False, id="contains-missing"),
    pytest.param("contains", "Anything", "", True, id="contains-empty-value-is-true"),
    pytest.param("not_contains", "Hello", "xyz", True, id="not-contains-missing"),
    pytest.param("not_contains", "Hello World", "lo wo", False, id="not-contains-present"),
    pytest.param("is_empty", "", "", True, id="is-empty-empty"),
    pytest.param("is_empty", "   ", "", True, id="is-empty-whitespace-is-empty"),
    pytest.param("is_empty", None, "", True, id="is-empty-missing-column"),
    pytest.param("is_empty", "x", "", False, id="is-empty-has-value"),
    pytest.param("is_not_empty", "x", "", True, id="is-not-empty-has-value"),
    pytest.param("is_not_empty", "", "", False, id="is-not-empty-empty"),
    pytest.param("is_not_empty", "   ", "", False, id="is-not-empty-whitespace-is-empty"),
]


@pytest.mark.parametrize(("op", "context_value", "cond_value", "expected"), OPERATOR_CASES)
def test_evaluate_condition(
    op: str, context_value: str | None, cond_value: str, expected: bool
) -> None:
    context = {} if context_value is None else {"status": context_value}
    condition = Condition(field="status", op=op, value=cond_value)
    assert evaluate_condition(condition, context) is expected


def test_empty_condition_field_passes() -> None:
    # v1: no field means no condition; the cell always runs.
    assert evaluate_condition(Condition(field="", op="==", value="x"), {"status": "y"}) is True
    assert evaluate_condition(Condition(field="   ", op="is_empty"), {}) is True


def test_unknown_operator_passes_like_v1() -> None:
    # v1 returned True for any operator it did not know.
    condition = Condition(field="status", op="regex_match", value=".*")
    assert evaluate_condition(condition, {"status": "anything"}) is True


def test_whitespace_around_operator_is_trimmed() -> None:
    condition = Condition(field="status", op=" contains ", value="ell")
    assert evaluate_condition(condition, {"status": "Hello"}) is True
