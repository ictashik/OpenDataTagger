"""Pure domain code, no I/O: templates, conditions, context resolution, answer types, parsing.

Fills DESIGN §6–§7. Everything here is a pure function over plain data: no
clock, no network, no files. Each module owns one rule; the docstrings say
which section of the design fixes it.
"""

from odt.domain.conditions import evaluate_condition
from odt.domain.context import column_dependencies, columns_needed, resolve_context
from odt.domain.messages import SYSTEM_TEXT, ConditionContext, build_messages
from odt.domain.parsing import (
    CUT_OFF,
    ParsedAnswer,
    cut_off_error,
    parse_completion,
    parse_reply,
)
from odt.domain.schema import answer_schema, build_schema
from odt.domain.templates import render_prompt
from odt.domain.values import effective_value

__all__ = [
    "CUT_OFF",
    "SYSTEM_TEXT",
    "ConditionContext",
    "ParsedAnswer",
    "answer_schema",
    "build_messages",
    "build_schema",
    "column_dependencies",
    "columns_needed",
    "cut_off_error",
    "effective_value",
    "evaluate_condition",
    "parse_completion",
    "parse_reply",
    "render_prompt",
    "resolve_context",
]
