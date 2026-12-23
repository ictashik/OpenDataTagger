"""``odt bench``: how fast each machine answers, measured one at a time.

The cells are synthetic, built here: no project, run or row of anyone's is read
or written. A machine gets them only if it would get a run's work — trusted,
up, not drained, with the model (I4) — and as many at once as it has slots,
as the engine would send them. A router is asked on its batch path (I8),
restricted to the one machine being measured.

Before the clock starts, one cell is sent and not counted, so that loading the
model is reported apart from answering with it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import sqlite3
import statistics
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from odt.contracts import (
    AnswerType,
    ColumnSpec,
    CompletionRequest,
    CompletionResult,
    Outcome,
    Provider,
    ProviderError,
)
from odt.db import repo_fleet as fleet
from odt.domain import build_messages, build_schema, parse_completion
from odt.engine.health import make_host_provider, probe_hosts
from odt.engine.retry import no_capacity_backoff_s
from odt.engine.runs import DEFAULT_TIMEOUT_S, assess_machine, max_tokens_for
from odt.providers import DisallowedBackendError

DEFAULT_CELLS = 50
#: Failed calls in a row after which a machine is given up on.
GIVE_UP_AFTER = 5
#: ``no_capacity`` answers in a row after which a busy router is given up on:
#: about two and a half minutes of waiting.
BUSY_LIMIT = 8
#: Outcomes that the next cell would only repeat.
_HOPELESS = (Outcome.UNREACHABLE, Outcome.BAD_REQUEST, Outcome.NO_ELIGIBLE_MACHINE)

#: One column of each plain type, in turn: what a tagging run typically asks.
_COLUMNS = (
    ColumnSpec(
        name="damaged",
        prompt="Does the note say that something arrived damaged?",
        type=AnswerType.BOOL,
    ),
    ColumnSpec(
        name="topic",
        prompt="What is the note mainly about?",
        type=AnswerType.CATEGORY,
        options=("delivery", "packaging", "billing", "other"),
    ),
    ColumnSpec(
        name="days_late",
        prompt="How many days late was the parcel? Answer 0 if it was not late.",
        type=AnswerType.NUMBER,
        minimum=0,
    ),
    ColumnSpec(name="summary", prompt="Summarise the note in one short sentence."),
)
_NOTES = (
    "The parcel arrived {n} days late and one corner of the box was dented.",
    "Order {n} was charged twice, the second charge has not been returned yet.",
    "Everything in shipment {n} was fine, the driver was friendly.",
    "Box {n} was open when it came and the manual was missing.",
)


@dataclass(frozen=True)
class MachineBench:
    """What one machine did."""

    machine: str
    """HOST/MACHINE, as ``odt host list`` shows it."""
    kind: str
    server_version: str | None
    context_length: int | None
    slots: int
    cells: int
    """Cells asked, the warm-up not counted."""
    ok: int
    invalid: int
    """Replies that were not an answer of the column's type (§7)."""
    failed: int
    busy: int
    """``no_capacity`` replies of a router, each waited out and asked again."""
    reasoning: int
    """Replies that carried reasoning text although thinking was off."""
    invalid_rate: float
    cells_per_min: float
    """Valid answers per minute of wall clock, waiting for a busy router included."""
    median_ms: int | None
    prompt_tokens: int
    completion_tokens: int
    warmup_ms: int | None
    seconds: float
    outcomes: dict[str, int]
    stopped: str | None
    """Why the machine was given up on before all cells were asked."""
    error: str | None
    """The first failure's message. It may name the address: see BENCH.md."""


@dataclass(frozen=True)
class Skipped:
    machine: str
    reason: str


@dataclass(frozen=True)
class BenchReport:
    model: str
    cells: int
    machines: tuple[MachineBench, ...]
    skipped: tuple[Skipped, ...]


