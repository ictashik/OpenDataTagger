"""The exact prompt messages of DESIGN §7 (``prompt_format: 2``).

::

    system:
    You label one record of a dataset at a time.
    Fields generated earlier for this record are facts.
    Reply only with JSON that matches the given schema.

    user:
    Record:
      <column>: <value>          (one line each, only the columns in the
                                  cell's resolved context — inputs in file
                                  order, then outputs by position; the block
                                  is left out when the context is empty)

    [Context from '<condition column>':   (only with condition.send_context)
      Prompt: …      (as rendered when the condition column ran)
      Answer: …
      Explanation: …]

    Task: <rendered prompt>

The blocks are separated by one blank line; the condition block appears only
when the column's ``send_context`` is set and the condition column was
generated for this row (the engine decides that and passes a
``ConditionContext``).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from odt.contracts import ColumnSpec
from odt.domain.templates import render_prompt

SYSTEM_TEXT = (
    "You label one record of a dataset at a time.\n"
    "Fields generated earlier for this record are facts.\n"
    "Reply only with JSON that matches the given schema."
)


@dataclass(frozen=True)
class ConditionContext:
    """The earlier generated field a condition points at (DESIGN §7).

    The engine builds this only when ``condition.send_context`` is set and the
    condition column was generated for this row; ``build_messages`` drops it
    otherwise. ``prompt`` is the condition column's prompt as it was rendered
    when that column ran; ``build_messages`` embeds it verbatim and never
    renders it again with this cell's context (that could change it).
    """

    column: str
    prompt: str
    answer: str
    explanation: str


def build_messages(
    spec: ColumnSpec,
    record: Sequence[tuple[str, str]],
    context: Mapping[str, str],
    condition: ConditionContext | None = None,
    *,
    before_task: Sequence[str] = (),
    after_task: Sequence[str] = (),
) -> tuple[dict[str, str], ...]:
    """The system and user messages for one cell, exactly as DESIGN §7 fixes
    them.

    ``record`` is the row's values in display order: input columns in file
    order, then the outputs generated so far by position. ``context`` is the
    cell's resolved context: only its names substitute ``{Column}``
    placeholders in the task prompt, and only its columns appear in the
    ``Record:`` block (the v1 behaviour); the block is left out when the
    resolved context is empty. Every other brace stays as written.

    ``before_task`` and ``after_task`` are whole blocks a kind of column adds
    around ``Task:`` (§20, §23); with none the messages are those of §7.
    """
    rendered_prompt = render_prompt(spec.prompt, context)
    record_lines = [f"  {name}: {value}" for name, value in record if name in context]
    blocks: list[str] = []
    if record_lines:
        blocks.append("\n".join(["Record:", *record_lines]))
    if condition is not None and spec.condition is not None and spec.condition.send_context:
        # The condition column's prompt is taken already rendered, as v1 shows
        # it: rendering it again with this cell's context could change it.
        blocks.append(
            "\n".join(
                [
                    f"Context from '{condition.column}':",
                    f"  Prompt: {condition.prompt}",
                    f"  Answer: {condition.answer}",
                    f"  Explanation: {condition.explanation}",
                ]
            )
        )
    blocks.extend(before_task)
    blocks.append(f"Task: {rendered_prompt}")
    blocks.extend(after_task)
    return (
        {"role": "system", "content": SYSTEM_TEXT},
        {"role": "user", "content": "\n\n".join(blocks)},
    )
