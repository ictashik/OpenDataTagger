"""Parser and value canonicalisation (DESIGN §7, invariant I1).

Acceptance: accepts fenced and whitespace-padded JSON; rejects wrong enum
values, out-of-range numbers (min/max) and truncated JSON. Synthetic data only.
"""

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from odt.contracts import AnswerType, ColumnSpec, CompletionResult, Outcome
from odt.domain.parsing import parse_completion


def _result(text: str, finish_reason: str = "stop") -> CompletionResult:
    return CompletionResult(
        text=text,
        prompt_tokens=0,
        completion_tokens=0,
        thinking_chars=0,
        elapsed_ms=0,
        served_by="synthetic-1",
        model="synthetic",
        finish_reason=finish_reason,
    )


def _spec(**overrides: Any) -> ColumnSpec:
    overrides.setdefault("explain", False)
    return ColumnSpec(name="col", prompt="p", **overrides)  # type: ignore[arg-type]


BOOL_SPEC = _spec(type=AnswerType.BOOL)
NUMBER_SPEC = _spec(type=AnswerType.NUMBER, minimum=0.0, maximum=10.0)
NUMBER_ANY_SPEC = _spec(type=AnswerType.NUMBER)  # no min/max bounds
CATEGORY_SPEC = _spec(type=AnswerType.CATEGORY, options=("alpha", "beta"))
JSON_SPEC = _spec(type=AnswerType.JSON, json_schema=None)
BAD_SCHEMA_SPEC = _spec(type=AnswerType.JSON, json_schema={"type": "not-a-type"})
REF_SCHEMA_SPEC = _spec(type=AnswerType.JSON, json_schema={"$ref": "#/definitions/nope"})

# --- accepted replies ------------------------------------------------------


def test_accepts_plain_json() -> None:
    parsed = parse_completion(_result('{"answer": "yes"}'), BOOL_SPEC)
    assert parsed.outcome is Outcome.OK
    assert parsed.value == "yes"
    assert parsed.error == ""


def test_accepts_whitespace_padded_json() -> None:
    parsed = parse_completion(_result('\n\n   {"answer": "no"}   \n\n'), BOOL_SPEC)
    assert parsed.outcome is Outcome.OK
    assert parsed.value == "no"


def test_accepts_fenced_json() -> None:
    parsed = parse_completion(_result('```json\n{"answer": "yes"}\n```'), BOOL_SPEC)
    assert parsed.outcome is Outcome.OK
    assert parsed.value == "yes"


def test_accepts_fence_without_a_language_tag() -> None:
    parsed = parse_completion(_result('```\n{"answer": "yes"}\n```'), BOOL_SPEC)
    assert parsed.outcome is Outcome.OK


def test_accepts_single_line_fence() -> None:
    parsed = parse_completion(_result('```{"answer": "yes"}```'), BOOL_SPEC)
    assert parsed.outcome is Outcome.OK


def test_accepts_text_answers_verbatim() -> None:
    parsed = parse_completion(_result('{"answer": "  hello  "}'), _spec(type=AnswerType.TEXT))
    assert parsed.value == "  hello  "


def test_accepts_category_option() -> None:
    assert parse_completion(_result('{"answer": "alpha"}'), CATEGORY_SPEC).value == "alpha"


def test_accepts_number_and_renders_shortest_decimal_form() -> None:
    # Review finding 2: integers round-trip as plain integers (no ".0", no
    # exponent); whole floats print without ".0"; fractional floats keep their
    # shortest decimal form.
    assert parse_completion(_result('{"answer": 5}'), NUMBER_SPEC).value == "5"
    assert parse_completion(_result('{"answer": 5.0}'), NUMBER_SPEC).value == "5"
    assert parse_completion(_result('{"answer": 1.500}'), NUMBER_SPEC).value == "1.5"
    assert parse_completion(_result('{"answer": 1.25}'), NUMBER_SPEC).value == "1.25"


def test_integer_answers_round_trip_as_plain_integers() -> None:
    # Review finding 2: repr(float) stored 0 as "0.0" and 12345678901234567
    # as "1.2345678901234568e+16"; a condition count == "0" then failed and
    # the dependent column was skipped. Integers never go through float.
    assert parse_completion(_result('{"answer": 0}'), NUMBER_ANY_SPEC).value == "0"
    assert parse_completion(_result('{"answer": 3}'), NUMBER_ANY_SPEC).value == "3"
    assert parse_completion(_result('{"answer": -7}'), NUMBER_ANY_SPEC).value == "-7"
    assert (
        parse_completion(_result('{"answer": 12345678901234567}'), NUMBER_ANY_SPEC).value
        == "12345678901234567"
    )


