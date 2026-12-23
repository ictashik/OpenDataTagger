"""Quality settings of a column (DESIGN §20): ``extra["quality"]``. Pure.

A column holds at most one mode, and the run's models give the first answer in
all three:

``{"cascade":   {"to": ["<tag>"], "values": ["unsure"], "not_sure": true}}``
    A doubtful or invalid first answer is replaced by the answer of ``to``.
``{"consensus": {"voters": ["<tag>", "same"], "min_agree": 3}}``
    Each voter is one more call; the most frequent answer wins.
``{"verify":    {"by": ["<tag>"], "think": "low", "max_tokens": 2048, "items": true}}``
    A second call says whether the first answer is right. It only flags. Its
    ``think`` and ``max_tokens`` are the verdict call's own, not the column's. With
    ``items``, a list answer gets one such call for each item instead.

The spec is checked here when a column is saved and again when a run starts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from odt.contracts import AnswerType, ColumnSpec, Think
from odt.domain.chunking import options_source
from odt.domain.extra import is_image
from odt.domain.parsing import CUT_OFF
from odt.domain.stats import matches
from odt.domain.templates import render_prompt

QUALITY = "quality"
MODES = ("cascade", "consensus", "verify")
#: A voter that is the run's model asked once more.
SAME = "same"
#: The temperature of that second asking, when the column's is 0.
SAME_TEMPERATURE = 0.7
FLAG_LIMIT = 200
#: The level the verdict call thinks at when the verify setting does not say:
#: the lowest level that works for models that cannot turn thinking off (#89).
VERIFY_THINK = Think.LOW
#: The most tokens a verdict call may be given, as for a column's ``max_tokens``.
VERIFY_TOKENS_LIMIT = 200_000

#: The block a cascade with ``not_sure`` adds after the task.
NOT_SURE_TEXT = 'If you are not certain that your answer is right, set "sure" to false.'
NOT_SURE_PROPERTY = {"sure": {"type": "boolean"}}

VERIFY_SYSTEM_TEXT = (
    "You check one label of one record of a dataset.\n"
    "Reply only with JSON that matches the given schema."
)
VERIFY_QUESTION = (
    "Is the proposed answer right for this record? Reply with ok true or false and a short reason."
)
VERIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}, "reason": {"type": "string"}},
    "required": ["ok", "reason"],
    "additionalProperties": False,
}


class QualityError(ValueError):
    """A quality setting that cannot be used. ``field`` names it, dotted."""

    def __init__(self, field: str, problem: str) -> None:
        super().__init__(f"{field}: {problem}")
        self.field = field
        self.problem = problem


@dataclass(frozen=True)
class Cascade:
    to: tuple[str, ...]
    """Tags treated as one model, like the run's."""
    values: tuple[str, ...] = ()
    """First answers that are not kept (``bool`` and ``category``)."""
    not_sure: bool = False
    """Also escalate when the model says it is not sure."""


@dataclass(frozen=True)
class Consensus:
    voters: tuple[str, ...]
    """One more call each: a model tag, or :data:`SAME`."""
    min_agree: int
    """Fewer answers than this for the winner flags the cell."""

    @property
    def calls(self) -> int:
        """The first answer and every voter's."""
        return 1 + len(self.voters)


@dataclass(frozen=True)
class Verify:
    by: tuple[str, ...]
    """Tags treated as one model, like the run's."""
    think: Think = VERIFY_THINK
    """The level the verdict call thinks at; the column's ``think`` never is."""
    max_tokens: int | None = None
    """None: 1024 if the verdict does not think, else 8000 (§20)."""
    items: bool = False
    """Each item of a list answer is verified with its own call."""


Quality = Cascade | Consensus | Verify


def quality_of(spec: ColumnSpec) -> Quality | None:
    """The mode of a column, checked against the column. None for a plain one.

    Raises :class:`QualityError`.
    """
    raw = spec.extra.get(QUALITY)
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, Mapping):
        raise QualityError(QUALITY, "must be an object")
    if is_image(spec):
        raise QualityError(QUALITY, "an image column has no quality settings")
    _only(raw, MODES, QUALITY)
    if len(raw) > 1:
        raise QualityError(QUALITY, f"give one of {', '.join(MODES)}, not {' and '.join(raw)}")
    mode, body = next(iter(raw.items()))
    field = f"{QUALITY}.{mode}"
    if not isinstance(body, Mapping):
        raise QualityError(field, "must be an object")
    if mode == "cascade":
        return _cascade(spec, body, field)
    if mode == "consensus":
        return _consensus(spec, body, field)
    return _verify(spec, body, field)


def _only(body: Mapping[str, Any], known: Sequence[str], field: str) -> None:
    for key in body:
        if key not in known:
            raise QualityError(f"{field}.{key}", f"not a key here; use {', '.join(known)}")


def _tags(body: Mapping[str, Any], key: str, field: str) -> tuple[str, ...]:
    listed = body.get(key)
    if (
        not isinstance(listed, (list, tuple))
        or not listed
        or not all(isinstance(tag, str) and tag.strip() for tag in listed)
    ):
        raise QualityError(f"{field}.{key}", "must be a list of model tags, at least one")
    return tuple(tag.strip() for tag in listed)


