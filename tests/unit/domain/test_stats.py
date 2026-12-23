"""The numbers of an Arena report, against values worked out by hand (§21)."""

from __future__ import annotations

import pytest

from odt.contracts import AnswerType
from odt.domain.stats import (
    NO_ANSWER,
    Graded,
    cohens_kappa,
    confusion,
    matches,
    mean_absolute_error,
    score,
    wilson,
)


@pytest.mark.parametrize(
    ("kind", "gold", "answer", "same"),
    [
        (AnswerType.TEXT, "  Green Leaf ", "green leaf", True),
        (AnswerType.TEXT, "STRASSE", "straße", True),
        (AnswerType.TEXT, "green", "greens", False),
        (AnswerType.BOOL, "true", "true", True),
        (AnswerType.BOOL, "true", "false", False),
        (AnswerType.CATEGORY, "Good", "good", False),
        (AnswerType.NUMBER, "1.0", "1", True),
        (AnswerType.NUMBER, "1.0", "1.01", False),
        (AnswerType.NUMBER, "1", "one", False),
        (AnswerType.JSON, '{"a": ["x", "y"], "b": 1}', '{"b": 1, "a": ["y", "x"]}', True),
        (AnswerType.JSON, "[1, 2]", "[2, 1]", False),
        (AnswerType.JSON, "true", "1", False),
        (AnswerType.JSON, '{"a": 1}', '{"a": 1, "b": 2}', False),
    ],
)
def test_what_counts_as_the_gold_answer(
    kind: AnswerType, gold: str, answer: str, same: bool
) -> None:
    assert matches(kind, gold, answer) is same


@pytest.mark.parametrize(
    ("correct", "n", "interval"),
    [
        (8, 10, (0.4902, 0.9433)),
        (27, 30, (0.7438, 0.9654)),
        (18, 30, (0.4232, 0.7541)),
        (0, 5, (0.0, 0.4345)),
        (1, 1, (0.2065, 1.0)),
    ],
)
def test_the_wilson_interval(correct: int, n: int, interval: tuple[float, float]) -> None:
    found = wilson(correct, n)
    assert found is not None
    assert found == pytest.approx(interval, abs=5e-5)


def test_there_is_no_interval_of_nothing() -> None:
    assert wilson(0, 0) is None


def test_kappa_of_a_table_worked_out_by_hand() -> None:
    pairs = (
        [("yes", "yes")] * 20
        + [("yes", "no")] * 5
        + [("no", "yes")] * 10
        + [("no", "no")] * 15
    )
    # observed 35/50 = 0.7; by chance 0.5 * 0.6 + 0.5 * 0.4 = 0.5
    assert cohens_kappa(pairs) == pytest.approx(0.4)


def test_kappa_is_undefined_when_both_sides_only_ever_said_one_thing() -> None:
    assert cohens_kappa([("yes", "yes")] * 7) is None
    assert cohens_kappa([]) is None
    # One side varying is enough to define it: no better than chance.
    assert cohens_kappa([("yes", "yes")] * 3 + [("yes", "no")]) == 0.0


def test_the_confusion_matrix_lists_what_occurs() -> None:
    pairs = [("b", "b"), ("a", "b"), ("a", "a"), ("a", "b")]
    assert confusion(pairs) == [("a", "a", 1), ("a", "b", 2), ("b", "b", 1)]


def test_the_mean_absolute_error_is_over_numbers_only() -> None:
    assert mean_absolute_error([("10", "12"), ("5", "5.0"), ("1", "none")]) == 1.0
    assert mean_absolute_error([("1", "none")]) is None


def test_a_row_without_an_answer_is_wrong_and_its_own_class() -> None:
    result = score(
        AnswerType.CATEGORY,
        [
            Graded("a", "a"),
            Graded("a", "b", flagged=True),
            Graded("b", "b"),
            Graded("b", None, failed=True),
        ],
    )
    assert (result.n, result.answered, result.failed, result.correct) == (4, 3, 1, 2)
    assert result.accuracy == 0.5
    assert result.flagged == 1
    assert result.accuracy_unflagged == pytest.approx(2 / 3)
    # golds a 2, b 2; answers a 1, b 2, none 1: by chance (2*1 + 2*2) / 16.
    assert result.kappa == pytest.approx(0.2)
    assert result.confusion == [("a", "a", 1), ("a", "b", 1), ("b", NO_ANSWER, 1), ("b", "b", 1)]
    assert result.mae is None


def test_numbers_have_an_error_and_no_classes() -> None:
    result = score(AnswerType.NUMBER, [Graded("3", "3"), Graded("4", "7"), Graded("5", None)])
    assert (result.correct, result.mae) == (1, 1.5)
    assert result.kappa is None and result.confusion is None


def test_text_has_neither_kappa_nor_error() -> None:
    result = score(AnswerType.TEXT, [Graded("x", "X ")])
    assert (result.accuracy, result.kappa, result.confusion, result.mae) == (1.0, None, None, None)