def test_whole_floats_print_without_dot_zero() -> None:
    assert parse_completion(_result('{"answer": 0.0}'), NUMBER_ANY_SPEC).value == "0"
    assert parse_completion(_result('{"answer": 3.0}'), NUMBER_ANY_SPEC).value == "3"
    assert parse_completion(_result('{"answer": -2.0}'), NUMBER_ANY_SPEC).value == "-2"


def test_fractional_floats_keep_their_shortest_form() -> None:
    assert parse_completion(_result('{"answer": 0.1}'), NUMBER_ANY_SPEC).value == "0.1"
    assert parse_completion(_result('{"answer": 1.5}'), NUMBER_ANY_SPEC).value == "1.5"
    assert parse_completion(_result('{"answer": -2.25}'), NUMBER_ANY_SPEC).value == "-2.25"


def test_huge_integer_answers_are_outcomes_not_exceptions() -> None:
    # Review finding: a 400-digit number used to raise OverflowError from
    # float(). Outcomes are data: out of range is invalid, unbounded keeps
    # the exact plain decimal.
    huge = '{"answer": 1' + "0" * 399 + "}"
    parsed = parse_completion(_result(huge), NUMBER_SPEC)  # bounded 0..10
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None
    assert parsed.explanation is None
    assert parsed.error
    parsed = parse_completion(_result(huge), NUMBER_ANY_SPEC)
    assert parsed.outcome is Outcome.OK
    assert parsed.value == "1" + "0" * 399


def test_number_bounds_are_inclusive() -> None:
    assert parse_completion(_result('{"answer": 0}'), NUMBER_SPEC).outcome is Outcome.OK
    assert parse_completion(_result('{"answer": 10}'), NUMBER_SPEC).outcome is Outcome.OK


def test_accepts_json_type_and_compacts_it() -> None:
    parsed = parse_completion(_result('{"answer": {"b": 1, "a": [1, 2], "c": null}}'), JSON_SPEC)
    assert parsed.outcome is Outcome.OK
    assert parsed.value == '{"b":1,"a":[1,2],"c":null}'


def test_json_type_keeps_non_ascii_readable() -> None:
    parsed = parse_completion(_result('{"answer": {"t": "caf\u00e9"}}'), JSON_SPEC)
    assert parsed.value == '{"t":"caf\u00e9"}'


def test_explanation_is_kept_when_the_column_asks_for_it() -> None:
    spec = _spec(type=AnswerType.TEXT, explain=True)
    parsed = parse_completion(_result('{"answer": "x", "explanation": "  why  "}'), spec)
    assert parsed.outcome is Outcome.OK
    assert parsed.value == "x"
    assert parsed.explanation == "  why  "


# --- rejected replies ------------------------------------------------------


def test_rejects_wrong_enum_value() -> None:
    parsed = parse_completion(_result('{"answer": "maybe"}'), BOOL_SPEC)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.error


def test_rejects_wrong_enum_case() -> None:
    # The enum is ["yes", "no"]: case is part of the contract.
    assert parse_completion(_result('{"answer": "YES"}'), BOOL_SPEC).outcome is Outcome.INVALID


def test_rejects_category_outside_options() -> None:
    parsed = parse_completion(_result('{"answer": "gamma"}'), CATEGORY_SPEC)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.error


def test_rejects_truncated_json() -> None:
    assert parse_completion(_result('{"answer": "yes"'), BOOL_SPEC).outcome is Outcome.INVALID


def test_rejects_json_with_trailing_comma() -> None:
    assert parse_completion(_result('{"answer": "yes",}'), BOOL_SPEC).outcome is Outcome.INVALID


def test_rejects_prose_around_the_json() -> None:
    # Reasoning text is never part of the answer: the reply must be the JSON.
    parsed = parse_completion(_result('Here you go: {"answer": "yes"}'), BOOL_SPEC)
    assert parsed.outcome is Outcome.INVALID


def test_rejects_non_object_json() -> None:
    for text in ('["yes"]', '"yes"', "123", "null"):
        assert parse_completion(_result(text), BOOL_SPEC).outcome is Outcome.INVALID