def _think_level(body: Mapping[str, Any], key: str, field: str) -> Think:
    level = body.get(key)
    if level is None:
        return VERIFY_THINK
    if level not in list(Think):
        raise QualityError(f"{field}.{key}", f"must be one of {', '.join(Think)}")
    return Think(level)


def _token_limit(body: Mapping[str, Any], key: str, field: str) -> int | None:
    limit = body.get(key)
    if limit is None:
        return None
    if (
        not isinstance(limit, int)
        or isinstance(limit, bool)
        or not 1 <= limit <= VERIFY_TOKENS_LIMIT
    ):
        problem = f"must be a whole number from 1 to {VERIFY_TOKENS_LIMIT}"
        raise QualityError(f"{field}.{key}", problem)
    return limit


def _cascade(spec: ColumnSpec, body: Mapping[str, Any], field: str) -> Cascade:
    _only(body, ("to", "values", "not_sure"), field)
    to = _tags(body, "to", field)
    not_sure = body.get("not_sure", False)
    if not isinstance(not_sure, bool):
        raise QualityError(f"{field}.not_sure", "must be true or false")
    values = body.get("values", [])
    if not isinstance(values, (list, tuple)) or not all(isinstance(value, str) for value in values):
        raise QualityError(f"{field}.values", "must be a list of answers")
    if values:
        if spec.type not in (AnswerType.BOOL, AnswerType.CATEGORY):
            raise QualityError(f"{field}.values", "only bool and category columns have values")
        options = ("yes", "no") if spec.type is AnswerType.BOOL else spec.options
        # Options taken from each cell's passages (§23) are not known here.
        looked_up = options_source(spec) is not None
        for value in values:
            if not looked_up and value not in options:
                raise QualityError(f"{field}.values", f"{value!r} is not one of the answers")
    return Cascade(to, tuple(values), not_sure)


def _consensus(spec: ColumnSpec, body: Mapping[str, Any], field: str) -> Consensus:
    _only(body, ("voters", "min_agree"), field)
    if not _comparable_answers(spec):
        raise QualityError(
            field,
            "needs a bool, category or number column, or a json list of strings:"
            " other answers cannot be counted",
        )
    voters = _tags(body, "voters", field)
    calls = 1 + len(voters)
    min_agree = body.get("min_agree")
    if min_agree is None:
        min_agree = calls
    if isinstance(min_agree, bool) or not isinstance(min_agree, int) or not 1 <= min_agree <= calls:
        raise QualityError(f"{field}.min_agree", f"must be a whole number from 1 to {calls}")
    return Consensus(voters, min_agree)


def _verify(spec: ColumnSpec, body: Mapping[str, Any], field: str) -> Verify:
    _only(body, ("by", "think", "max_tokens", "items"), field)
    by = _tags(body, "by", field)
    think = _think_level(body, "think", field)
    max_tokens = _token_limit(body, "max_tokens", field)
    items = body.get("items", False)
    if not isinstance(items, bool):
        raise QualityError(f"{field}.items", "must be true or false")
    if items and not _list_answers(spec):
        raise QualityError(f"{field}.items", "needs a json column whose schema is an array")
    return Verify(by, think, max_tokens, items)


def _list_answers(spec: ColumnSpec) -> bool:
    schema = spec.json_schema
    return spec.type is AnswerType.JSON and schema is not None and schema.get("type") == "array"


def item_limit(spec: ColumnSpec) -> int | None:
    """The most items a list answer can have, when its schema says."""
    limit = (spec.json_schema or {}).get("maxItems")
    return limit if isinstance(limit, int) and not isinstance(limit, bool) else None


def _comparable_answers(spec: ColumnSpec) -> bool:
    if spec.type in (AnswerType.BOOL, AnswerType.CATEGORY, AnswerType.NUMBER):
        return True
    if not _list_answers(spec) or spec.json_schema is None:
        return False
    items = spec.json_schema.get("items")
    if not isinstance(items, Mapping):
        return False
    choices = items.get("enum")
    if choices is not None:
        return isinstance(choices, list) and all(isinstance(choice, str) for choice in choices)
    return items.get("type") == "string"


def calls_of(mode: Quality | None, tags: tuple[str, ...]) -> list[tuple[str, tuple[str, ...]]]:
    """``(role, models)`` of every different call a column may make when the
    run's models are ``tags``."""
    wanted = [("answer", tags)]
    match mode:
        case Cascade():
            wanted.append(("escalation", mode.to))
        case Consensus():
            wanted += [("voter", tags if v == SAME else (v,)) for v in mode.voters]
        case Verify():
            wanted.append(("verdict", mode.by))
    return list(dict.fromkeys(wanted))


