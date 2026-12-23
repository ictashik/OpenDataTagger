"""The engine: the tick loop that turns ready cells into answers (DESIGN §6, §10).

One engine per data directory, held by an exclusive ``flock`` on
``engine.lock``. Everything it needs is in the database, which it reads again
every tick, so what another process does (pause, stop, resume, a new run, a
trust change) takes effect without any message to it. What it keeps in memory —
back-off, the hosts that keep failing, the machines to avoid for a cell, the
bad-request streak — only shapes scheduling and may be lost in a restart (I6).

Each tick:

1. cancel requests whose cell is no longer leased (a stop from anywhere);
2. for every ``running`` or ``waiting`` run, take its ready cells, skip those
   whose condition is false, and ask each column's steps (``steps.py``) for the
   next call of the rest;
3. ``scheduler.plan`` assigns them, once per kind of call with the hosts that
   take it (§22); they are leased in one transaction;
4. settle each run's status: finished, waiting (with the reason) or running,
   and tell the operator's webhook, if there is one, what changed.

Database calls run in one thread with its own connection.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import logging
import math
import os
import sqlite3
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TypeVar

from odt.config import permitted_models
from odt.contracts import (
    Assignment,
    ColumnSpec,
    CompletionRequest,
    CompletionResult,
    Outcome,
    Provider,
    ProviderError,
    ReadyCell,
    Target,
    Think,
)
from odt.db import repo_attempts as attempts
from odt.db import repo_cells as cells
from odt.db import repo_datasets as datasets
from odt.db import repo_fleet as fleet
from odt.db import repo_images as images
from odt.db import repo_projects as projects
from odt.db import repo_runs as runs
from odt.db import repo_votes as votes
from odt.db import write
from odt.db._common import now
from odt.domain import ParsedAnswer, cut_off_error, evaluate_condition
from odt.domain.extra import image_of
from odt.domain.schedule import not_started
from odt.engine import notify
from odt.engine.health import (
    PROBE_TIMEOUT_S,
    discover,
    make_host_provider,
    record_probe,
)
from odt.engine.retrieval import Lookups
from odt.engine.retry import (
    BAD_REQUEST_PAUSE_AT,
    CellStatus,
    apply_outcome,
    no_capacity_backoff_s,
)
from odt.engine.runs import (
    CHAT,
    HOST_KINDS,
    IMAGE,
    Clock,
    MachineChoice,
    assess_machine,
    build_prompt,
    default_data_dir,
    describe_wait,
    kinds_of,
    local_now,
    open_database,
    skip_value,
)
from odt.engine.scheduler import plan
from odt.engine.steps import (
    Call,
    CellState,
    Continue,
    Decision,
    Done,
    Failed,
    Kept,
    PrepareError,
    Steps,
    steps_for,
)
from odt.providers import DisallowedBackendError

log = logging.getLogger("odt.engine")

LOCK_FILENAME = "engine.lock"
TICK_S = 0.2
PROBE_INTERVAL_S = 10.0
#: A lease outlives the longest possible call by this much (§10).
LEASE_MARGIN_S = 30.0
#: How long a tick waits for an image server to take a cancel.
CANCEL_TIMEOUT_S = 5.0
#: How long to wait for the lock: a moment, so that somebody asking whether an
#: engine runs cannot make one fail to start.
LOCK_WAIT_S = 0.5
#: Cells beyond the free slots read per run and tick.
_READY_MARGIN = 16
#: Cells skipped per run and tick, so that a pause is never far away.
_SKIP_BUDGET = 500
#: How far a tick looks past ready cells that fit on no machine. A run whose
#: every prompt is too large must not make each tick read all of it.
_SCAN_LIMIT = 2000
_DB_TRIES = 5
_ACTIVE = ("running", "waiting")
#: The §10 outcomes of work a machine took and failed.
_FAILED_CALLS = (Outcome.INVALID, Outcome.TIMEOUT, Outcome.SERVER_ERROR)
#: That many in a row, with no answer in between, and the host is rested.
_REST_AFTER = 2

T = TypeVar("T")


class EngineBusy(RuntimeError):
    """Another engine holds this data directory."""


def engine_is_running(data_dir: Path | str | None = None) -> bool:
    """Whether an engine holds ``engine.lock``. Takes nothing and creates nothing."""
    directory = Path(data_dir) if data_dir is not None else default_data_dir()
    try:
        descriptor = os.open(directory / LOCK_FILENAME, os.O_RDONLY)
    except FileNotFoundError:
        return False
    try:
        # Shared: two processes asking at once do not mistake each other for an
        # engine, which holds the lock exclusively.
        fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(descriptor)
    return False


# --- what passes between the loop and the database thread ---------------------


@dataclass
class _InFlight:
    """One request that is out. ``replied``: its answer is being stored, so it
    must not be cancelled any more."""

    run_id: str
    host_id: str
    model: str
    task: asyncio.Task[None] | None = None
    replied: bool = False
    kind: str = CHAT


@dataclass
class _Backoff:
    occurrences: int = 0
    until: float = 0.0


@dataclass(frozen=True)
class _State:
    """The engine's memory, copied for one tick."""

    in_flight: dict[int, tuple[str, str, str, bool]]  # cell -> run, host, model, replied
    backing_off: frozenset[str]  # host ids
    failing: frozenset[str]  # host ids resting after failures in a row
    refused: frozenset[tuple[str, str]]  # (run id, host id): no_eligible_backend
    resting: frozenset[str]  # run ids not to scan again yet
    avoid: dict[int, tuple[str, ...]]
    active: dict[str, str]  # run id -> status, after the last tick
    last_model: dict[str, tuple[str, str]]  # host id -> run, model it was sent last


@dataclass(frozen=True)
class _Prepared:
    run: runs.Run
    steps: Steps
    state: CellState
    call: Call


@dataclass
class _RunWork:
    """What one tick found to do for one run."""

    run: runs.Run
    ready: list[ReadyCell] = field(default_factory=list)
    prepared: dict[int, _Prepared] = field(default_factory=dict)
    stalled: str | None = None
    """Set when cells are ready and no machine can take any of them."""
    scanned_far: bool = False
    """It took a long look to find that out: do not look again at once."""


@dataclass(frozen=True)
class _Launch:
    cell_id: int
    run_id: str
    host: fleet.Host
    machine: fleet.Machine | None  # None: a router chooses, and names it in the reply
    request: CompletionRequest
    steps: Steps
    state: CellState
    call: Call
    max_tries: int
    project_id: str


@dataclass(frozen=True)
class _Plan:
    launches: list[_Launch]
    cancel: list[int]
    hosts: list[fleet.Host]
    active: dict[str, str]  # run id -> status, after this tick
    skipped: int
    scanned_far: list[str]  # run ids
    notices: list[notify.Notice]
    index: bool = False
    """A reference file has passages to index now (§23)."""


