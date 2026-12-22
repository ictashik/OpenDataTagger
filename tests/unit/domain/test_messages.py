"""Golden tests of the exact prompt messages (DESIGN §7, ``prompt_format: 2``).

Every test here fails if the message text changes by a single character.
Synthetic data only.
"""

from odt.contracts import AnswerType, ColumnSpec, Condition
from odt.domain.messages import ConditionContext, build_messages


def _spec(**overrides: object) -> ColumnSpec:
    defaults: dict[str, object] = {
        "name": "tone",
        "prompt": "Classify the tone of: {question}",
        "type": AnswerType.CATEGORY,
        "options": ("positive", "negative"),
        "explain": True,
    }
    defaults.update(overrides)
    return ColumnSpec(**defaults)  # type: ignore[arg-type]


EXPECTED_SYSTEM = (
    "You label one record of a dataset at a time.\n"
    "Fields generated earlier for this record are facts.\n"
    "Reply only with JSON that matches the given schema."
)


def test_golden_messages_without_condition_block() -> None:
    messages = build_messages(
        _spec(),
        record=(("question", "What a fine day"), ("source", "synthetic")),
        context={"question": "What a fine day"},
        condition=None,
    )
    assert messages == (
        {"role": "system", "content": EXPECTED_SYSTEM},
        {
            "role": "user",
            "content": (
                "Record:\n"
                "  question: What a fine day\n"
                "  source: synthetic\n"
                "\n"
                "Task: Classify the tone of: What a fine day"
            ),
        },
    )


def test_golden_messages_with_condition_block() -> None:
    spec = _spec(condition=Condition(field="tone", op="==", value="positive", send_context=True))
    condition = ConditionContext(
        column="tone",
        prompt="Classify the tone.",
        answer="positive",
        explanation="The text is upbeat.",
    )
    messages = build_messages(
        spec,
        record=(("question", "What a fine day"),),
        context={"question": "What a fine day"},
        condition=condition,
    )
    assert messages == (
        {"role": "system", "content": EXPECTED_SYSTEM},
        {
            "role": "user",
            "content": (
                "Record:\n"
                "  question: What a fine day\n"
                "\n"
                "Context from 'tone':\n"
                "  Prompt: Classify the tone.\n"
                "  Answer: positive\n"
                "  Explanation: The text is upbeat.\n"
                "\n"
                "Task: Classify the tone of: What a fine day"
            ),
        },
    )


def test_condition_block_is_dropped_when_send_context_is_off() -> None:
    spec = _spec(condition=Condition(field="tone", op="==", value="positive", send_context=False))
    condition = ConditionContext(column="tone", prompt="p", answer="positive", explanation="e")
    messages = build_messages(spec, record=(("question", "q"),), context={}, condition=condition)
    assert (
        messages[1]["content"] == "Record:\n  question: q\n\nTask: Classify the tone of: {question}"
    )


def test_condition_block_is_dropped_when_the_spec_has_no_condition() -> None:
    condition = ConditionContext(column="tone", prompt="p", answer="a", explanation="e")
    messages = build_messages(_spec(), record=(), context={}, condition=condition)
    assert messages[1]["content"] == "Record:\n\nTask: Classify the tone of: {question}"


def test_condition_prompt_is_rendered_with_the_same_context() -> None:
    spec = _spec(condition=Condition(field="tone", op="==", value="positive", send_context=True))
    condition = ConditionContext(
        column="tone", prompt="From {question}, pick one.", answer="positive", explanation="e"
    )
    messages = build_messages(
        spec,
        record=(("question", "What a fine day"),),
        context={"question": "What a fine day"},
        condition=condition,
    )
    assert "  Prompt: From What a fine day, pick one.\n" in messages[1]["content"]


def test_placeholders_outside_the_context_stay_as_written() -> None:
    messages = build_messages(_spec(), record=(("question", "q"),), context={}, condition=None)
    assert messages[1]["content"].endswith("Task: Classify the tone of: {question}")


def test_multi_line_rendered_prompt_keeps_its_newlines() -> None:
    spec = _spec(prompt="Answer with:\n{note}")
    messages = build_messages(
        spec, record=(("note", "line1\nline2"),), context={"note": "line1\nline2"}
    )
    assert messages[1]["content"] == (
        "Record:\n  note: line1\nline2\n\nTask: Answer with:\nline1\nline2"
    )


def test_empty_record_block_is_still_present() -> None:
    messages = build_messages(_spec(), record=(), context={})
    assert messages[1]["content"] == "Record:\n\nTask: Classify the tone of: {question}"


def test_empty_value_renders_as_an_empty_string() -> None:
    messages = build_messages(_spec(), record=(("empty", ""),), context={})
    assert messages[1]["content"] == "Record:\n  empty: \n\nTask: Classify the tone of: {question}"
