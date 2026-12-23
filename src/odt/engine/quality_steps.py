"""Cascade, consensus and verify (DESIGN §20), as steps of the engine seam.

Nothing is remembered between calls: which call a cell needs next is read from
the column's settings, its votes and ``cells.escalated`` (§19, I6). Every valid
answer is kept as a vote, the cell's own included.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import replace
from functools import partial
from typing import Any

from odt.contracts import ColumnSpec, CompletionResult, Outcome
from odt.db.repo_votes import Ballot, Vote
from odt.domain import CUT_OFF, ParsedAnswer, parse_completion, parse_reply
from odt.domain.quality import (
    FLAG_LIMIT,
    SAME,
    SAME_TEMPERATURE,
    VERIFY_SCHEMA,
    Cascade,
    Consensus,
    QualityError,
    Verify,
    disagreement,
    escalates,
    first_call_additions,
    items_flag,
    quality_of,
    tally,
    verify_messages,
)
from odt.engine.runs import max_tokens_for, record_and_context
from odt.engine.steps import Call, CellState, Continue, Decision, Done, Failed, PlainSteps, Steps

log = logging.getLogger(__name__)

#: The least a verdict may answer with: a column that allows its own answer only
#: a few tokens would otherwise cut every reason off.
VERDICT_TOKENS = 512


def _flag(text: str) -> str:
    return text[:FLAG_LIMIT]


def _keep(held: Vote, flag: str | None = None, vote: Ballot | None = None) -> Done:
    """The cell finished with an answer it holds, and that call's provenance."""
    return Done(held.value, held.explanation, flag=flag, source=held, vote=vote)


def _answers(state: CellState) -> list[Vote]:
    return [vote for vote in state.votes if vote.role != "verdict"]


def _verdicts(state: CellState) -> list[Vote]:
    return [vote for vote in state.votes if vote.role == "verdict"]


def _items(value: str) -> list[str]:
    """The items of a list answer, each as compact JSON, the way the stored value
    holds it (§20)."""
    return [
        json.dumps(item, separators=(",", ":"), ensure_ascii=False) for item in json.loads(value)
    ]


def _rejected(verdicts: Sequence[Vote | Ballot]) -> list[tuple[int, str]]:
    """``(item, reason)`` of every item whose verdict, the items' verdicts being
    in the order of the list, was no."""
    return [
        (item, verdict.explanation or "")
        for item, verdict in enumerate(verdicts, start=1)
        if verdict.value == "no"
    ]


class _QualitySteps(PlainSteps):
    multi_call = True

    def on_invalid(self, state: CellState, call: Call, error: str) -> Decision | None:
        return None


class CascadeSteps(_QualitySteps):
    def __init__(self, mode: Cascade) -> None:
        self.mode = mode

    def next_call(self, state: CellState) -> Call:
        plain = super().next_call(state)
        if state.escalated:
            return replace(plain, role="escalation", models=self.mode.to)
        additions = first_call_additions(state.spec)
        if not additions:
            return plain
        prompt = state.prompt(**additions)
        return replace(
            plain,
            messages=prompt.messages,
            schema=prompt.schema,
            parse=partial(parse_completion, spec=state.spec, extra=additions["extra"]),
        )

    def on_answer(self, state: CellState, call: Call, answer: ParsedAnswer) -> Decision:
        assert answer.value is not None
        sure = answer.extra.get("sure")
        ballot = Ballot(call.role, answer.value, answer.explanation, sure)
        if call.role == "answer" and escalates(self.mode, answer.value, sure):
            return Continue(vote=ballot, escalate=True)
        return Done(answer.value, answer.explanation, vote=ballot)

    def on_invalid(self, state: CellState, call: Call, error: str) -> Decision | None:
        # An invalid first answer is not asked for again: it escalates at once.
        return Continue(escalate=True) if call.role == "answer" else None

    def on_given_up(self, state: CellState, call: Call, error: str) -> Done | Failed:
        held = _answers(state)
        if not held:
            return Failed(error)
        return _keep(held[0], _flag(f"escalation failed: {error}"))


