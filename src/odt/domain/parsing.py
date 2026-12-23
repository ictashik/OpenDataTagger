"""Parsing and canonicalisation of model answers (DESIGN §7).

The model replies with JSON that must validate against the column's schema;
anything else — malformed or truncated JSON, a wrong enum value, an
out-of-range number — or ``finish_reason == "length"`` is outcome INVALID and
never produces a stored value (invariant I1: a failure is never stored as a
value). Reasoning text travels in the provider's thinking channel and is
never part of the answer. An invalid reply that stopped at the token limit is
told apart (:func:`cut_off_error`): asking again would not help (§10).

Models pad JSON with whitespace and often wrap it in Markdown code fences;
both are tolerated before parsing.

Validating never leaves the process: a ``$ref`` to a URL or a file in a
column's ``json_schema`` is not retrieved, it makes the answer invalid.
"""

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import jsonschema
from referencing import Registry
from referencing.jsonschema import SchemaRegistry

from odt.contracts import AnswerType, ColumnSpec, CompletionResult, Outcome, Think
from odt.domain.schema import build_schema

# The same truncation the provider layer applies to error messages.
ERROR_LIMIT = 500

#: How the message of a cut-off reply begins (§7). The run view counts the cells
#: and flags that hold it.
CUT_OFF = "cut off at the token limit"

# An empty registry. Without one, jsonschema downloads any URL a $ref names.
_NO_RETRIEVAL: SchemaRegistry = Registry()


@dataclass(frozen=True)
class ParsedAnswer:
    """One parsed completion.

    ``outcome`` is what the engine records for the attempt (OK or INVALID).
    On any failure ``value`` and ``explanation`` are None: a failure is never
    stored as a value (I1).
    """

    outcome: Outcome
    value: str | None
    explanation: str | None
    error: str
    extra: dict[str, Any] = field(default_factory=dict)
    """The extra properties the schema asked for; empty on any failure."""


def _invalid(error: str) -> ParsedAnswer:
    return ParsedAnswer(
        outcome=Outcome.INVALID, value=None, explanation=None, error=error[:ERROR_LIMIT]
    )


def cut_off_error(result: CompletionResult, max_tokens: int, think: Think) -> str | None:
    """Why an *invalid* reply is one that was cut off at the token limit, and
    what to change (§7); None for any other. A server that does not report
    ``finish_reason`` still shows it in the tokens written."""
    if result.finish_reason != "length" and result.completion_tokens < max_tokens:
        return None
    lower = "" if think is Think.OFF else " or lower thinking"
    return (
        f"{CUT_OFF} ({result.completion_tokens} tokens, max_tokens {max_tokens}):"
        f" raise max_tokens{lower}, then start a new run"
    )


def _reject_constant(name: str) -> Any:
    """``json.loads`` hook: NaN/Infinity literals are never accepted."""
    raise ValueError(f"non-finite JSON constant {name} is not accepted")


def _is_storable(text: str) -> bool:
    """Whether *text* can be written as UTF-8.

    ``json.loads`` accepts half of a surrogate pair (``"\\ud800"``), which the
    database and the exports cannot write.
    """
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _strip_fences(text: str) -> str:
    """Strip surrounding whitespace and one Markdown code fence.

    A leading ```` ``` ```` line (with an optional language tag) and a trailing
    ```` ``` ```` line are removed; nothing else is interpreted, so prose
    around the JSON stays and makes the parse fail (outcome invalid).
    """
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    newline = stripped.find("\n")
    if newline != -1:
        stripped = stripped[newline + 1 :]
    else:
        stripped = stripped[3:]
    stripped = stripped.strip()
    if stripped.endswith("```"):
        stripped = stripped[: -len("```")].strip()
    return stripped


def parse_reply(result: CompletionResult, schema: Mapping[str, Any]) -> tuple[Any, str]:
    """The reply as JSON that matches ``schema``: ``(data, "")``, or ``(None,
    why not)``. The first half of :func:`parse_completion`, for a call whose
    reply is not a column's answer."""
    if result.finish_reason == "length":
        return None, "finish_reason is length"
    try:
        data: Any = json.loads(_strip_fences(result.text), parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        return None, f"invalid JSON: {exc}"
    try:
        jsonschema.validate(instance=data, schema=dict(schema), registry=_NO_RETRIEVAL)
    except jsonschema.ValidationError as exc:
        return None, f"schema mismatch: {exc.message}"
    except Exception as exc:
        # An invalid user json_schema raises SchemaError, or a reference
        # error when a $ref points nowhere; DESIGN §7 makes any failure
        # outcome invalid, so an outcome is returned, never an exception.
        return None, f"invalid schema: {type(exc).__name__}: {exc}"
    return data, ""


def parse_completion(
    result: CompletionResult, spec: ColumnSpec, extra: Mapping[str, Any] | None = None
) -> ParsedAnswer:
    """Parse one completion against the column's schema (DESIGN §7).

    Accepts whitespace-padded and fenced JSON. The answer is canonicalised
    per type: ``bool``/``category``/``text`` store the string as validated;
    ``number`` stores whole values as plain integers and fractional ones in
    their shortest decimal form after the ``min``/``max`` check; ``json``
    stores compact JSON. Every failure — including an invalid user
    ``json_schema`` — is outcome INVALID, never an escaping exception.

    ``extra`` are the further properties :func:`build_schema` was given; their
    values come back in :attr:`ParsedAnswer.extra`.
    """
    data, problem = parse_reply(result, build_schema(spec, extra))
    if problem:
        return _invalid(problem)

    answer: Any = data["answer"]
    explanation: str | None = data["explanation"] if spec.explain else None

    if spec.type is AnswerType.NUMBER:
        number: int | float
        if isinstance(answer, int):
            # Review finding: integers round-trip as plain integers — they
            # never go through float, so no ".0", no exponent form and no
            # precision loss, whatever their size.
            number = answer
            value = str(answer)
        else:
            number = float(answer)
            if not math.isfinite(number):
                return _invalid("number is not finite")
            # Whole floats print without ".0"; fractional floats keep their
            # shortest decimal form (DESIGN §7).
            value = str(int(number)) if number.is_integer() else repr(number)
        if spec.minimum is not None and number < spec.minimum:
            return _invalid(f"number {number!r} is below the minimum {spec.minimum!r}")
        if spec.maximum is not None and number > spec.maximum:
            return _invalid(f"number {number!r} is above the maximum {spec.maximum!r}")
    elif spec.type is AnswerType.JSON:
        try:
            value = json.dumps(answer, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        except (ValueError, RecursionError) as exc:
            return _invalid(f"answer is not finite JSON: {exc}")
    else:
        # bool, category and text answers are strings the schema has checked.
        value = str(answer)
    if not (_is_storable(value) and _is_storable(explanation or "")):
        return _invalid("answer contains an unpaired surrogate")
    return ParsedAnswer(
        outcome=Outcome.OK,
        value=value,
        explanation=explanation,
        error="",
        extra={name: data[name] for name in extra or ()},
    )
