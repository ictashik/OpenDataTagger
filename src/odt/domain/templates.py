"""Prompt template rendering: ``{Column}`` substitution (DESIGN §7).

A ``{Column}`` placeholder in a prompt is replaced only when that column is in
the cell's resolved context; every other brace stays exactly as written.
Substitution happens in one pass: a value is inserted verbatim and never
scanned again, so a value that contains another column's placeholder does not
pull that column in.
Ported from v1 ``render_tag_prompt`` with the deliberate differences of
DESIGN §7: values are the strings read from the CSV (no type coercion, empty
stays empty, never ``nan``) and the prompt carries no row number.
"""

import re
from collections.abc import Mapping


def render_prompt(template: str, context: Mapping[str, str]) -> str:
    """Replace every ``{name}`` placeholder whose name is a key of *context*.

    Placeholders for columns outside the context — and any other brace text —
    are left exactly as written. Values are substituted verbatim, including
    multi-line ones, and in one pass over the template: substituted text is
    never scanned again, so substituting column ``a`` for a value containing
    ``{b}`` does not then substitute column ``b`` into it.
    """
    if not context:
        return template
    names = "|".join(re.escape(name) for name in context)
    pattern = re.compile(r"\{(" + names + r")\}")
    return pattern.sub(lambda match: context[match.group(1)], template)
