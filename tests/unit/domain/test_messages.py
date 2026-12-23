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
    # Review finding 1: Record: lists only the columns in the cell's resolved
    # context — 'source' is in the record but not in the context, so it is
    # not sent (v1 sends only the context columns).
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
    # An empty context means no Record: block at all (review finding 1).
    messages = build_messages(spec, record=(("question", "q"),), context={}, condition=condition)
    assert messages[1]["content"] == "Task: Classify the tone of: {question}"


def test_condition_block_is_dropped_when_the_spec_has_no_condition() -> None:
    condition = ConditionContext(column="tone", prompt="p", answer="a", explanation="e")
    messages = build_messages(_spec(), record=(), context={}, condition=condition)
    assert messages[1]["content"] == "Task: Classify the tone of: {question}"


def test_record_block_lists_only_the_resolved_context_columns() -> None:
    # Review finding 1: with a project context of ['note'], columns such as
    # 'patient_name' and 'phone' are not sent — only the context columns are.
    messages = build_messages(
        _spec(),
        record=(("patient_name", "synthetic"), ("phone", "0000000"), ("note", "keep")),
        context={"note": "keep"},
    )
    assert messages[1]["content"] == (
        "Record:\n  note: keep\n\nTask: Classify the tone of: {question}"
    )


def test_record_block_keeps_the_design_order_of_the_resolved_columns() -> None:
    # DESIGN §7's order: inputs in file order, then outputs by position. The
    # record arrives in that order; filtering by the context keeps it.
    messages = build_messages(
        _spec(),
        record=(("note", "n"), ("first", "f"), ("question", "q")),
        context={"note": "n", "question": "q"},
    )
    assert messages[1]["content"] == (
        "Record:\n  note: n\n  question: q\n\nTask: Classify the tone of: q"
    )


def test_condition_prompt_is_taken_already_rendered() -> None:
    # Review finding: v1 shows the condition column's prompt as it was rendered
    # when that column ran. Rendering it again with this cell's context can
    # change it; build_messages embeds it verbatim.
    spec = _spec(condition=Condition(field="tone", op="==", value="positive", send_context=True))
    condition = ConditionContext(
        column="tone",
        prompt="From What a fine day, pick one.",
        answer="positive",
        explanation="e",
    )
    messages = build_messages(
        spec,
        record=(("question", "What a fine day"),),
        context={"question": "What a fine day"},
        condition=condition,
    )
    assert "  Prompt: From What a fine day, pick one.\n" in messages[1]["content"]


def test_condition_prompt_is_never_rendered_again() -> None:
    # The condition prompt arrives already rendered, so even a placeholder
    # inside it stays exactly as written: no second pass with this cell's
    # context happens.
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
    assert "  Prompt: From {question}, pick one.\n" in messages[1]["content"]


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


def test_record_block_is_omitted_when_the_context_is_empty() -> None:
    # Review finding 1: the Record: block is left out when there are no
    # resolved-context columns at all.
    messages = build_messages(_spec(), record=(), context={})
    assert messages[1]["content"] == "Task: Classify the tone of: {question}"


def test_record_block_is_omitted_when_no_record_column_is_in_the_context() -> None:
    messages = build_messages(_spec(), record=(("question", "q"),), context={})
    assert messages[1]["content"] == "Task: Classify the tone of: {question}"


def test_empty_value_renders_as_an_empty_string() -> None:
    messages = build_messages(_spec(), record=(("empty", ""),), context={"empty": ""})
    assert messages[1]["content"] == "Record:\n  empty: \n\nTask: Classify the tone of: {question}"