def max_calls(mode: Quality | None, spec: ColumnSpec) -> int:
    """The most calls one cell takes, not counting tries again. A list verified
    item by item whose schema sets no ``maxItems`` is counted as one item (§20)."""
    match mode:
        case Verify(items=True):
            limit = item_limit(spec)
            return 1 + (1 if limit is None else limit)
        case Cascade() | Verify():
            return 2
        case Consensus():
            return mode.calls
        case None:
            return 1


# --- cascade ------------------------------------------------------------------


def first_call_additions(spec: ColumnSpec) -> dict[str, Any]:
    """What a column's quality settings add to the first call, as the prompt
    builder's ``after_task`` and ``extra``. Empty for every other column, whose
    request is byte for byte that of §7."""
    try:
        mode = quality_of(spec)
    except QualityError:  # an unsaved draft being previewed
        return {}
    if isinstance(mode, Cascade) and mode.not_sure:
        return {"after_task": (NOT_SURE_TEXT,), "extra": dict(NOT_SURE_PROPERTY)}
    return {}


def escalates(mode: Cascade, value: str, sure: bool | None) -> bool:
    """Whether a valid first answer is handed on."""
    return value in mode.values or (mode.not_sure and sure is False)


# --- consensus ----------------------------------------------------------------


@dataclass(frozen=True)
class Tally:
    """How often one answer was given."""

    first: int
    """The index of the earliest answer that gave it."""
    value: str
    count: int


def tally(answer_type: AnswerType, answers: Sequence[str]) -> list[Tally]:
    """The answers counted, most frequent first; a tie takes the earliest.
    Answers are equal as in §21: lists of strings as sets."""
    groups: list[Tally] = []
    for index, answer in enumerate(answers):
        for at, group in enumerate(groups):
            if matches(answer_type, group.value, answer):
                groups[at] = Tally(group.first, group.value, group.count + 1)
                break
        else:
            groups.append(Tally(index, answer, 1))
    return sorted(groups, key=lambda group: (-group.count, group.first))


def disagreement(groups: Sequence[Tally]) -> str:
    """The flag of a cell whose answers differ too much: ``disagreement: yes 2,
    no 1``."""
    counted = ", ".join(f"{group.value} {group.count}" for group in groups)
    return f"disagreement: {counted}"[:FLAG_LIMIT]


# --- verify -------------------------------------------------------------------


def items_flag(
    rejected: Sequence[tuple[int, str]], unverified: tuple[int, int, str] | None = None
) -> str | None:
    """The flag of a list verified item by item (§20), or None: ``verify: item 2:
    <reason>; unverified: items 3 to 4: <error>``.

    ``rejected`` is ``(item, reason)`` and ``unverified`` ``(first, last,
    error)``, items counted from 1. The texts are shortened so that every item
    is still named.
    """
    parts = [(f"item {item}", reason) for item, reason in rejected]
    if unverified is not None:
        first, last, error = unverified
        named = f"item {first}" if first == last else f"items {first} to {last}"
        parts.append((f"unverified: {named}", error))
    if not parts:
        return None
    start = "verify: " if rejected else ""
    # What is left for the texts beside the names, each with its ": " and "; ".
    room = FLAG_LIMIT - len(start) - sum(len(name) + 4 for name, _ in parts) + 2
    # A verdict cut off at the token limit keeps those words whole: the run's
    # count of cut-off cells reads them (§11).
    held = len(CUT_OFF) if unverified is not None and unverified[2].startswith(CUT_OFF) else 0
    lengths = [len(text) for _, text in parts]
    lengths[-1] -= held
    keeps = [_longest(lengths, max(room - held, 0))] * len(parts)
    keeps[-1] += held
    named_parts = (
        f"{name}: {text[:keep]}" if text[:keep] else name
        for (name, text), keep in zip(parts, keeps, strict=True)
    )
    return (start + "; ".join(named_parts))[:FLAG_LIMIT]


def _longest(lengths: Sequence[int], room: int) -> int:
    """The most characters each of the texts may keep for all to fit ``room``."""
    for done, length in enumerate(sorted(lengths)):
        share = room // (len(lengths) - done)
        if length > share:
            return share
        room -= length
    return max(lengths)


def verify_messages(
    record: Sequence[tuple[str, str]],
    context: Mapping[str, str],
    prompt: str,
    answer: str,
    *,
    before_task: Sequence[str] = (),
) -> tuple[dict[str, str], ...]:
    """The system and user messages of a verify call, exactly as DESIGN §20
    fixes them. ``record``, ``context`` and ``prompt`` are those of the answer
    call (see :func:`~odt.domain.messages.build_messages`), and ``before_task``
    the blocks that call showed before ``Task:`` (§23)."""
    lines = [f"  {name}: {value}" for name, value in record if name in context]
    blocks = ["\n".join(["Record:", *lines])] if lines else []
    blocks.extend(before_task)
    blocks.append(f"Task: {render_prompt(prompt, context)}")
    blocks.append(f"Proposed answer: {answer}")
    blocks.append(VERIFY_QUESTION)
    return (
        {"role": "system", "content": VERIFY_SYSTEM_TEXT},
        {"role": "user", "content": "\n\n".join(blocks)},
    )
