"""Extra schema properties and prompt blocks (DESIGN §7, added for §20 and §23)."""

from __future__ import annotations

from odt.contracts import ColumnSpec, CompletionResult, Outcome
from odt.domain import build_messages, build_schema, parse_completion, parse_reply

_SPEC = ColumnSpec(name="kind", prompt="Say the kind of {note}.")
_SURE = {"sure": {"type": "boolean"}}


def _reply(text: str, finish_reason: str = "stop") -> CompletionResult:
    return CompletionResult(text, 1, 1, 0, 1, "alpha", "synthetic", finish_reason)


def test_with_nothing_added_the_messages_and_schema_are_unchanged() -> None:
    record, context = [("note", "n")], {"note": "n"}
    assert build_messages(_SPEC, record, context) == build_messages(
        _SPEC, record, context, before_task=(), after_task=()
    )
    assert build_schema(_SPEC) == build_schema(_SPEC, {})


def test_blocks_go_before_and_after_the_task() -> None:
    messages = build_messages(
        _SPEC,
        [("note", "n")],
        {"note": "n"},
        before_task=["Reference data:\n  [1] (a) b"],
        after_task=["First.", "Second."],
    )
    assert messages[1]["content"] == (
        "Record:\n  note: n\n\nReference data:\n  [1] (a) b\n\n"
        "Task: Say the kind of n.\n\nFirst.\n\nSecond."
    )


def test_an_extra_property_is_required_after_the_explanation_and_returned() -> None:
    schema = build_schema(_SPEC, _SURE)
    assert list(schema["properties"]) == ["answer", "explanation", "sure"]
    assert schema["required"] == ["answer", "explanation", "sure"]

    text = '{"answer": "a", "explanation": "b", "sure": false}'
    parsed = parse_completion(_reply(text), _SPEC, _SURE)
    assert (parsed.value, parsed.extra) == ("a", {"sure": False})

    missing = parse_completion(_reply('{"answer": "a", "explanation": "b"}'), _SPEC, _SURE)
    assert (missing.outcome, missing.value, missing.extra) == (Outcome.INVALID, None, {})


def test_a_reply_can_be_read_against_any_schema() -> None:
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
    assert parse_reply(_reply('```json\n{"ok": true}\n```'), schema) == ({"ok": True}, "")
    data, problem = parse_reply(_reply('{"ok": "yes"}'), schema)
    assert data is None and problem.startswith("schema mismatch")
    assert parse_reply(_reply('{"ok": true}', "length"), schema)[0] is None
