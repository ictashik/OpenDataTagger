"""The pure rules of DESIGN §20: what a column may ask for, how answers are
counted, and what a verify call says."""

from __future__ import annotations

from typing import Any

import pytest

from odt.contracts import AnswerType, ColumnSpec, Think
from odt.domain import build_messages
from odt.domain.quality import (
    NOT_SURE_TEXT,
    VERIFY_SCHEMA,
    Cascade,
    Consensus,
    QualityError,
    Verify,
    disagreement,
    escalates,
    first_call_additions,
    quality_of,
    tally,
    verify_messages,
)


def column(quality: Any = None, **fields: Any) -> ColumnSpec:
    fields.setdefault("type", AnswerType.CATEGORY)
    if fields["type"] is AnswerType.CATEGORY:
        fields.setdefault("options", ("good", "bad", "unsure"))
    extra = fields.pop("extra", {})
    if quality is not None:
        extra = {**extra, "quality": quality}
    return ColumnSpec(name="verdict", prompt="Judge {note}.", extra=extra, **fields)


def test_a_column_without_quality_is_plain() -> None:
    assert quality_of(column()) is None
    assert quality_of(column({})) is None
    assert quality_of(column(extra={"NodeX": "1"})) is None


def test_the_three_modes_are_read() -> None:
    cascade = {"cascade": {"to": [" big "], "values": ["unsure"], "not_sure": True}}
    assert quality_of(column(cascade)) == Cascade(("big",), ("unsure",), True)
    assert quality_of(column({"cascade": {"to": ["big"]}})) == Cascade(("big",))
    assert quality_of(column({"consensus": {"voters": ["b", "same"]}})) == Consensus(
        ("b", "same"), 3
    )
    assert quality_of(column({"consensus": {"voters": ["b"], "min_agree": 1}})) == Consensus(
        ("b",), 1
    )
    assert quality_of(column({"verify": {"by": ["b", "c"]}})) == Verify(("b", "c"))


def test_the_verdict_call_has_its_own_settings_and_thinks_low_unsaid() -> None:
    unsaid = quality_of(column({"verify": {"by": ["b"]}}, think=Think.OFF, max_tokens=50))
    assert unsaid == Verify(("b",), Think.LOW, None)

    said = {"verify": {"by": ["b"], "think": "off", "max_tokens": 2048}}
    assert quality_of(column(said, think=Think.HIGH)) == Verify(("b",), Think.OFF, 2048)


STRINGS = {"type": "array", "items": {"type": "string"}}


@pytest.mark.parametrize(
    "spec",
    [
        column({"consensus": {"voters": ["b"]}}, type=AnswerType.BOOL),
        column({"consensus": {"voters": ["b"]}}, type=AnswerType.NUMBER),
        column({"consensus": {"voters": ["b"]}}, type=AnswerType.JSON, json_schema=STRINGS),
        column(
            {"consensus": {"voters": ["b"]}},
            type=AnswerType.JSON,
            json_schema={"type": "array", "items": {"enum": ["x", "y"]}},
        ),
        column({"cascade": {"to": ["b"], "values": ["no"]}}, type=AnswerType.BOOL),
        column({"cascade": {"to": ["b"], "not_sure": True}}, type=AnswerType.TEXT),
        column({"cascade": {"to": ["b"], "values": []}}, type=AnswerType.TEXT),
        column({"verify": {"by": ["b"]}}, type=AnswerType.TEXT),
    ],
)
def test_what_each_type_allows(spec: ColumnSpec) -> None:
    assert quality_of(spec) is not None


@pytest.mark.parametrize(
    ("quality", "fields", "named"),
    [
        (["cascade"], {}, "quality"),
        ({"gold": {}}, {}, "quality.gold"),
        ({"cascade": {"to": ["b"]}, "verify": {"by": ["b"]}}, {}, "quality"),
        ({"cascade": None}, {}, "quality.cascade"),
        ({"cascade": {}}, {}, "quality.cascade.to"),
        ({"cascade": {"to": []}}, {}, "quality.cascade.to"),
        ({"cascade": {"to": "big"}}, {}, "quality.cascade.to"),
        ({"cascade": {"to": [" "]}}, {}, "quality.cascade.to"),
        ({"cascade": {"to": ["b"], "when": 1}}, {}, "quality.cascade.when"),
        ({"cascade": {"to": ["b"], "not_sure": "yes"}}, {}, "quality.cascade.not_sure"),
        ({"cascade": {"to": ["b"], "values": "unsure"}}, {}, "quality.cascade.values"),
        ({"cascade": {"to": ["b"], "values": ["maybe"]}}, {}, "quality.cascade.values"),
        (
            {"cascade": {"to": ["b"], "values": ["1"]}},
            {"type": AnswerType.NUMBER},
            "quality.cascade.values",
        ),
        ({"consensus": {"voters": ["b"]}}, {"type": AnswerType.TEXT}, "quality.consensus"),
        (
            {"consensus": {"voters": ["b"]}},
            {"type": AnswerType.JSON, "json_schema": {"type": "object"}},
            "quality.consensus",
        ),
        (
            {"consensus": {"voters": ["b"]}},
            {
                "type": AnswerType.JSON,
                "json_schema": {"type": "array", "items": {"type": "number"}},
            },
            "quality.consensus",
        ),
        ({"consensus": {}}, {}, "quality.consensus.voters"),
        ({"consensus": {"voters": ["b"], "min_agree": 3}}, {}, "quality.consensus.min_agree"),
        ({"consensus": {"voters": ["b"], "min_agree": 0}}, {}, "quality.consensus.min_agree"),
        ({"consensus": {"voters": ["b"], "min_agree": True}}, {}, "quality.consensus.min_agree"),
        ({"verify": {"by": []}}, {}, "quality.verify.by"),
        ({"verify": {"by": ["b"], "strict": True}}, {}, "quality.verify.strict"),
        ({"verify": {"by": ["b"], "think": "none"}}, {}, "quality.verify.think"),
        ({"verify": {"by": ["b"], "think": True}}, {}, "quality.verify.think"),
        ({"verify": {"by": ["b"], "max_tokens": 0}}, {}, "quality.verify.max_tokens"),
        ({"verify": {"by": ["b"], "max_tokens": 200_001}}, {}, "quality.verify.max_tokens"),
        ({"verify": {"by": ["b"], "max_tokens": "900"}}, {}, "quality.verify.max_tokens"),
        ({"verify": {"by": ["b"], "max_tokens": True}}, {}, "quality.verify.max_tokens"),
        ({"verify": {"by": ["b"]}}, {"extra": {"image": {}}}, "quality"),
    ],
)
def test_an_unusable_setting_is_refused_naming_the_field(
    quality: Any, fields: dict[str, Any], named: str
) -> None:
    with pytest.raises(QualityError) as refused:
        quality_of(column(quality, **fields))
    assert refused.value.field == named
    assert str(refused.value).startswith(f"{named}: ")


