"""Prompt template rendering: ``{Column}`` substitution (DESIGN §7).

A ``{Column}`` placeholder in a prompt is replaced only when that column is in
the cell's resolved context; every other brace stays exactly as written.
Ported from v1 ``render_tag_prompt`` with the deliberate differences of
DESIGN §7: values are the strings read from the CSV (no type coercion, empty
stays empty, never ``nan``) and the prompt carries no row number.
"""

from collections.abc import Mapping


def render_prompt(template: str, context: Mapping[str, str]) -> str:
    """Replace every ``{name}`` placeholder whose name is a key of *context*.

    Placeholders for columns outside the context — and any other brace text —
    are left exactly as written. Values are substituted verbatim, including
    multi-line ones.
    """
    rendered = template
    for name, value in context.items():
        rendered = rendered.replace("{" + name + "}", value)
    return rendered
