"""The response schema sent to the model (DESIGN §7).

Synthetic data only.
"""

import copy
from typing import Any

from odt.contracts import AnswerType, ColumnSpec
from odt.domain.schema import answer_schema, build_schema


def _spec(**overrides: Any) -> ColumnSpec:
    return ColumnSpec(name="col", prompt="p", **overrides)


def test_text_schema() -> None:
    assert build_schema(_spec(type=AnswerType.TEXT)) == {
        "type": "object",
        "properties": {"answer": {"type": "string"}, "explanation": {"type": "string"}},
        "required": ["answer", "explanation"],
        "additionalProperties": False,
    }


def test_explain_false_drops_the_explanation_property() -> None:
    schema = build_schema(_spec(type=AnswerType.TEXT, explain=False))
    assert schema == {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }


def test_bool_answer_schema_is_the_yes_no_enum() -> None:
    schema = build_schema(_spec(type=AnswerType.BOOL, explain=False))
    assert schema["properties"]["answer"] == {"type": "string", "enum": ["yes", "no"]}


def test_category_answer_schema_enum_is_the_options() -> None:
    schema = build_schema(_spec(type=AnswerType.CATEGORY, options=("alpha", "beta"), explain=False))
    assert schema["properties"]["answer"] == {"type": "string", "enum": ["alpha", "beta"]}


def test_number_schema_carries_no_min_max() -> None:
    # DESIGN §7: min/max are checked after parsing, not in the schema.
    schema = build_schema(_spec(type=AnswerType.NUMBER, minimum=0.0, maximum=10.0, explain=False))
    assert schema["properties"]["answer"] == {"type": "number"}


def test_json_answer_schema_is_the_column_json_schema() -> None:
    column_schema: dict[str, Any] = {
        "type": "object",
        "properties": {"score": {"type": "number"}},
        "required": ["score"],
    }
    schema = build_schema(_spec(type=AnswerType.JSON, json_schema=column_schema, explain=False))
    assert schema["properties"]["answer"] == column_schema
    # The builder copies: mutating the result must not touch the spec.
    schema["properties"]["answer"]["properties"]["score"]["type"] = {"type": "string"}
    assert _spec(type=AnswerType.JSON, json_schema=column_schema).json_schema == column_schema


def test_local_refs_are_rebased_onto_the_answer_property() -> None:
    # A "#/..." reference resolves from the root of the document the model is
    # given, and the column's schema is not at the root of it.
    column_schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "a": {"$ref": "#/$defs/word"},
            "default": {"anyOf": [{"$ref": "#"}, {"type": "null"}]},
            "c": {"const": {"$ref": "#/$defs/word"}},
            "d": {"$ref": "#named"},
        },
        "$defs": {"word": {"type": "string"}},
    }
    original = copy.deepcopy(column_schema)
    schema = build_schema(_spec(type=AnswerType.JSON, json_schema=column_schema, explain=False))
    answer = schema["properties"]["answer"]
    assert answer["properties"]["a"] == {"$ref": "#/properties/answer/$defs/word"}
    # A property that happens to be called "default" is still a schema.
    assert answer["properties"]["default"]["anyOf"][0] == {"$ref": "#/properties/answer"}
    # Data is data, and an anchor resolves from anywhere in the document.
    assert answer["properties"]["c"] == {"const": {"$ref": "#/$defs/word"}}
    assert answer["properties"]["d"] == {"$ref": "#named"}
    assert column_schema == original


def test_refs_of_a_schema_with_its_own_id_are_left_alone() -> None:
    column_schema: dict[str, Any] = {
        "$id": "urn:synthetic:answer",
        "$ref": "#/$defs/word",
        "$defs": {"word": {"type": "string"}},
    }
    schema = build_schema(_spec(type=AnswerType.JSON, json_schema=column_schema, explain=False))
    assert schema["properties"]["answer"] == column_schema


def test_json_answer_schema_without_a_column_schema_accepts_anything() -> None:
    schema = build_schema(_spec(type=AnswerType.JSON, json_schema=None, explain=False))
    assert schema["properties"]["answer"] == {}


def test_answer_schema_is_exported_for_the_column_editor() -> None:
    assert answer_schema(_spec(type=AnswerType.BOOL, explain=False)) == {
        "type": "string",
        "enum": ["yes", "no"],
    }
