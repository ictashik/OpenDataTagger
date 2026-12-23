"""A second implementation of the engine seam, for tests only: the run's model
answers, then ``second-model`` answers again and that is the cell's.

It lives in a module of its own so that the engine process of the restart test
can import it too.
"""

from __future__ import annotations

from dataclasses import replace

from odt.contracts import ColumnSpec
from odt.db.repo_votes import Ballot
from odt.domain import ParsedAnswer
from odt.engine.steps import (
    Call,
    CellState,
    Continue,
    Decision,
    Done,
    Failed,
    PlainSteps,
    Steps,
)

SECOND = "second-model"


class TwoCalls(PlainSteps):
    multi_call = True

    def __init__(self, *, escalate_invalid: bool = False, keep_held: bool = True) -> None:
        self.escalate_invalid = escalate_invalid
        self.keep_held = keep_held

    def next_call(self, state: CellState) -> Call:
        call = super().next_call(state)
        if not state.votes and not state.escalated:
            return call
        return replace(call, role="escalation", models=(SECOND,))

    def on_answer(self, state: CellState, call: Call, answer: ParsedAnswer) -> Decision:
        assert answer.value is not None
        if call.role == "answer":
            return Continue(Ballot("answer", answer.value, answer.explanation), escalate=True)
        return Done(answer.value, answer.explanation)

    def on_invalid(self, state: CellState, call: Call, error: str) -> Decision | None:
        if self.escalate_invalid and call.role == "answer":
            return Continue(escalate=True)
        return None

    def on_given_up(self, state: CellState, call: Call, error: str) -> Done | Failed:
        return super().on_given_up(state, call, error) if self.keep_held else Failed(error)


def steps_for(spec: ColumnSpec) -> Steps:
    return TwoCalls()
