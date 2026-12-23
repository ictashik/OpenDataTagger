"""The engine seam (DESIGN §19): which call a cell needs next, and what its
answer means.

A column's :class:`Steps` decide; the dispatcher schedules, sends and records.
There is one call per cell at a time. Steps keep nothing: what comes next is
derived from the column spec, the cell's votes and ``cells.escalated``, so a
restart continues where it stopped (I6).

:class:`PlainSteps` is a column with one call. A module ``odt.engine.*_steps``
that defines ``steps_for(spec) -> Steps | None`` adds another kind of column
without editing the dispatcher.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from functools import cache, partial
from types import ModuleType
from typing import Any, Protocol

from odt.contracts import ColumnSpec, CompletionResult, RunSnapshot, Think
from odt.db.repo_cells import RowCell
from odt.db.repo_votes import Ballot, Vote
from odt.domain import ParsedAnswer, parse_completion
from odt.engine.runs import CellPrompt, build_prompt, max_tokens_for

CHAT = "chat"
IMAGE = "image"
_FLAG_LIMIT = 200


@dataclass(frozen=True)
class CellState:
    """All that the next call of a ready cell may be decided from: the run's
    frozen configuration, the row, and what the database holds for the cell."""

    snapshot: RunSnapshot
    position: int
    input_columns: tuple[str, ...]
    row: Mapping[str, str]
    outputs: Mapping[str, RowCell]
    votes: tuple[Vote, ...] = ()
    escalated: bool = False
    build: Callable[..., CellPrompt] = build_prompt

    @property
    def spec(self) -> ColumnSpec:
        return self.snapshot.columns[self.position][2]

    def prompt(self, **additions: Any) -> CellPrompt:
        """The §7 messages and schema of this cell, with ``additions`` as
        :func:`~odt.engine.runs.build_prompt` takes them."""
        return self.build(
            self.snapshot,
            self.position,
            self.input_columns,
            self.row,
            self.outputs,
            **additions,
        )


@dataclass(frozen=True)
class Call:
    """One request a cell needs. ``role`` is what its answer is as a vote:
    ``answer``, ``escalation``, ``voter`` or ``verdict``. ``models`` are tags
    treated as the same model; only machines that serve one take the call."""

    role: str
    models: tuple[str, ...]
    messages: tuple[dict[str, str], ...]
    schema: dict[str, Any]
    think: Think
    max_tokens: int
    temperature: float
    parse: Callable[[CompletionResult], ParsedAnswer]
    """The reply read as this call's answer; any failure is outcome invalid."""
    kind: str = CHAT
    images: tuple[str, ...] = ()
    prepare: Callable[[], Awaitable[Call]] | None = None
    """Awaited just before sending, for a call that needs a request of its own
    first (retrieval). A ``ProviderError`` from it is a failed attempt."""


@dataclass(frozen=True)
class Continue:
    """Record and continue: the cell goes back to ``pending`` for another call."""

    vote: Ballot | None = None
    """The answer to keep; None for a call that gave none."""
    escalate: bool = False


@dataclass(frozen=True)
class Done:
    """The cell is finished. Its provenance is that of ``source``, or of the
    call just answered when None (I3)."""

    value: str
    explanation: str | None = None
    flag: str | None = None
    source: Vote | None = None
    vote: Ballot | None = None
    """The answer just given, kept as a vote too."""


@dataclass(frozen=True)
class Failed:
    """The cell fails: it holds no answer (I1)."""

    error: str


Decision = Continue | Done | Failed


class Steps(Protocol):
    multi_call: bool
    """A cell of this kind of column may need more than one call."""

    def next_call(self, state: CellState) -> Call: ...

    def on_answer(self, state: CellState, call: Call, answer: ParsedAnswer) -> Decision:
        """A valid answer arrived."""
        ...

    def on_invalid(self, state: CellState, call: Call, error: str) -> Decision | None:
        """An invalid reply. None: try again, by the rules of §10."""
        ...

    def on_given_up(self, state: CellState, call: Call, error: str) -> Done | Failed:
        """No more tries, or the request was rejected (§19)."""
        ...


class PlainSteps:
    """A column with one call: its answer is the cell's."""

    multi_call = False

    def next_call(self, state: CellState) -> Call:
        spec, prompt = state.spec, state.prompt()
        return Call(
            role="answer",
            models=state.snapshot.models,
            messages=prompt.messages,
            schema=prompt.schema,
            think=spec.think,
            max_tokens=max_tokens_for(spec),
            temperature=spec.temperature,
            parse=partial(parse_completion, spec=spec),
        )

    def on_answer(self, state: CellState, call: Call, answer: ParsedAnswer) -> Decision:
        assert answer.value is not None  # an answer without one is invalid, not this
        return Done(answer.value, answer.explanation)

    def on_invalid(self, state: CellState, call: Call, error: str) -> Decision | None:
        return None

    def on_given_up(self, state: CellState, call: Call, error: str) -> Done | Failed:
        """A cell that already holds an answer is finished with it and flagged;
        a cell with none fails (§19)."""
        held = next((vote for vote in state.votes if vote.role != "verdict"), None)
        if held is None:
            return Failed(error)
        flag = f"gave up: {error}"[:_FLAG_LIMIT]
        return Done(held.value, held.explanation, flag=flag, source=held)


_PLAIN = PlainSteps()


@cache
def _extensions() -> tuple[ModuleType, ...]:
    import odt.engine

    names = sorted(
        info.name
        for info in pkgutil.iter_modules(odt.engine.__path__)
        if info.name.endswith("_steps")
    )
    return tuple(importlib.import_module(f"odt.engine.{name}") for name in names)


def steps_for(spec: ColumnSpec) -> Steps:
    """The steps of a column: the first extension that claims its spec, else a
    plain column."""
    for module in _extensions():
        found: Steps | None = module.steps_for(spec)
        if found is not None:
            return found
    return _PLAIN