def test_what_sends_an_answer_on() -> None:
    mode = Cascade(("big",), ("unsure",), not_sure=True)
    assert escalates(mode, "unsure", True)
    assert escalates(mode, "good", False)
    assert not escalates(mode, "good", True)
    assert not escalates(Cascade(("big",)), "unsure", False)


def test_only_a_cascade_with_not_sure_changes_the_first_call() -> None:
    spec = column({"cascade": {"to": ["b"], "not_sure": True}})
    assert first_call_additions(spec) == {
        "after_task": (NOT_SURE_TEXT,),
        "extra": {"sure": {"type": "boolean"}},
    }
    for other in (
        column(),
        column({"cascade": {"to": ["b"]}}),
        column({"consensus": {"voters": ["b"]}}),
        column({"verify": {"by": ["b"]}}),
        column({"cascade": {}}),  # refused elsewhere; a preview shows the plain call
    ):
        assert first_call_additions(other) == {}


def test_the_not_sure_block_follows_the_task_exactly() -> None:
    spec = column({"cascade": {"to": ["b"], "not_sure": True}})
    messages = build_messages(
        spec, [("note", "n1")], {"note": "n1"}, after_task=first_call_additions(spec)["after_task"]
    )
    assert messages[1]["content"] == (
        "Record:\n  note: n1\n\n"
        "Task: Judge n1.\n\n"
        'If you are not certain that your answer is right, set "sure" to false.'
    )


def test_answers_are_counted_and_a_tie_takes_the_earliest() -> None:
    groups = tally(AnswerType.CATEGORY, ["bad", "good", "good"])
    assert [(g.value, g.count, g.first) for g in groups] == [("good", 2, 1), ("bad", 1, 0)]
    assert [g.value for g in tally(AnswerType.BOOL, ["no", "yes"])] == ["no", "yes"]
    assert disagreement(groups) == "disagreement: good 2, bad 1"
    assert len(disagreement(tally(AnswerType.TEXT, ["x" * 300, "y"]))) == 200


def test_lists_of_strings_are_counted_as_sets() -> None:
    groups = tally(AnswerType.JSON, ['["a","b"]', '["c"]', '["b","a"]'])
    assert [(g.value, g.count) for g in groups] == [('["a","b"]', 2), ('["c"]', 1)]


def test_golden_verify_messages() -> None:
    messages = verify_messages(
        [("note", "synthetic note 1"), ("kind", "alpha"), ("hidden", "h")],
        {"note": "synthetic note 1", "kind": "alpha"},
        "Is {note} about {kind}? Keep {other}.",
        "good",
    )
    assert messages == (
        {
            "role": "system",
            "content": "You check one label of one record of a dataset.\n"
            "Reply only with JSON that matches the given schema.",
        },
        {
            "role": "user",
            "content": "Record:\n"
            "  note: synthetic note 1\n"
            "  kind: alpha\n"
            "\n"
            "Task: Is synthetic note 1 about alpha? Keep {other}.\n"
            "\n"
            "Proposed answer: good\n"
            "\n"
            "Is the proposed answer right for this record?"
            " Reply with ok true or false and a short reason.",
        },
    )
    assert VERIFY_SCHEMA == {
        "type": "object",
        "properties": {"ok": {"type": "boolean"}, "reason": {"type": "string"}},
        "required": ["ok", "reason"],
        "additionalProperties": False,
    }


def test_verify_messages_without_context_have_no_record() -> None:
    user = verify_messages([("note", "n")], {}, "Judge.", "yes")[1]["content"]
    assert user.startswith("Task: Judge.\n\nProposed answer: yes")