def synthetic_request(
    index: int, *, model: str, timeout_s: float, machine: str | None
) -> tuple[CompletionRequest, ColumnSpec]:
    """Cell ``index``: the same for every machine, different from its neighbours.

    ``machine`` restricts a router to that backend; None for an ollama host.
    """
    spec = _COLUMNS[index % len(_COLUMNS)]
    note = _NOTES[(index // len(_COLUMNS)) % len(_NOTES)].format(n=index + 2)
    request = CompletionRequest(
        model=model,
        messages=build_messages(spec, [("note", note)], {"note": note}),
        schema=build_schema(spec),
        think=spec.think,
        max_tokens=max_tokens_for(spec),
        temperature=spec.temperature,
        timeout_s=timeout_s,
        allow_machines=None if machine is None else (machine,),
        allow_models=None if machine is None else (model,),
    )
    return request, spec


class _Tally:
    """The running count for one machine."""

    def __init__(self) -> None:
        self.outcomes: Counter[str] = Counter()
        self.elapsed: list[int] = []
        self.prompt_tokens = self.completion_tokens = 0
        self.busy = self.reasoning = self.asked = 0
        self.failures_in_a_row = 0
        self.stopped: str | None = None
        self.error: str | None = None

    def add(self, outcome: Outcome, result: CompletionResult | None, error: str | None) -> None:
        self.asked += 1
        self.outcomes[str(outcome)] += 1
        if result is not None:  # a reply, valid or not
            self.failures_in_a_row = 0
            self.elapsed.append(result.elapsed_ms)
            self.prompt_tokens += result.prompt_tokens
            self.completion_tokens += result.completion_tokens
            self.reasoning += result.thinking_chars > 0
            return
        self.error = self.error or error
        self.failures_in_a_row += 1
        if outcome in _HOPELESS or outcome is Outcome.NO_CAPACITY:
            self.stopped = self.stopped or str(outcome)
        elif self.failures_in_a_row >= GIVE_UP_AFTER:
            self.stopped = f"{GIVE_UP_AFTER} failed calls in a row"


Sleep = Callable[[float], Awaitable[None]]


async def _ask(
    provider: Provider,
    request: CompletionRequest,
    spec: ColumnSpec,
    tally: _Tally,
    sleep: Sleep,
) -> tuple[Outcome, CompletionResult | None, str | None]:
    """One cell: ``(outcome, the reply if one came, why it failed)``. A busy
    router is waited for, as the engine would."""
    busy = 0
    while True:
        try:
            result = await asyncio.wait_for(provider.complete(request), request.timeout_s)
        except DisallowedBackendError as failure:  # I4: discard, and send no more
            tally.stopped = "the router answered from a machine it was not allowed to use"
            return failure.outcome, None, str(failure)
        except ProviderError as failure:
            if failure.outcome is Outcome.NO_CAPACITY and busy < BUSY_LIMIT:
                busy += 1
                tally.busy += 1
                await sleep(no_capacity_backoff_s(busy))
                continue
            return failure.outcome, None, str(failure)
        except TimeoutError:
            return Outcome.TIMEOUT, None, f"no reply within {request.timeout_s:g} s"
        except Exception as failure:
            return Outcome.SERVER_ERROR, None, f"unexpected {type(failure).__name__}"
        return parse_completion(result, spec).outcome, result, None


async def _measure(
    provider: Provider,
    host: fleet.Host,
    machine: fleet.Machine,
    *,
    model: str,
    cells: int,
    timeout_s: float,
    sleep: Sleep,
) -> MachineBench:
    restrict = machine.name if host.kind == "router" else None

    def cell(index: int) -> tuple[CompletionRequest, ColumnSpec]:
        return synthetic_request(index, model=model, timeout_s=timeout_s, machine=restrict)

    warmup = _Tally()
    started = time.monotonic()
    warmup.add(*await _ask(provider, *cell(cells), warmup, sleep))  # a cell of its own
    warmup_ms = int((time.monotonic() - started) * 1000) if warmup.elapsed else None
    tally = _Tally()
    if warmup.stopped:  # nothing further could be learnt
        tally.stopped, tally.error = warmup.stopped, warmup.error

    waiting = iter(range(cells))

    async def worker() -> None:
        for index in waiting:
            if tally.stopped:
                return
            tally.add(*await _ask(provider, *cell(index), tally, sleep))

    started = time.monotonic()
    if not tally.stopped:
        await asyncio.gather(*(worker() for _ in range(max(1, machine.slots))))
    seconds = time.monotonic() - started
    ok = tally.outcomes[str(Outcome.OK)]
    invalid = tally.outcomes[str(Outcome.INVALID)]
    return MachineBench(
        machine=f"{host.name}/{machine.name}",
        kind=host.kind,
        server_version=machine.version,
        context_length=machine.context_length,
        slots=machine.slots,
        cells=tally.asked,
        ok=ok,
        invalid=invalid,
        failed=tally.asked - ok - invalid,
        busy=tally.busy + warmup.busy,
        reasoning=tally.reasoning,
        invalid_rate=invalid / (ok + invalid) if ok + invalid else 0.0,
        cells_per_min=round(ok / seconds * 60, 1) if ok and seconds > 0 else 0.0,
        median_ms=int(statistics.median(tally.elapsed)) if tally.elapsed else None,
        prompt_tokens=tally.prompt_tokens,
        completion_tokens=tally.completion_tokens,
        warmup_ms=warmup_ms,
        seconds=round(seconds, 3),
        outcomes=dict(warmup.outcomes if warmup.stopped else tally.outcomes),
        stopped=tally.stopped,
        error=tally.error,
    )


async def run_bench(
    conn: sqlite3.Connection,
    model: str,
    cells: int = DEFAULT_CELLS,
    *,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    provider_factory: Callable[[fleet.Host], Provider] = make_host_provider,
    on_start: Callable[[str], None] | None = None,
    sleep: Sleep = asyncio.sleep,
) -> BenchReport:
    """Probe the hosts, then ask each usable machine ``cells`` cells, one
    machine after another so that none measures another's load."""
    if cells < 1:
        raise ValueError("cells must be at least 1")
    probed = await probe_hosts(conn)
    hosts = {host.id: host for host in fleet.list_hosts(conn)}
    measured: list[MachineBench] = []
    skipped = [Skipped(r.host_name, "it has never answered") for r in probed if not r.machines]
    machines: Sequence[fleet.Machine] = fleet.list_machines(conn)
    for machine in sorted(machines, key=lambda m: (hosts[m.host_id].name, m.name)):
        host = hosts[machine.host_id]
        choice = assess_machine(
            machine, host, models=(model,), run_machines=None, project_machines=None
        )
        if host.kind == "sd":
            skipped.append(Skipped(choice.label, "an image server; bench measures chat models"))
            continue
        if not choice.usable or machine.slots < 1:
            skipped.append(Skipped(choice.label, choice.reason or "it offers no batch slot"))
            continue
        if on_start is not None:
            on_start(choice.label)
        report = await _measure(
            provider_factory(host),
            host,
            machine,
            model=model,
            cells=cells,
            timeout_s=timeout_s,
            sleep=sleep,
        )
        measured.append(report)
    return BenchReport(model, cells, tuple(measured), tuple(skipped))


def as_json(report: BenchReport) -> dict[str, object]:
    """The report without failure messages, which may quote an address: this is
    what an operator is asked to send back."""
    value = dataclasses.asdict(report)
    for machine in value["machines"]:
        del machine["error"]
    return value
