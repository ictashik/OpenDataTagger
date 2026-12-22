"""``{Column}`` template rendering (DESIGN §7, v1 ``render_tag_prompt``).

Table-driven port of the v1 behaviour plus the deliberate v2 differences:
values are strings (no type coercion, empty stays empty, never ``nan``), and
braces that are not placeholders stay as written. Synthetic data only.
"""

import pytest

from odt.domain.templates import render_prompt

# (template, context, expected) — the v1 case table.
RENDER_CASES = [
    pytest.param(
        "Classify: {question}",
        {"question": "What a fine day"},
        "Classify: What a fine day",
        id="placeholder-in-context",
    ),
    pytest.param(
        "{a} and {b}",
        {"a": "1"},
        "1 and {b}",
        id="only-context-columns-substitute",
    ),
    pytest.param(
        "{a} and {b}",
        {},
        "{a} and {b}",
        id="empty-context-leaves-everything",
    ),
    pytest.param(
        "{} { a } {unknown} {",
        {"unknown": "?"},
        "{} { a } ? {",
        id="braces-that-are-not-placeholders-stay",
    ),
    pytest.param(
        "{note}",
        {"note": "first line\nsecond line"},
        "first line\nsecond line",
        id="multi-line-value",
    ),
    pytest.param(
        "before {note} after",
        {"note": "first line\nsecond line"},
        "before first line\nsecond line after",
        id="multi-line-value-in-sentence",
    ),
    pytest.param(
        "{a} {a} {a}",
        {"a": "x"},
        "x x x",
        id="every-occurrence-substitutes",
    ),
    pytest.param(
        "[{empty}]",
        {"empty": ""},
        "[]",
        id="empty-value-stays-empty-never-nan",
    ),
    pytest.param(
        "{code}",
        {"code": "007"},
        "007",
        id="no-type-coercion",
    ),
    pytest.param(
        "{a}{b}",
        {"a": "1", "b": "2"},
        "12",
        id="adjacent-placeholders",
    ),
    pytest.param(
        "{a}!",
        {"a": "{b}"},
        "{b}!",
        id="value-is-not-further-substituted-by-its-own-name",
    ),
    pytest.param(
        "{a}",
        {"a": "{b}", "b": "2"},
        "{b}",
        id="value-containing-another-placeholder-is-not-filled-with-that-column",
    ),
    pytest.param(
        "{a} {b}",
        {"a": "{b}", "b": "2"},
        "{b} 2",
        id="substitution-happens-in-one-pass",
    ),
    pytest.param(
        "{a}",
        {"a": "{b}", "b": "{a}"},
        "{b}",
        id="mutually-referencing-values-substitute-once",
    ),
]


@pytest.mark.parametrize(("template", "context", "expected"), RENDER_CASES)
def test_render_prompt(template: str, context: dict[str, str], expected: str) -> None:
    assert render_prompt(template, context) == expected


def test_context_is_not_mutated_and_template_is_not_mutated() -> None:
    template = "{a}"
    context = {"a": "1"}
    render_prompt(template, context)
    assert template == "{a}"
    assert context == {"a": "1"}