def test_rejects_missing_answer() -> None:
    assert parse_completion(_result('{"explanation": "x"}'), BOOL_SPEC).outcome is Outcome.INVALID


def test_invalid_user_json_schema_is_outcome_invalid() -> None:
    # Review finding: an invalid user json_schema used to raise SchemaError
    # out of parse_completion. Outcomes are data, never exceptions.
    parsed = parse_completion(_result('{"answer": 1}'), BAD_SCHEMA_SPEC)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None
    assert parsed.explanation is None
    assert parsed.error


def test_unresolvable_ref_in_user_json_schema_is_outcome_invalid() -> None:
    # The same rule for a schema whose $ref points nowhere.
    parsed = parse_completion(_result('{"answer": 1}'), REF_SCHEMA_SPEC)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None
    assert parsed.explanation is None
    assert parsed.error


def test_rejects_extra_property() -> None:
    parsed = parse_completion(_result('{"answer": "yes", "extra": 1}'), BOOL_SPEC)
    assert parsed.outcome is Outcome.INVALID


def test_rejects_explanation_when_the_column_does_not_ask_for_it() -> None:
    parsed = parse_completion(_result('{"answer": "yes", "explanation": "x"}'), BOOL_SPEC)
    assert parsed.outcome is Outcome.INVALID


def test_rejects_missing_explanation_when_required() -> None:
    spec = _spec(type=AnswerType.TEXT, explain=True)
    assert parse_completion(_result('{"answer": "x"}'), spec).outcome is Outcome.INVALID


def test_rejects_non_string_explanation() -> None:
    spec = _spec(type=AnswerType.TEXT, explain=True)
    parsed = parse_completion(_result('{"answer": "x", "explanation": 42}'), spec)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.error


def test_rejects_number_below_minimum() -> None:
    parsed = parse_completion(_result('{"answer": -1}'), NUMBER_SPEC)
    assert parsed.outcome is Outcome.INVALID
    assert "below" in parsed.error


def test_rejects_number_above_maximum() -> None:
    parsed = parse_completion(_result('{"answer": 11}'), NUMBER_SPEC)
    assert parsed.outcome is Outcome.INVALID
    assert "above" in parsed.error


def test_number_bounds_are_checked_after_parsing() -> None:
    # A huge integer is a valid JSON number but not finite as a float.
    assert parse_completion(_result('{"answer": 1e400}'), NUMBER_SPEC).outcome is Outcome.INVALID


def test_rejects_boolean_and_string_for_number_column() -> None:
    # The schema says "number": JSON true and "5" are not numbers.
    assert parse_completion(_result('{"answer": true}'), NUMBER_SPEC).outcome is Outcome.INVALID
    assert parse_completion(_result('{"answer": "5"}'), NUMBER_SPEC).outcome is Outcome.INVALID


def test_rejects_nan_and_infinity_constants() -> None:
    assert parse_completion(_result('{"answer": NaN}'), NUMBER_SPEC).outcome is Outcome.INVALID
    assert parse_completion(_result('{"answer": Infinity}'), NUMBER_SPEC).outcome is Outcome.INVALID


def test_rejects_non_finite_value_inside_json_type_answer() -> None:
    parsed = parse_completion(_result('{"answer": {"v": 1e400}}'), JSON_SPEC)
    assert parsed.outcome is Outcome.INVALID


def test_finish_reason_length_is_invalid_even_with_valid_json() -> None:
    result = _result('{"answer": "yes"}', finish_reason="length")
    parsed = parse_completion(result, BOOL_SPEC)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None


# --- references inside a user json_schema ----------------------------------

# Each schema is valid on its own. It is sent to the model (and validated) as
# the "answer" property of the response schema, so its own references have to
# keep resolving from there.
SELF_REFERRING_SCHEMAS = [
    pytest.param(
        {
            "type": "object",
            "properties": {"a": {"$ref": "#/$defs/word"}},
            "$defs": {"word": {"type": "string"}},
        },
        '{"a": "x"}',
        '{"a": 1}',
        id="defs",
    ),
    pytest.param(
        {
            "type": "array",
            "items": {"$ref": "#/definitions/word"},
            "definitions": {"word": {"type": "string"}},
        },
        '["x"]',
        "[1]",
        id="definitions",
    ),
    pytest.param(
        {
            "type": "object",
            "properties": {"kids": {"type": "array", "items": {"$ref": "#"}}},
            "additionalProperties": False,
        },
        '{"kids": [{"kids": []}]}',
        '{"kids": [{"other": 1}]}',
        id="recursive-root",
    ),
    pytest.param(
        {
            "type": "object",
            "properties": {"a": {"type": "string"}, "b": {"$ref": "#/properties/a"}},
        },
        '{"a": "x", "b": "y"}',
        '{"a": "x", "b": 2}',
        id="pointer-to-a-sibling",
    ),
]