class ConsensusSteps(_QualitySteps):
    def __init__(self, mode: Consensus) -> None:
        self.mode = mode

    def next_call(self, state: CellState) -> Call:
        plain = super().next_call(state)
        answered = len(_answers(state))
        if answered == 0:
            return plain
        voter = self.mode.voters[answered - 1]
        if voter != SAME:
            return replace(plain, role="voter", models=(voter,))
        temperature = plain.temperature or SAME_TEMPERATURE
        return replace(plain, role="voter", temperature=temperature)

    def on_answer(self, state: CellState, call: Call, answer: ParsedAnswer) -> Decision:
        assert answer.value is not None
        held = _answers(state)
        ballot = Ballot(call.role, answer.value, answer.explanation)
        answers = [vote.value for vote in held] + [answer.value]
        if len(answers) < self.mode.calls:
            return Continue(vote=ballot)
        return self._decide(state, held, answers, ballot=ballot)

    def on_given_up(self, state: CellState, call: Call, error: str) -> Done | Failed:
        held = _answers(state)
        if not held:
            return Failed(error)
        answers = [vote.value for vote in held]
        missing = f"only {len(answers)} of {self.mode.calls} answered"
        if error.startswith(CUT_OFF):  # say what to change (§20)
            missing = _flag(f"{missing}: {error}")
        return self._decide(state, held, answers, flag=missing)

    def _decide(
        self,
        state: CellState,
        held: Sequence[Vote],
        answers: Sequence[str],
        *,
        ballot: Ballot | None = None,
        flag: str | None = None,
    ) -> Done:
        """The most frequent answer, from the earliest call that gave it."""
        groups = tally(state.spec.type, answers)
        winner = groups[0]
        if flag is None and winner.count < self.mode.min_agree:
            flag = disagreement(groups)
        # There is at least one voter, so the earliest of a winning group is
        # never the answer just given unless it is the only one.
        if winner.first < len(held):
            return _keep(held[winner.first], flag, ballot)
        assert ballot is not None
        return Done(ballot.value, ballot.explanation, flag=flag, vote=ballot)


def parse_verdict(result: CompletionResult) -> ParsedAnswer:
    data, problem = parse_reply(result, VERIFY_SCHEMA)
    if problem:
        return ParsedAnswer(Outcome.INVALID, None, None, problem[:500])
    # A reason is shown, never scored: what cannot be stored is replaced.
    reason = data["reason"].encode("utf-8", "replace").decode("utf-8")
    return ParsedAnswer(Outcome.OK, "yes" if data["ok"] else "no", reason, "")


class VerifySteps(_QualitySteps):
    def __init__(self, mode: Verify) -> None:
        self.mode = mode

    def next_call(self, state: CellState) -> Call:
        held = _answers(state)
        if not held:
            return super().next_call(state)
        spec = state.spec
        record, context = record_and_context(
            state.snapshot, state.position, state.input_columns, state.row, state.outputs
        )
        # The reviewer is another model doing another job: how it thinks, and so
        # how much it may write, is the verify setting's, not the column's (§20).
        judging = replace(spec, think=self.mode.think, max_tokens=self.mode.max_tokens)
        proposed = held[0].value
        if self.mode.items:  # the item after the last one with a verdict
            proposed = _items(proposed)[len(_verdicts(state))]
        return Call(
            role="verdict",
            models=self.mode.by,
            messages=verify_messages(
                record, context, spec.prompt, proposed, before_task=state.before_task
            ),
            schema=dict(VERIFY_SCHEMA),
            think=judging.think,
            max_tokens=max(max_tokens_for(judging), VERDICT_TOKENS),
            temperature=spec.temperature,
            parse=parse_verdict,
        )

    def on_answer(self, state: CellState, call: Call, answer: ParsedAnswer) -> Decision:
        assert answer.value is not None
        if call.role != "verdict":
            ballot = Ballot("answer", answer.value, answer.explanation)
            if self.mode.items and not _items(answer.value):  # nothing to ask about
                return Done(answer.value, answer.explanation, vote=ballot)
            return Continue(vote=ballot)
        verdict = Ballot("verdict", answer.value, answer.explanation)
        held = _answers(state)[0]
        if not self.mode.items:
            flag = None if answer.value == "yes" else _flag(f"verify: {answer.explanation}")
            return _keep(held, flag, verdict)
        heard: list[Vote | Ballot] = [*_verdicts(state), verdict]
        if len(heard) < len(_items(held.value)):
            return Continue(vote=verdict)
        return _keep(held, items_flag(_rejected(heard)), verdict)

    def on_given_up(self, state: CellState, call: Call, error: str) -> Done | Failed:
        held = _answers(state)
        if not held:
            return Failed(error)
        if not self.mode.items:
            return _keep(held[0], _flag(f"unverified: {error}"))
        heard = _verdicts(state)
        # This item and those after it, which are not asked about.
        left = (len(heard) + 1, len(_items(held[0].value)), error)
        return _keep(held[0], items_flag(_rejected(heard), left))


def steps_for(spec: ColumnSpec) -> Steps | None:
    """The steps of a column with quality settings; None for any other."""
    try:
        mode: Any = quality_of(spec)
    except QualityError as error:
        # Saving a column and starting a run both refuse these, so this is a
        # database written some other way: better a plain column than an engine
        # that cannot tick.
        log.warning("a column's quality settings are ignored: %s", error.field)
        return None
    match mode:
        case Cascade():
            return CascadeSteps(mode)
        case Consensus():
            return ConsensusSteps(mode)
        case Verify():
            return VerifySteps(mode)
        case _:
            return None