@dataclass(frozen=True)
class _Reply:
    """How one call ended."""

    outcome: Outcome
    started_at: str
    elapsed_ms: int
    result: CompletionResult | None = None
    answer: ParsedAnswer | None = None
    error: str | None = None
    disallowed: str | None = None  # the machine that answered and was not allowed
    elsewhere: PrepareError | None = None
    """A request the call needed first failed: the call itself was not made."""
    cut_off: bool = False
    """The invalid reply stopped at the token limit (§7): not asked for again."""


# --- the engine ---------------------------------------------------------------


class Engine:
    """Runs every ``running`` run of a data directory.

    ``await run_until_idle()`` or ``await run_forever(stop)``. Both take the
    engine lock (raising :class:`EngineBusy`), release the leases a previous
    engine left behind and probe the hosts before the first tick. Call
    :meth:`acquire` first to fail early and keep the lock across calls.
    """

    def __init__(
        self,
        data_dir: Path | str | None = None,
        *,
        tick_s: float = TICK_S,
        probe_interval_s: float = PROBE_INTERVAL_S,
        probe_timeout_s: float = PROBE_TIMEOUT_S,
        provider_factory: Callable[[fleet.Host], Provider] = make_host_provider,
        webhook_url: str | None = None,
        steps_factory: Callable[[ColumnSpec], Steps] = steps_for,
        clock: Clock | None = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else default_data_dir()
        self.tick_s = tick_s
        self.probe_interval_s = probe_interval_s
        self.probe_timeout_s = probe_timeout_s
        self._provider_factory = provider_factory
        self._webhook = webhook_url or notify.webhook_url_from_env()
        self._steps_for = steps_factory
        self._clock = clock or local_now  # the time of day, for §24
        self._lock: int | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._conn: sqlite3.Connection | None = None
        self._reset()

    def _reset(self) -> None:
        self._in_flight: dict[int, _InFlight] = {}
        self._backoff: dict[str, _Backoff] = {}
        self._failing: dict[str, _Backoff] = {}
        self._refused: dict[tuple[str, str], float] = {}
        self._avoid: dict[int, set[str]] = {}
        self._resting: dict[str, float] = {}
        self._last_model: dict[str, tuple[str, str]] = {}
        self._bad_requests: dict[str, set[int]] = {}
        self._providers: dict[str, tuple[tuple[str, str, str], Provider]] = {}
        self._probes: dict[str, asyncio.Task[None]] = {}
        self._next_probe: dict[str, float] = {}
        self._active: dict[str, str] = {}
        self._posts: set[asyncio.Task[None]] = set()
        self._told_waiting: dict[str, float] = {}
        self._wake = asyncio.Event()
        self._lookups = Lookups(self.data_dir, self._provider, self._clock)
        self._lookups_failing: dict[str, _Backoff] = {}  # by run
        self._index_due = False

    # -- the lock ----------------------------------------------------------

    def acquire(self) -> None:
        """Take ``engine.lock``, or raise :class:`EngineBusy`."""
        if self._lock is not None:
            return
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor = os.open(self.data_dir / LOCK_FILENAME, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + LOCK_WAIT_S
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(descriptor)
                    raise EngineBusy("another engine is already running for this data") from None
                time.sleep(0.01)
        self._lock = descriptor

    def release(self) -> None:
        if self._lock is not None:
            os.close(self._lock)  # closing gives the lock back
            self._lock = None

    # -- running -----------------------------------------------------------

    async def run_until_idle(
        self,
        *,
        run_id: str | None = None,
        return_when_waiting: bool = False,
        stop: asyncio.Event | None = None,
    ) -> None:
        """Work until no run is ``running`` or ``waiting`` — or, with
        ``run_id``, until that run is neither.

        A ``waiting`` run is waited for, unless ``return_when_waiting``.
        """
        async with self._session():
            while not (stop is not None and stop.is_set()):
                progressed = await self._tick()
                if not progressed:
                    if self._is_idle(run_id, return_when_waiting):
                        return
                    await self._sleep(stop)

    async def run_forever(self, stop: asyncio.Event) -> None:
        """Work until ``stop`` is set. A failed tick is logged and retried."""
        async with self._session():
            while not stop.is_set():
                try:
                    progressed = await self._tick()
                except Exception:
                    log.exception("engine tick failed")
                    progressed = False
                if not progressed:
                    await self._sleep(stop)

    @contextlib.asynccontextmanager
    async def _session(self) -> AsyncIterator[None]:
        if self._executor is not None:
            raise RuntimeError("this engine is already running")
        held = self._lock is not None
        self.acquire()
        self._reset()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="odt-engine-db")
        try:
            await self._db(cells.release_all_leases)  # §10: start-up
            # A run already waiting is not news again after a restart.
            self._active = await self._db(_active_statuses)
            await self._probe_all()
            yield
        finally:
            try:
                await self._shutdown()
            finally:
                if not held:
                    self.release()

    async def _shutdown(self) -> None:
        """Abandon what is out, keep what has arrived, give the leases back."""
        tasks: list[asyncio.Task[None]] = list(self._probes.values())
        for probe in tasks:
            probe.cancel()
        abandoned: list[_InFlight] = []
        for entry in list(self._in_flight.values()):
            if entry.task is not None:
                if not entry.replied:
                    entry.task.cancel()
                    abandoned.append(entry)
                tasks.append(entry.task)
        await self._cancel_generations(abandoned)
        await asyncio.gather(*tasks, return_exceptions=True)
        await self._lookups.stop()
        if self._posts:  # "finished" is often the last thing an engine does
            _, late = await asyncio.wait(self._posts, timeout=notify.TIMEOUT_S)
            for post in late:
                post.cancel()
        assert self._executor is not None
        try:
            await self._db(cells.release_all_leases)
        finally:
            await asyncio.get_running_loop().run_in_executor(self._executor, self._close)
            self._executor.shutdown(wait=True)
            self._executor = None

    def _is_idle(self, run_id: str | None, return_when_waiting: bool) -> bool:
        if any(run_id in (None, entry.run_id) for entry in self._in_flight.values()):
            return False
        indexing = self._index_due or self._lookups.indexing
        if indexing and (run_id is None or run_id in self._active):
            return False  # a run that waits for its index can go on
        statuses = [s for rid, s in self._active.items() if run_id in (None, rid)]
        if return_when_waiting:
            return all(status == "waiting" for status in statuses)
        return not statuses

    async def _sleep(self, stop: asyncio.Event | None) -> None:
        """Until the next tick is due, a call ends or ``stop`` is set."""
        events = [self._wake] if stop is None else [self._wake, stop]
        waiters = [asyncio.ensure_future(event.wait()) for event in events]
        try:
            await asyncio.wait(waiters, timeout=self.tick_s, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for waiter in waiters:
                waiter.cancel()
        self._wake.clear()

    # -- the database thread -----------------------------------------------

    async def _db(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        """Run one database operation in the engine's database thread.

        An operation is one transaction or only reads, so one that finds the
        database locked beyond ``busy_timeout`` can simply run again.
        """
        return await asyncio.get_running_loop().run_in_executor(
            self._executor, self._call, operation
        )

    def _call(self, operation: Callable[[sqlite3.Connection], T]) -> T:
        if self._conn is None:
            self._conn = open_database(self.data_dir)
        for attempt in range(1, _DB_TRIES):
            try:
                return operation(self._conn)
            except sqlite3.OperationalError as error:
                if "locked" not in str(error) and "busy" not in str(error):
                    raise
                time.sleep(0.05 * attempt)
        return operation(self._conn)

    def _close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # -- health --------------------------------------------------------------

    def _provider(self, host: fleet.Host) -> Provider:
        signature = (host.kind, host.base_url, repr(sorted(host.settings.items())))
        cached = self._providers.get(host.id)
        if cached is None or cached[0] != signature:
            cached = (signature, self._provider_factory(host))
            self._providers[host.id] = cached
        return cached[1]

    async def _probe(self, host: fleet.Host) -> None:
        try:
            infos, error = await discover(self._provider(host), timeout_s=self.probe_timeout_s)
            await self._db(lambda conn: record_probe(conn, host.id, infos, error))
        except Exception:
            log.exception("probe of host %s could not be recorded", host.id)

    async def _probe_all(self) -> None:
        hosts = [host for host in await self._db(fleet.list_hosts) if host.enabled]
        due = time.monotonic() + self.probe_interval_s
        self._next_probe = {host.id: due for host in hosts}
        await asyncio.gather(*(self._probe(host) for host in hosts))

    def _start_probes(self, hosts: list[fleet.Host]) -> None:
        """Every ``probe_interval_s``, and at once for a host not seen before.
        Probes run beside the ticks: a dead host must not hold up the others."""
        moment = time.monotonic()
        for host in hosts:
            running = self._probes.get(host.id)
            if not host.enabled or (running is not None and not running.done()):
                continue
            if moment >= self._next_probe.get(host.id, 0.0):
                self._next_probe[host.id] = moment + self.probe_interval_s
                self._probes[host.id] = asyncio.create_task(self._probe(host))

    # -- one tick ------------------------------------------------------------

    async def _tick(self) -> bool:
        """One round. True when something moved, so the next is due at once."""
        planned = await self._db(partial(self._plan_tick, state=self._state()))
        abandoned: list[_InFlight] = []
        for cell_id in planned.cancel:
            entry = self._in_flight.get(cell_id)
            if entry is not None and entry.task is not None and not entry.replied:
                entry.task.cancel()
                abandoned.append(entry)
        await self._cancel_generations(abandoned)
        for launch in planned.launches:
            entry = _InFlight(
                launch.run_id, launch.host.id, launch.request.model, kind=launch.call.kind
            )
            self._in_flight[launch.cell_id] = entry
            self._last_model[launch.host.id] = (launch.run_id, launch.request.model)
            entry.task = asyncio.create_task(self._run_call(launch, entry))
            entry.task.add_done_callback(partial(self._finished, launch.cell_id, entry))
        for run_id in planned.scanned_far:
            self._resting[run_id] = time.monotonic() + self.probe_interval_s
        self._start_probes(planned.hosts)
        self._send(planned.notices)
        self._active = planned.active
        self._index_due = planned.index
        if planned.index:
            self._lookups.start(self._db)
        return bool(planned.launches or planned.skipped)

    async def _cancel_generations(self, entries: list[_InFlight]) -> None:
        """An image server goes on generating when its caller leaves, so it is
        told to stop (§22). Only a host with one of these generations in flight
        is told. Before anything new is sent there."""
        for host_id in sorted({e.host_id for e in entries if e.kind == IMAGE}):
            cached = self._providers.get(host_id)
            cancel = getattr(cached[1], "cancel", None) if cached else None
            if cancel is None:
                continue
            try:
                await asyncio.wait_for(cancel(), CANCEL_TIMEOUT_S)
            except Exception as failure:  # best effort: the server may be gone
                log.warning("host %s was not told to cancel: %s", host_id, type(failure).__name__)

    def _state(self) -> _State:
        moment = time.monotonic()
        return _State(
            in_flight={
                cell_id: (e.run_id, e.host_id, e.model, e.replied)
                for cell_id, e in self._in_flight.items()
            },
            backing_off=frozenset(h for h, b in self._backoff.items() if b.until > moment),
            failing=frozenset(h for h, b in self._failing.items() if b.until > moment),
            refused=frozenset(key for key, until in self._refused.items() if until > moment),
            resting=frozenset(r for r, until in self._resting.items() if until > moment),
            avoid={cell_id: tuple(sorted(m)) for cell_id, m in self._avoid.items()},
            active=dict(self._active),
            last_model=dict(self._last_model),
        )

    def _send(self, notices: list[notify.Notice]) -> None:
        """Post each notice beside the ticks: a slow webhook holds up nothing."""
        for item in notices:
            if item.body["event"] == "waiting":
                moment = time.monotonic()
                if moment < self._told_waiting.get(item.run_id, 0.0):
                    continue
                self._told_waiting[item.run_id] = moment + notify.WAITING_QUIET_S
            assert self._webhook is not None
            post = asyncio.create_task(notify.post(self._webhook, item.body))
            self._posts.add(post)
            post.add_done_callback(self._posts.discard)

    def _finished(self, cell_id: int, entry: _InFlight, task: asyncio.Task[None]) -> None:
        if self._in_flight.get(cell_id) is entry:
            del self._in_flight[cell_id]
        if not task.cancelled() and (failure := task.exception()) is not None:
            # The cell is still leased; the next tick gives it back.
            log.error("the call for cell %s was lost: %s", cell_id, type(failure).__name__)
        self._wake.set()

    # -- planning (database thread) ------------------------------------------

    def _plan_tick(self, conn: sqlite3.Connection, state: _State) -> _Plan:
        hosts = {host.id: host for host in fleet.list_hosts(conn)}
        machines = {m.id: m for m in fleet.list_machines(conn) if m.host_id in hosts}
        active = runs.list_runs_by_status(conn, _ACTIVE, arenas=True)
        cancel = self._reconcile_leases(conn, active, state)

        busy = Counter(
            _kind_of_host(hosts.get(host_id)) for _, host_id, _, _ in state.in_flight.values()
        )
        wanted = {
            kind: max(0, _capacity(_of_kind(hosts, kind), machines) - busy[kind])
            for kind in HOST_KINDS
        }
        skipped = 0
        work: list[_RunWork] = []
        moment = self._clock()
        for run in active:
            found, run_skipped = self._collect_run(
                conn, run, hosts, machines, state, wanted, moment
            )
            work.append(found)
            skipped += run_skipped

        ready = [cell for item in work for cell in item.ready]
        prepared = {cell_id: p for item in work for cell_id, p in item.prepared.items()}
        launches: list[_Launch] = []
        assignments: list[Assignment] = []
        for kind in HOST_KINDS:  # §22: each kind of call has its own hosts
            of_kind = [cell for cell in ready if prepared[cell.cell_id].call.kind == kind]
            if of_kind:
                targets = _targets(_of_kind(hosts, kind), machines, of_kind, state)
                assignments += plan(of_kind, _rest(targets, state.failing))
        if assignments:
            with write(conn):
                for assignment in assignments:
                    launch = _lease(conn, assignment, prepared[assignment.cell_id], hosts, machines)
                    if launch is not None:
                        launches.append(launch)

        for item in work:
            _settle(conn, item)
        statuses = _active_statuses(conn)
        far = [item.run.id for item in work if item.scanned_far]
        notices: list[notify.Notice] = []
        if self._webhook:
            notices = _notices(conn, state.active, {run.id for run in active}, statuses)
        return _Plan(
            launches,
            cancel,
            list(hosts.values()),
            statuses,
            skipped,
            far,
            notices,
            index=self._lookups.due(conn),
        )

    def _reconcile_leases(
        self, conn: sqlite3.Connection, active: list[runs.Run], state: _State
    ) -> list[int]:
        """Which requests to abandon: their cell was taken back (stop, or stop
        and resume). And give back leases nobody is working on."""
        watched = {run.id for run in active} | {entry[0] for entry in state.in_flight.values()}
        leased: set[int] = set()
        for run_id in watched:
            leased |= cells.leased_cell_ids(conn, run_id)
        for cell_id in leased - state.in_flight.keys():
            cells.requeue_cell(conn, cell_id)
        return [
            cell_id
            for cell_id, (_, _, _, replied) in state.in_flight.items()
            if not replied and cell_id not in leased
        ]

    def _collect_run(
        self,
        conn: sqlite3.Connection,
        run: runs.Run,
        hosts: dict[str, fleet.Host],
        machines: dict[str, fleet.Machine],
        state: _State,
        wanted: dict[str, int],
        moment: datetime,
    ) -> tuple[_RunWork, int]:
        """:meth:`_collect` once per kind of column, so that cells waiting for a
        busy image server do not hide those a chat host could take now."""
        kinds = {column_id: kinds_of(spec) for column_id, _, spec in run.snapshot.columns}
        merged = _RunWork(run)
        merged.stalled = not_started(run.start_after, moment) or self._lookups.blocked(
            conn, run, hosts, machines
        )
        if merged.stalled is not None:
            return merged, 0
        skipped = 0
        for calls in dict.fromkeys(kinds.values()):
            group = (
                None
                if len(set(kinds.values())) == 1
                else {column_id for column_id, k in kinds.items() if k == calls}
            )
            # A column with calls of two kinds (§22's check) has room for either.
            room = sum(wanted[kind] for kind in calls)
            found, count = self._collect(
                conn, run, hosts, machines, state, room, calls[0], group, moment
            )
            skipped += count
            merged.ready += found.ready
            merged.prepared |= found.prepared
            merged.stalled = merged.stalled or found.stalled
            merged.scanned_far = merged.scanned_far or found.scanned_far
        if merged.ready:  # something moves: the run is not waiting
            merged.stalled, merged.scanned_far = None, False
        return merged, skipped

    def _collect(
        self,
        conn: sqlite3.Connection,
        run: runs.Run,
        hosts: dict[str, fleet.Host],
        machines: dict[str, fleet.Machine],
        state: _State,
        wanted: int,
        kind: str,
        group: set[str] | None,
        moment: datetime,
    ) -> tuple[_RunWork, int]:
        """The ready cells of the columns in ``group`` (None: all) with their
        next calls and usable machines; ``kind`` is that of their first call.

        Cells whose condition is false are skipped here, without a call.
        """
        work = _RunWork(run)
        in_flight = any(entry[0] == run.id for entry in state.in_flight.values())
        if run.id in state.resting or (in_flight and not wanted):
            return work, 0
        dataset = datasets.get_dataset(conn, run.dataset_id)
        project = projects.get(conn, run.project_id)
        if dataset is None or project is None:
            return work, 0

        assessed: dict[tuple[str, tuple[str, ...]], list[MachineChoice]] = {}

        def choices_for(models: tuple[str, ...] | None, kind: str) -> list[MachineChoice]:
            """Every machine for a ``kind`` of call of ``models``; None: whatever model."""
            key = (kind, models if models is not None else ())
            if key not in assessed:
                found = [
                    assess_machine(
                        machine,
                        hosts[machine.host_id],
                        models=machine.models if models is None else models,
                        run_machines=run.snapshot.machine_ids or None,
                        project_machines=project.allowed_machines,
                        moment=moment,
                    )
                    for machine in machines.values()
                    if hosts[machine.host_id].kind in HOST_KINDS[kind]
                ]
                assessed[key] = [
                    replace(choice, reason="its router answered no_eligible_backend")
                    if choice.usable
                    and (run.id, machines[choice.machine_id].host_id) in state.refused
                    else choice
                    for choice in found
                ]
            return assessed[key]

        def usable_for(models: tuple[str, ...] | None, kind: str) -> list[fleet.Machine]:
            return [machines[c.machine_id] for c in choices_for(models, kind) if c.usable]

        column_steps = [self._steps_for(spec) for _, _, spec in run.snapshot.columns]
        multi_call = any(steps.multi_call for steps in column_steps)
        # A column that makes several calls may use other models than the run's,
        # and an image column names its own.
        own = multi_call or kind == IMAGE
        first = _image_models(run) if kind == IMAGE else run.snapshot.models
        if multi_call:
            open_ = [m for each in HOST_KINDS for m in usable_for(None, each)]
        else:
            open_ = usable_for(None if own else run.snapshot.models, kind)
        sticky = {model for run_id, model in state.last_model.values() if own and run_id == run.id}
        positions = {column_id: i for i, (column_id, _, _) in enumerate(run.snapshot.columns)}
        skipped = 0
        limit = wanted + _READY_MARGIN
        rows: dict[int, dict[str, str]] = {}
        unserved: tuple[str, ...] = ()
        unserved_kind = kind
        unlooked: dict[int, str] = {}  # position -> why nothing can be looked up
        while True:
            work.ready.clear()
            work.prepared.clear()
            found = cells.ready_pending_cells(conn, run.id, limit=limit, column_ids=group)
            candidates: list[tuple[cells.Cell, int, dict[str, str], dict[str, cells.RowCell]]] = []
            skipped_now = 0
            for cell in found:
                if cell.id in state.in_flight:
                    continue
                position = positions[cell.column_id]
                condition = run.snapshot.columns[position][2].condition
                if condition is None and not open_:
                    continue
                if cell.row_idx not in rows:
                    rows[cell.row_idx] = datasets.get_rows(
                        conn, dataset.id, offset=cell.row_idx, limit=1
                    )[0][1]
                row = rows[cell.row_idx]
                outputs = {c.column_id: c for c in cells.row_cells(conn, run.id, cell.row_idx)}
                if condition is not None:
                    values = dict(row)
                    for column_id, _, spec in run.snapshot.columns[:position]:
                        earlier = outputs.get(column_id)
                        if earlier is not None:
                            values[spec.name] = earlier.effective_value or ""
                    if not evaluate_condition(condition, values):
                        if cells.mark_skipped(conn, cell.id, value=skip_value(condition)):
                            skipped_now += 1
                        continue
                candidates.append((cell, position, row, outputs))
            if skipped_now:
                skipped += skipped_now
                if skipped >= _SKIP_BUDGET:
                    return work, skipped
                continue  # skipping may have made more cells ready

            too_large = largest = given_up = 0
            # Only a column of several calls has votes, or an escalation.
            ids = [c[0].id for c in candidates]
            progress = votes.progress(conn, ids) if multi_call else {}
            pictures = images.of_cells(conn, ids) if multi_call else {}
            for cell, position, row, outputs in candidates:
                if not open_:
                    break
                steps = column_steps[position]
                made, escalated = progress.get(cell.id, ((), False))
                cell_state = CellState(
                    run.snapshot,
                    position,
                    tuple(dataset.columns),
                    row,
                    outputs,
                    made,
                    escalated,
                    build=build_prompt,
                    tries=cell.tries,
                    seed=cell.seed,
                    images=tuple(pictures.get(cell.id, ())),
                    project_id=run.project_id,
                    data_dir=self.data_dir,
                )
                call = steps.next_call(cell_state)
                if call.refused is not None:
                    given_up += _give_up_unsent(conn, run.id, cell, steps, cell_state, call)
                    continue
                usable = usable_for(call.models, call.kind)
                if not usable:
                    unserved, unserved_kind = call.models, call.kind
                    continue
                # I4: what may not be sent is not offered to the scheduler, nor to a router.
                # Cloud tags are Ollama's (§15): an image server's models are its own.
                if call.kind == CHAT:
                    call = replace(call, models=permitted_models(call.models))
                if position in unlooked:
                    continue
                grounded = self._lookups.ground(
                    conn, run, project, steps, cell_state, call, hosts, machines
                )
                if isinstance(grounded, str):
                    unlooked[position] = grounded
                    continue
                call = grounded
                characters = sum(len(message["content"]) for message in call.messages)
                characters += call.reserve_chars
                tokens = math.ceil(characters / 3.5) + call.max_tokens
                fits = tuple(
                    m.id for m in usable if m.context_length is None or m.context_length >= tokens
                )
                if not fits:
                    if tokens > too_large:
                        too_large = tokens
                        largest = max(m.context_length or 0 for m in usable)
                    continue
                work.prepared[cell.id] = _Prepared(run, steps, cell_state, call)
                work.ready.append(
                    ReadyCell(
                        cell_id=cell.id,
                        run_id=run.id,
                        priority=run.priority,
                        row_idx=cell.row_idx,
                        position=position,
                        models=call.models,
                        machine_ids=fits,
                        est_tokens=tokens,
                        avoid=state.avoid.get(cell.id, ()),
                    )
                )
            if given_up:
                skipped += given_up
                if skipped >= _SKIP_BUDGET:
                    return work, skipped
                continue  # others may be ready, or behind these in the queue
            # Look further while nothing fits, or while no cell read so far
            # wants the model a server has loaded for this run (§19).
            missing = any(all(model not in cell.models for cell in work.ready) for model in sticky)
            enough = bool(work.ready) and not missing
            if enough or not open_ or len(found) < limit or limit >= _SCAN_LIMIT:
                break
            limit = min(limit * 4, _SCAN_LIMIT)

        if found and not work.ready and not in_flight:
            looked_far = limit > wanted + _READY_MARGIN
            if not open_:
                work.stalled = describe_wait(choices_for(first, kind), kind)
            elif unserved:  # names the model no usable machine has
                work.scanned_far = looked_far
                work.stalled = describe_wait(choices_for(unserved, unserved_kind), unserved_kind)
            elif unlooked:
                work.scanned_far = looked_far
                work.stalled = next(iter(unlooked.values()))
            elif too_large:
                work.scanned_far = looked_far
                work.stalled = (
                    f"a cell needs about {too_large} tokens and the largest context of a"
                    f" usable machine is {largest}; use a machine or model with a larger one"
                )
        return work, skipped

    # -- one call ------------------------------------------------------------

    async def _run_call(self, launch: _Launch, entry: _InFlight) -> None:
        """Send one request and record how it ended. Cancelled: record nothing."""
        request, call = launch.request, launch.call
        started_at = now()
        clock = time.monotonic()
        result: CompletionResult | None = None
        parsed: ParsedAnswer | None = None
        kept: Kept | None = None
        error = disallowed = None
        elsewhere: PrepareError | None = None
        cut: str | None = None
        try:
            provider = self._provider(launch.host)
            # The provider's timeouts are per socket read. This one bounds the
            # whole call, so that a lease never ends under a live request.
            async with asyncio.timeout(request.timeout_s):
                if call.prepare is not None:
                    call = await call.prepare()
                    request = replace(
                        request, messages=call.messages, schema=call.schema, images=call.images
                    )
                    launch = replace(launch, call=call)
                result = await provider.complete(request)
            parsed = call.parse(result)
            outcome, error = parsed.outcome, parsed.error or None
            if outcome is Outcome.INVALID and call.kind == CHAT:
                cut = cut_off_error(result, request.max_tokens, request.think)
                error = cut or error
        except DisallowedBackendError as failure:  # before ProviderError: it is one
            outcome, error, disallowed = failure.outcome, str(failure), failure.backend
        except PrepareError as failure:  # likewise
            outcome, error, elsewhere = failure.outcome, str(failure), failure
        except ProviderError as failure:
            outcome, error = failure.outcome, str(failure)
        except TimeoutError:
            outcome = Outcome.TIMEOUT
            error = f"timeout: no complete reply within {request.timeout_s:g} s"
        except Exception as failure:
            # The message of an unexpected exception may quote a row: not logged.
            log.error("the call for cell %s raised %s", launch.cell_id, type(failure).__name__)
            outcome = Outcome.SERVER_ERROR
            error = f"unexpected {type(failure).__name__}"
        entry.replied = True
        if outcome is Outcome.OK and call.keep is not None:
            assert result is not None and parsed is not None
            try:
                kept = await asyncio.to_thread(
                    call.keep, result, self.data_dir, launch.project_id
                )
                parsed = replace(parsed, value=kept.value)
            except Exception as failure:  # nothing was stored, so nothing is claimed (I1)
                log.error(
                    "the result of cell %s could not be kept: %s",
                    launch.cell_id,
                    type(failure).__name__,
                )
                outcome = Outcome.SERVER_ERROR
                error = f"the result could not be stored: {type(failure).__name__}"
        reply = _Reply(
            outcome=outcome,
            started_at=started_at,
            elapsed_ms=int((time.monotonic() - clock) * 1000),
            result=result,
            answer=parsed,
            error=error,
            disallowed=disallowed,
            elsewhere=elsewhere,
            cut_off=cut is not None,
        )
        streak, occurrences = self._remember(launch, reply)
        try:
            avoid = await self._db(
                partial(
                    _record,
                    launch=launch,
                    reply=reply,
                    streak=streak,
                    occurrences=occurrences,
                    kept=kept,
                )
            )
        except sqlite3.OperationalError:
            if kept is not None:
                kept.discard()
            raise  # the database's trouble, not this reply's: the cell is asked again
        except Exception as failure:
            if kept is not None:
                kept.discard()
            # Asking again would fail the same way for ever: fail the cell (I1).
            kind = type(failure).__name__
            log.error("the reply for cell %s could not be stored: %s", launch.cell_id, kind)
            message = f"the reply could not be stored: {kind}"
            await self._db(lambda conn: cells.fail_cell(conn, launch.cell_id, error=message))
            return
        if kept is not None and not kept.recorded:  # the cell was no longer leased
            kept.discard()
        if avoid is not None:
            self._avoid.setdefault(launch.cell_id, set()).add(avoid)
        elif reply.outcome is Outcome.OK:
            self._avoid.pop(launch.cell_id, None)

    def _remember(self, launch: _Launch, reply: _Reply) -> tuple[int, int]:
        """Update what §10 keeps between calls; ``(bad-request streak, how many
        ``no_capacity`` in a row for this host)``."""
        outcome, host_id, moment = reply.outcome, launch.host.id, time.monotonic()
        if reply.disallowed is not None:
            return 0, 1
        if reply.elsewhere is not None:
            return self._remember_lookup(launch.run_id, launch.cell_id, reply.elsewhere), 1
        if launch.call.sources is not None:
            self._lookups_failing.pop(launch.run_id, None)

        occurrences = 1
        if outcome is Outcome.NO_CAPACITY:
            backoff = self._backoff.setdefault(host_id, _Backoff())
            if moment >= backoff.until:  # requests sent together count once
                backoff.occurrences += 1
                backoff.until = moment + no_capacity_backoff_s(backoff.occurrences)
            occurrences = backoff.occurrences
        else:
            self._backoff.pop(host_id, None)

        if outcome is Outcome.OK:
            self._failing.pop(host_id, None)
        elif outcome in _FAILED_CALLS and not reply.cut_off:  # not the machine's fault
            failing = self._failing.setdefault(host_id, _Backoff())
            if moment >= failing.until:  # requests sent together count once
                failing.occurrences += 1
                if failing.occurrences >= _REST_AFTER:
                    failing.until = moment + no_capacity_backoff_s(failing.occurrences - 1)

        if outcome is Outcome.NO_ELIGIBLE_MACHINE:
            self._refused[launch.run_id, host_id] = moment + self.probe_interval_s
        if outcome is Outcome.UNREACHABLE:  # unhealthy until the next probe says otherwise
            self._next_probe[host_id] = moment + self.probe_interval_s

        streak = 0
        if outcome is Outcome.BAD_REQUEST:
            streak = self._rejected(launch.run_id, launch.cell_id)
        elif outcome is Outcome.OK or outcome in _FAILED_CALLS:
            self._bad_requests.pop(launch.run_id, None)
        return streak, occurrences

    def _rejected(self, run_id: str, cell_id: int) -> int:
        """How many different cells in a row, this one included, were rejected."""
        rejected = self._bad_requests.setdefault(run_id, set())
        rejected.add(cell_id)
        streak = len(rejected)
        if streak >= BAD_REQUEST_PAUSE_AT:
            del self._bad_requests[run_id]  # count afresh after a resume
        return streak

    def _remember_lookup(self, run_id: str, cell_id: int, failure: PrepareError) -> int:
        """A lookup failed, so the call was not made and the host that was to
        take it is neither backed off nor blamed. The run rests a moment, else a
        failing embedding server would use up the tries of cell after cell.
        Returns the bad-request streak."""
        moment = time.monotonic()
        if failure.outcome in (Outcome.NO_CAPACITY, Outcome.TIMEOUT, Outcome.SERVER_ERROR):
            failing = self._lookups_failing.setdefault(run_id, _Backoff())
            if moment >= failing.until:  # requests sent together count once
                failing.occurrences += 1
                failing.until = moment + no_capacity_backoff_s(failing.occurrences)
                self._resting[run_id] = failing.until
        if failure.outcome is Outcome.BAD_REQUEST and failure.systemic:
            return self._rejected(run_id, cell_id)
        return 0


def _of_kind(hosts: dict[str, fleet.Host], kind: str) -> dict[str, fleet.Host]:
    """The hosts that take a ``kind`` of call."""
    return {host_id: host for host_id, host in hosts.items() if host.kind in HOST_KINDS[kind]}


def _kind_of_host(host: fleet.Host | None) -> str:
    return IMAGE if host is not None and host.kind in HOST_KINDS[IMAGE] else CHAT


def _image_models(run: runs.Run) -> tuple[str, ...]:
    """The models the image columns of a run name."""
    found = (image_of(spec) for _, _, spec in run.snapshot.columns)
    return tuple(dict.fromkeys(image.model for image in found if image is not None))


def _capacity(hosts: dict[str, fleet.Host], machines: dict[str, fleet.Machine]) -> int:
    """How many requests could be out at once."""
    return sum(
        m.slots
        for m in machines.values()
        if m.trusted
        and m.healthy
        and not m.drained
        and m.host_id in hosts
        and hosts[m.host_id].enabled
    )


def _sticky_model(
    host_id: str, machine_ids: set[str], ready: list[ReadyCell], state: _State
) -> str | None:
    """The model an idle ``ollama`` host ran last, while a ready cell that may
    use it needs that model and none has a higher priority (§19): else a server
    with one slot reloads a model between every two calls."""
    last = state.last_model.get(host_id)
    if last is None:
        return None
    here = [cell for cell in ready if machine_ids.intersection(cell.machine_ids)]
    needing = [cell.priority for cell in here if last[1] in cell.models]
    if not needing or max(cell.priority for cell in here) > max(needing):
        return None
    return last[1]


def _targets(
    hosts: dict[str, fleet.Host],
    machines: dict[str, fleet.Machine],
    ready: list[ReadyCell],
    state: _State,
) -> list[Target]:
    """One target per host that could take one of the ready cells (§10)."""
    wanted = {machine_id for cell in ready for machine_id in cell.machine_ids}
    called = dict.fromkeys(tag for cell in ready for tag in cell.models)
    targets: list[Target] = []
    for host in hosts.values():
        mine = [m for m in machines.values() if m.host_id == host.id and m.id in wanted]
        if not mine:
            continue
        busy = [model for _, host_id, model, _ in state.in_flight.values() if host_id == host.id]
        slots = sum(m.slots for m in mine) if host.kind == "router" else mine[0].slots
        free = 0 if host.id in state.backing_off else max(0, slots - len(busy))
        contexts = [m.context_length for m in mine if m.context_length is not None]
        served = {tag for m in mine for tag in m.models}
        busy_model = busy[0] if busy and host.kind != "router" else None
        if not busy and host.kind != "router":
            sticky = _sticky_model(host.id, {m.id for m in mine}, ready, state)
            busy_model = sticky if sticky in served else None
        targets.append(
            Target(
                host_id=host.id,
                machine_ids=tuple(m.id for m in mine),
                free_slots=free,
                in_flight=len(busy),
                models=tuple(tag for tag in called if tag in served),
                # Cells already name only machines they fit on.
                context_length=max(contexts) if len(contexts) == len(mine) else None,
                busy_model=busy_model,
            )
        )
    return targets


def _rest(targets: list[Target], failing: frozenset[str]) -> list[Target]:
    """A host that keeps failing gets nothing for a while (2 s doubling to 30 s).

    §10 rule 5 avoids a machine for a cell only while another has a free slot,
    so one that fails at once is nearly always the free one, and would use up
    the tries of cell after cell. Resting it leaves those cells for the others.
    When every target is failing there is nothing to save them for.
    """
    if all(target.host_id in failing for target in targets):
        return targets
    return [
        replace(target, free_slots=0) if target.host_id in failing else target
        for target in targets
    ]


def _lease(
    conn: sqlite3.Connection,
    assignment: Assignment,
    prepared: _Prepared,
    hosts: dict[str, fleet.Host],
    machines: dict[str, fleet.Machine],
) -> _Launch | None:
    """Lease one assigned cell and build its request."""
    run, call = prepared.run, prepared.call
    host = hosts[assignment.host_id]
    allowed = [machines[machine_id] for machine_id in assignment.allow_machine_ids]
    model = assignment.model
    machine: fleet.Machine | None = allowed[0]
    allow_machines: tuple[str, ...] | None = None
    allow_models: tuple[str, ...] | None = None
    if host.kind == "router":
        served = {tag for m in allowed for tag in m.models}
        if model not in served:  # the target's tag is on a machine of another run
            model = next(tag for tag in call.models if tag in served)
        machine = allowed[0] if len(allowed) == 1 else None
        allow_machines = tuple(m.name for m in allowed)
        allow_models = call.models
    timeout_s = max(run.snapshot.timeout_s, call.timeout_s or 0.0)
    leased = cells.lease(
        conn,
        run.id,
        assignment.cell_id,
        lease_seconds=timeout_s + LEASE_MARGIN_S,
        machine_id=machine.id if machine else None,
        machine_name=machine.name if machine else None,
    )
    if leased is None:  # paused, stopped or taken since it was read
        return None
    request = CompletionRequest(
        model=model,
        messages=call.messages,
        schema=call.schema,
        think=call.think,
        max_tokens=call.max_tokens,
        temperature=call.temperature,
        timeout_s=timeout_s,
        allow_machines=allow_machines,
        allow_models=allow_models,
        images=call.images,
    )
    return _Launch(
        assignment.cell_id,
        run.id,
        host,
        machine,
        request,
        prepared.steps,
        prepared.state,
        call,
        run.snapshot.max_tries,
        run.project_id,
    )


def _active_statuses(conn: sqlite3.Connection) -> dict[str, str]:
    found = runs.list_runs_by_status(conn, _ACTIVE, arenas=True)
    return {run.id: run.status for run in found}


def _notices(
    conn: sqlite3.Connection,
    before: dict[str, str],
    active: set[str],
    after: dict[str, str],
) -> list[notify.Notice]:
    """What to tell about the runs that are no longer as the last tick left them."""
    found: list[notify.Notice] = []
    for run_id in sorted(before.keys() | active):
        if before.get(run_id) == after.get(run_id, ""):
            continue
        run = runs.get_run(conn, run_id)
        if run is None or run.status == before.get(run_id):
            continue
        made = notify.notice(conn, run)
        if made is not None:
            found.append(made)
    return found


def _settle(conn: sqlite3.Connection, work: _RunWork) -> None:
    """Move a ``running``/``waiting`` run to what is now true of it (§6).

    Another process may have paused or stopped it meanwhile: every change
    expects the run to be ``running`` or ``waiting`` still.
    """
    run = work.run
    if not cells.has_status(conn, run.id, "leased"):
        if _finish_if_over(conn, run.id):
            return
        if work.stalled is not None:
            if (run.status, run.wait_reason) != ("waiting", work.stalled):
                runs.set_status(conn, run.id, "waiting", wait_reason=work.stalled, expected=_ACTIVE)
                log.info("run %s is waiting", run.id)
            return
    if run.status == "waiting" and (work.ready or cells.has_status(conn, run.id, "leased")):
        runs.set_status(conn, run.id, "running", expected=("waiting",))


def _finish_if_over(conn: sqlite3.Connection, run_id: str) -> bool:
    """Nothing ready or leased: finished, with errors when a cell failed."""

    def over() -> bool:
        return not cells.has_status(conn, run_id, "leased") and not cells.ready_pending_cells(
            conn, run_id, limit=1
        )

    if not over():
        return False
    with write(conn):  # look again with the lock: a re-run or a retry may race
        if not over():
            return False
        failed = cells.has_status(conn, run_id, "failed")
        if not failed and cells.has_status(conn, run_id, "pending"):
            return False
        status = "finished_with_errors" if failed else "finished"
        if runs.set_status(conn, run_id, status, finished_at=now(), expected=_ACTIVE):
            log.info("run %s is %s", run_id, status)
    return True


# --- recording (database thread) ----------------------------------------------


def _apply(
    conn: sqlite3.Connection,
    cell_id: int,
    decision: Decision,
    by: votes.Provenance | None,
    *,
    tries: int,
) -> None:
    """Write what the steps decided for a leased cell. ``by`` made the answer
    just given; None when the call gave none."""
    match decision:
        case Continue():
            votes.record_and_requeue(
                conn, cell_id, ballot=decision.vote, by=by, escalate=decision.escalate
            )
            if decision.also is not None:
                decision.also(conn)
        case Done():
            source = decision.source.provenance if decision.source is not None else by
            if source is None:  # a value of unknown origin is not stored (I3)
                cells.fail_cell(conn, cell_id, error="no call gave this answer", tries=tries)
                return
            votes.finish(
                conn,
                cell_id,
                value=decision.value,
                explanation=decision.explanation,
                flag=decision.flag,
                by=source,
                tries=tries,
                ballot=decision.vote if by is not None else None,
                ballot_by=by,
            )
            if decision.also is not None:
                decision.also(conn)
        case Failed():
            cells.fail_cell(conn, cell_id, error=decision.error, tries=tries)


def _give_up_unsent(
    conn: sqlite3.Connection,
    run_id: str,
    cell: cells.Cell,
    steps: Steps,
    state: CellState,
    call: Call,
) -> bool:
    """End a cell whose next call cannot be made (§19: given up). Nothing was
    sent, so there is no attempt and no machine. True when it was ended."""
    assert call.refused is not None
    with write(conn):
        if cells.lease(conn, run_id, cell.id, lease_seconds=LEASE_MARGIN_S) is None:
            return False
        _apply(conn, cell.id, steps.on_given_up(state, call, call.refused), None, tries=cell.tries)
    return True


def _record(
    conn: sqlite3.Connection,
    *,
    launch: _Launch,
    reply: _Reply,
    streak: int,
    occurrences: int,
    kept: Kept | None = None,
) -> str | None:
    """Store the attempt and the cell in one transaction (§10).

    A reply for a cell that is no longer leased is ignored. Returns the machine
    this cell should avoid next time, if any. ``kept`` is recorded with an
    answer that is stored, and marked so.
    """
    if kept is not None:
        kept.recorded = False
    with write(conn):
        try:
            cell = cells.get_cell(conn, launch.cell_id)
        except KeyError:  # the project was deleted
            return None
        if cell.status != "leased":
            return None
        host, result = launch.host, reply.result
        # A call that was never made names no machine: none is avoided or blamed.
        machine = launch.machine if reply.elsewhere is None else None
        if result is not None and host.kind == "router":
            found = fleet.list_machines(conn, host.id)
            machine = next((m for m in found if m.name == result.served_by), None)
        outcome, error = reply.outcome, reply.error
        if outcome is Outcome.OK and machine is None:
            outcome = Outcome.SERVER_ERROR
            error = "answered by a machine that is not recorded for this host"

        # §27: only a call that asked for thinking keeps it. A model told not to
        # think may send reasoning all the same.
        asked = launch.request.think is not Think.OFF
        thought = result if result is not None and asked and result.thinking else None

        def attempt(outcome: Outcome, error: str | None) -> None:
            attempts.record_attempt(
                conn,
                cell_id=launch.cell_id,
                host_id=host.id,
                model=result.model if result else launch.request.model,
                started_at=reply.started_at,
                outcome=outcome,
                served_by=reply.disallowed
                or (result.served_by if result else machine.name if machine else None),
                elapsed_ms=result.elapsed_ms if result else reply.elapsed_ms,
                error=error,
                prompt_tokens=result.prompt_tokens if result else None,
                completion_tokens=result.completion_tokens if result else None,
                thinking=thought.thinking if thought else None,
                thinking_chars=thought.thinking_chars if thought else None,
            )

        if reply.disallowed is not None:  # I4 (§9): discard, pause, say so
            cells.requeue_cell(conn, launch.cell_id, error=error)
            attempt(outcome, error)
            reason = (
                f"the router {host.name} answered from machine {reply.disallowed!r}, which this"
                " run does not allow. The answer was thrown away. Check that the router honours"
                " X-Fleet-Allow, then resume."
            )
            runs.set_status(conn, launch.run_id, "paused", wait_reason=reason, expected=_ACTIVE)
            log.error(
                "run %s paused: host %s answered from a machine that is not allowed",
                launch.run_id,
                host.id,
            )
            return None

        # What the steps decide from is read again: it is the database's (I6).
        made, escalated = votes.progress(conn, [launch.cell_id])[launch.cell_id]
        pictured = tuple(images.of_cells(conn, [launch.cell_id]).get(launch.cell_id, ()))
        state = replace(launch.state, votes=made, escalated=escalated, images=pictured)
        if outcome is Outcome.OK:
            assert result is not None and machine is not None and reply.answer is not None
            by = votes.Provenance(
                machine.id,
                machine.name,
                result.model,
                result.prompt_tokens,
                result.completion_tokens,
                result.elapsed_ms,
            )
            said = launch.steps.on_answer(state, launch.call, reply.answer)
            _apply(conn, launch.cell_id, said, by, tries=cell.tries + 1)
            if launch.call.sources is not None:
                cells.set_sources(conn, launch.cell_id, launch.call.sources)
            if kept is not None:
                kept.record(conn, launch.cell_id, by)
                kept.recorded = True
            attempt(outcome, None)
            return None
        if outcome is Outcome.INVALID:
            instead = launch.steps.on_invalid(state, launch.call, error or str(outcome))
            if instead is not None:  # not tried again: the steps go on from here
                attempt(outcome, error)
                _apply(conn, launch.cell_id, instead, None, tries=cell.tries + 1)
                return None

        decision = apply_outcome(
            outcome,
            cell.tries,
            launch.max_tries,
            machine_id=machine.id if machine else None,
            bad_request_streak=streak,
            backoff_occurrences=occurrences,
            cut_off=reply.cut_off,
        )
        attempt(outcome, error)
        message = error or str(outcome)
        if decision.cell_status is CellStatus.FAILED:  # the call is given up (§19)
            end = launch.steps.on_given_up(state, launch.call, message)
            _apply(conn, launch.cell_id, end, None, tries=decision.tries)
        else:
            cells.requeue_cell(conn, launch.cell_id, tries=decision.tries, error=message)
        if outcome is Outcome.UNREACHABLE:
            # A router that cannot be reached takes all its machines with it.
            if reply.elsewhere is not None:
                gone = [reply.elsewhere.lost_machine]
            elif host.kind == "router":
                gone = [m.id for m in fleet.list_machines(conn, host.id)]
            else:
                gone = [machine.id] if machine else []
            for lost in gone:
                if lost is not None:
                    fleet.set_healthy(conn, lost, False)
        if decision.pause_run:
            runs.set_status(
                conn,
                launch.run_id,
                "paused",
                wait_reason=f"{decision.pause_message}. Last error: {message}"[:500],
                expected=_ACTIVE,
            )
            log.error("run %s paused: the requests are rejected", launch.run_id)
        return decision.avoid_machine_id
