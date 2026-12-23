"""The numbers of an Arena report (DESIGN §21). Pure functions.

A model's answers are compared with gold, the right answers. Nothing here knows
whose gold it is: the report scores a person's and an agent's apart, because
agreement with an agent is not accuracy.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from odt.contracts import AnswerType

#: What a row without an answer counts as, in κ and the confusion matrix.
NO_ANSWER = "(no answer)"
#: The standard normal quantile of a two-sided 95% interval.
Z95 = 1.959963984540054
#: The types whose answers are classes, so have κ and a confusion matrix.
_CLASSES = (AnswerType.BOOL, AnswerType.CATEGORY)


def matches(answer_type: AnswerType, gold: str, answer: str) -> bool:
    """Whether an answer is the gold one. ``text`` matches trimmed and without
    regard to case; ``json`` by parsed equality, with arrays of strings as sets;
    a ``number`` by its value."""
    match answer_type:
        case AnswerType.TEXT:
            return gold.strip().casefold() == answer.strip().casefold()
        case AnswerType.NUMBER:
            left, right = _number(gold), _number(answer)
            return left is not None and left == right
        case AnswerType.JSON:
            try:
                return bool(_comparable(json.loads(gold)) == _comparable(json.loads(answer)))
            except (ValueError, RecursionError):
                return gold == answer
        case AnswerType.BOOL | AnswerType.CATEGORY:
            return gold == answer


def _number(text: str) -> Decimal | None:
    try:
        number = Decimal(text.strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def _comparable(value: Any) -> Any:
    """A JSON value as something ``==`` compares the way §21 does. ``true`` is
    kept apart from ``1``, which Python would call equal."""
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, dict):
        return {key: _comparable(item) for key, item in value.items()}
    if isinstance(value, list):
        if all(isinstance(item, str) for item in value):
            return ("set", frozenset(value))
        return [_comparable(item) for item in value]
    return value


def wilson(correct: int, n: int) -> tuple[float, float] | None:
    """The 95% Wilson score interval of ``correct`` out of ``n``; None for none."""
    if n == 0:
        return None
    p, z2 = correct / n, Z95 * Z95
    scale = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / scale
    half = Z95 * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / scale
    return max(0.0, centre - half), min(1.0, centre + half)


def cohens_kappa(pairs: Sequence[tuple[str, str]]) -> float | None:
    """Cohen's κ of ``(gold, answer)`` pairs: agreement beyond chance. None
    when it is undefined, which is when chance agreement is already certain
    (both sides only ever said one same thing) or there is nothing to compare."""
    n = len(pairs)
    if n == 0:
        return None
    agreed = sum(gold == answer for gold, answer in pairs)
    golds = Counter(gold for gold, _ in pairs)
    answers = Counter(answer for _, answer in pairs)
    # In whole numbers, so that "chance is certain" is exact.
    by_chance = sum(count * answers[label] for label, count in golds.items())
    if by_chance == n * n:
        return None
    return (agreed * n - by_chance) / (n * n - by_chance)


def confusion(pairs: Sequence[tuple[str, str]]) -> list[tuple[str, str, int]]:
    """``(gold, answer, how often)`` for every pair that occurs."""
    return [(gold, answer, count) for (gold, answer), count in sorted(Counter(pairs).items())]


def mean_absolute_error(pairs: Sequence[tuple[str, str]]) -> float | None:
    """Over the ``(gold, answer)`` pairs that are both numbers; None without any."""
    errors = [
        abs(left - right)
        for gold, answer in pairs
        if (left := _number(gold)) is not None and (right := _number(answer)) is not None
    ]
    return float(sum(errors) / len(errors)) if errors else None


@dataclass(frozen=True)
class Graded:
    """One gold row of one contender."""

    gold: str
    answer: str | None
    failed: bool = False
    flagged: bool = False


@dataclass(frozen=True)
class Score:
    """§21's table for one contender and one source of gold."""

    n: int
    answered: int
    failed: int
    correct: int
    accuracy: float | None
    interval: tuple[float, float] | None
    kappa: float | None
    confusion: list[tuple[str, str, int]] | None
    mae: float | None
    flagged: int
    accuracy_unflagged: float | None


def score(answer_type: AnswerType, rows: Sequence[Graded]) -> Score:
    """A row without an answer counts as wrong."""
    right = [
        row.answer is not None and matches(answer_type, row.gold, row.answer) for row in rows
    ]
    n, correct = len(rows), sum(right)
    unflagged = [ok for ok, row in zip(right, rows, strict=True) if not row.flagged]
    pairs = [(row.gold, NO_ANSWER if row.answer is None else row.answer) for row in rows]
    classes = answer_type in _CLASSES
    numbers = [(row.gold, row.answer) for row in rows if row.answer is not None]
    return Score(
        n=n,
        answered=sum(row.answer is not None for row in rows),
        failed=sum(row.failed for row in rows),
        correct=correct,
        accuracy=correct / n if n else None,
        interval=wilson(correct, n),
        kappa=cohens_kappa(pairs) if classes else None,
        confusion=confusion(pairs) if classes else None,
        mae=mean_absolute_error(numbers) if answer_type is AnswerType.NUMBER else None,
        flagged=n - len(unflagged),
        accuracy_unflagged=sum(unflagged) / len(unflagged) if unflagged else None,
    )