@pytest.mark.parametrize(("schema", "good", "bad"), SELF_REFERRING_SCHEMAS)
def test_json_schema_references_into_itself_resolve(
    schema: dict[str, Any], good: str, bad: str
) -> None:
    spec = _spec(type=AnswerType.JSON, json_schema=schema)
    accepted = parse_completion(_result('{"answer": %s}' % good), spec)
    assert (accepted.outcome, accepted.error) == (Outcome.OK, "")
    rejected = parse_completion(_result('{"answer": %s}' % bad), spec)
    assert rejected.outcome is Outcome.INVALID
    assert "schema mismatch" in rejected.error


@pytest.fixture
def schema_server() -> Iterator[tuple[str, list[str]]]:
    """A loopback server that would hand out a schema, and its request log."""
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - http.server's name
            requests.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"type": "string"}')

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/schema.json", requests
    finally:
        server.shutdown()
        server.server_close()


def test_a_remote_ref_is_never_fetched(schema_server: tuple[str, list[str]]) -> None:
    # The domain does no I/O: a schema must not make this process send requests.
    url, requests = schema_server
    spec = _spec(type=AnswerType.JSON, json_schema={"$ref": url})
    parsed = parse_completion(_result('{"answer": "x"}'), spec)
    assert requests == []
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None


def test_a_file_ref_is_never_read(tmp_path: Path) -> None:
    target = tmp_path / "outside.json"
    target.write_text('{"type": "string"}')
    spec = _spec(type=AnswerType.JSON, json_schema={"$ref": target.as_uri()})
    parsed = parse_completion(_result('{"answer": "x"}'), spec)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None


# --- replies that cannot be stored -----------------------------------------


@pytest.mark.parametrize(
    ("spec", "text"),
    [
        pytest.param(_spec(), '{"answer": "ab\\ud800"}', id="text-answer"),
        pytest.param(
            _spec(explain=True),
            '{"answer": "ab", "explanation": "\\udc00"}',
            id="explanation",
        ),
        pytest.param(JSON_SPEC, '{"answer": {"\\ud800": 1}}', id="json-key"),
    ],
)
def test_i1_an_unpaired_surrogate_is_not_stored(spec: ColumnSpec, text: str) -> None:
    # json.loads accepts half a surrogate pair; SQLite and CSV cannot write it.
    parsed = parse_completion(_result(text), spec)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None
    assert parsed.explanation is None
    parsed.error.encode("utf-8")


def test_a_surrogate_pair_is_one_ordinary_character() -> None:
    parsed = parse_completion(_result('{"answer": "\\ud83d\\ude00"}'), _spec())
    assert (parsed.outcome, parsed.value) == (Outcome.OK, "\U0001f600")


def test_i1_a_deeply_nested_reply_is_invalid_not_an_exception() -> None:
    text = '{"answer": ' + "[" * 100_000 + "]" * 100_000 + "}"
    parsed = parse_completion(_result(text), JSON_SPEC)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None


# --- invariant I1 ----------------------------------------------------------


@pytest.mark.parametrize(
    ("spec", "text"),
    [
        (BOOL_SPEC, '{"answer": "maybe"}'),
        (BOOL_SPEC, '{"answer": "yes"'),
        (NUMBER_SPEC, '{"answer": -1}'),
        (NUMBER_SPEC, '{"answer": NaN}'),
        (NUMBER_SPEC, '{"answer": 1' + "0" * 399 + "}"),
        (CATEGORY_SPEC, '{"answer": "gamma"}'),
        (JSON_SPEC, '{"answer": {"v": 1e400}}'),
        (BAD_SCHEMA_SPEC, '{"answer": 1}'),
        (REF_SCHEMA_SPEC, '{"answer": 1}'),
    ],
)
def test_i1_a_failure_is_never_stored_as_a_value(spec: ColumnSpec, text: str) -> None:
    parsed = parse_completion(_result(text), spec)
    assert parsed.outcome is Outcome.INVALID
    assert parsed.value is None
    assert parsed.explanation is None
    assert parsed.error
