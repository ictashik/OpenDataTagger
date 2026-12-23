"""PLANSPEC §3: the compile rules, with golden prompts."""

from __future__ import annotations

from planspec_helpers import column, plan

from odt.contracts import AnswerType, ColumnSpec, Condition, Think
from odt.planspec import compile

LABELS = column(
    name="concerns",
    type="labels",
    prompt="Which apply?\n",
    options=[{"value": "auth", "means": "checks identity"}, "io"],
    unsure=True,
    examples=[
        {"input": {"name": "a.py", "size": 3}, "answer": ["auth"], "why": "it checks a password"},
        {"input": {"name": "b.py"}, "answer": []},
    ],
)
SCALE = column(
    name="urgency",
    type="number",
    prompt="How urgent?",
    minimum=1,
    maximum=3,
    anchors={"3": "today", "1": "can wait"},
)
SHORT = column(name="summary", type="text", prompt="Say what it is.", max_words=25)
FIELDS = column(
    name="header",
    type="json",
    prompt="Read the header.",
    fields={"number": "string", "date": {"type": "string", "means": "ISO 8601"}},
    examples=[{"input": {"text": "T-1"}, "answer": {"number": "T-1", "date": None}}],
)


def _prompts(*columns: dict) -> list[str]:
    return [spec.prompt for spec in compile(plan(columns=list(columns))).columns]


def test_golden_prompts_with_every_section() -> None:
    labels, scale, short, fields = _prompts(LABELS, SCALE, SHORT, FIELDS)
    assert labels == (
        "Which apply?\n"
        "\n"
        "Options:\n"
        "- auth: checks identity\n"
        "- io\n"
        "- unsure: the record does not say enough to decide\n"
        "\n"
        "Choose every option that applies. Answer [] if none does.\n"
        "\n"
        "Examples:\n"
        "Record: name: a.py; size: 3\n"
        'Answer: ["auth"]\n'
        "Why: it checks a password\n"
        "Record: name: b.py\n"
        "Answer: []"
    )
    assert scale == "How urgent?\n\nScale:\n3: today\n1: can wait"
    assert short == "Say what it is.\n\nUse at most 25 words."
    assert fields == (
        "Read the header.\n"
        "\n"
        "Fields:\n"
        "- date: ISO 8601\n"
        "\n"
        "Use null for anything the record does not state.\n"
        "\n"
        "Examples:\n"
        "Record: text: T-1\n"
        'Answer: {"number":"T-1","date":null}'
    )


def test_types_and_keys_become_the_column_spec() -> None:
    compiled = compile(
        plan(
            context=["note"],
            columns=[
                LABELS,
                SCALE,
                column(name="ok", type="bool", prompt="Fine?", explain=False, think="low"),
                column(
                    name="why",
                    type="category",
                    prompt="Why?",
                    options=["x", "y"],
                    unsure=True,
                    context=["note", "ok"],
                    temperature=0.5,
                    max_tokens=64,
                    condition={"field": "ok", "op": "==", "value": "no", "send_context": True},
                ),
            ],
        )
    )
    labels, scale, ok, why = compiled.columns
    assert compiled.context_columns == ("note",)
    assert labels.type is AnswerType.JSON
    assert labels.json_schema == {
        "type": "array",
        "items": {"type": "string", "enum": ["auth", "io", "unsure"]},
        "uniqueItems": True,
        "maxItems": 3,
    }
    assert (scale.minimum, scale.maximum) == (1, 3)
    assert ok == ColumnSpec(
        name="ok", prompt="Fine?", type=AnswerType.BOOL, explain=False, think=Think.LOW
    )
    assert why.options == ("x", "y", "unsure")
    assert why.context == ("note", "ok")
    assert why.condition == Condition("ok", "==", "no", "N/A", send_context=True)
    assert (why.temperature, why.max_tokens, why.explain) == (0.5, 64, True)


def test_a_json_schema_is_taken_as_written_and_adds_no_text() -> None:
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    spec = compile(plan(columns=[column(type="json", json_schema=schema)])).columns[0]
    assert (spec.json_schema, spec.prompt) == (schema, "Say.")


def test_bool_examples_may_say_true() -> None:
    examples = [{"input": {"note": "n"}, "answer": True}]
    assert 'Answer: "yes"' in _prompts(column(type="bool", examples=examples))[0]


def test_compile_is_pure_and_keeps_the_run_request() -> None:
    source = plan(
        columns=[LABELS],
        run={"models": ["m", " m ", "n"], "sample": 2, "priority": 3, "machines": ["a/b"]},
    )
    first, second = compile(source), compile(source)
    assert first == second
    assert first.run is not None
    assert (first.run.models, first.run.sample, first.run.priority) == (("m", "n"), 2, 3)
    assert first.run.machines == ("a/b",)
    assert compile(plan(run=None)).run is None
