"""DESIGN §20, verify item by item: what a column may ask for, how many calls
that can take, and how the flag names the items."""

from __future__ import annotations

from typing import Any

import pytest

from odt.contracts import AnswerType, ColumnSpec
from odt.domain import CUT_OFF
from odt.domain.quality import QualityError, Verify, items_flag, max_calls, quality_of

STRINGS = {"type": "array", "items": {"type": "string"}}


def column(body: dict[str, Any], schema: dict[str, Any] | None = STRINGS) -> ColumnSpec:
    kind = AnswerType.JSON if schema is not None else AnswerType.TEXT
    return ColumnSpec(
        name="tags",
        prompt="Tag {note}.",
        type=kind,
        json_schema=schema,
        extra={"quality": {"verify": {"by": ["b"], **body}}},
    )


def test_items_is_off_unless_asked_for() -> None:
    assert quality_of(column({})) == Verify(("b",))
    assert quality_of(column({"items": False}, None)) == Verify(("b",))
    assert quality_of(column({"items": True})) == Verify(("b",), items=True)


@pytest.mark.parametrize(
    ("body", "schema"),
    [
        ({"items": "yes"}, STRINGS),
        ({"items": True}, None),
        ({"items": True}, {"type": "object"}),
    ],
)
def test_items_needs_a_list_answer(body: dict[str, Any], schema: dict[str, Any] | None) -> None:
    with pytest.raises(QualityError) as refused:
        quality_of(column(body, schema))

    assert refused.value.field == "quality.verify.items"


def test_the_calls_of_a_list_are_counted_up_to_its_limit() -> None:
    plain, items = column({}), column({"items": True})
    bounded = column({"items": True}, {**STRINGS, "maxItems": 4})

    assert max_calls(quality_of(plain), plain) == 2
    assert max_calls(quality_of(items), items) == 2  # no limit: one item counted
    assert max_calls(quality_of(bounded), bounded) == 5


def test_the_flag_names_the_rejected_and_the_unchecked_items() -> None:
    assert items_flag([]) is None
    assert items_flag([(2, "wrong")]) == "verify: item 2: wrong"
    assert items_flag([(1, "a"), (3, "")]) == "verify: item 1: a; item 3"
    assert items_flag([], (2, 2, "timed out")) == "unverified: item 2: timed out"
    assert items_flag([(1, "a")], (2, 3, "timed out")) == (
        "verify: item 1: a; unverified: items 2 to 3: timed out"
    )


def test_long_reasons_are_cut_before_an_item_goes_unnamed() -> None:
    flag = items_flag([(1, "x" * 500), (2, "short"), (4, "y" * 500)], (5, 9, "z" * 500))

    assert flag is not None and len(flag) <= 200
    assert flag.startswith("verify: item 1: xxx")
    assert "; item 2: short; item 4: yyy" in flag
    assert "; unverified: items 5 to 9: zzz" in flag
    assert len(flag) > 190  # what a short reason leaves is used by the others


def test_a_verdict_cut_off_keeps_the_words_the_run_counts() -> None:
    error = f"{CUT_OFF} (7 tokens, max_tokens 512): raise max_tokens, then start a new run"
    flag = items_flag([(item, "x" * 100) for item in range(1, 6)], (6, 9, error))

    assert flag is not None and len(flag) <= 200
    assert f"unverified: items 6 to 9: {CUT_OFF}" in flag


def test_a_flag_of_very_many_items_stays_within_its_limit() -> None:
    flag = items_flag([(item, "no") for item in range(1, 100)])

    assert flag is not None and len(flag) == 200
