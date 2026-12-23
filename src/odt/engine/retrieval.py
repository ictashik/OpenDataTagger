"""Looking things up in a project's reference files (DESIGN §23): the index the
engine builds, and the lookup before a call.

**Index.** The passages of a file are written when it is added; the engine asks
an ``ollama`` machine for their vectors, :data:`EMBED_BATCH` at a time, and
stores each batch at once. What has a vector is never sent again, so an engine
that stops goes on from there (I6).

**Lookup.** A call of a column that looks things up gets a ``prepare``: the
query is embedded, the closest passages of the run's files become one block
before ``Task:``, and only then is the model asked. A lookup that fails is a
failed attempt; the model is never asked without its references.

Both send project data, so both use only ``ollama`` machines the project allows
(I4). Vectors are unit-length float32 and similarity is ``math.sumprod``.
"""

from __future__ import annotations

import asyncio
import heapq
import logging
import math
import sqlite3
import sys
import threading
import time
from array import array
from collections import Counter, OrderedDict
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Protocol, TypeVar

from odt.contracts import ColumnSpec, Outcome, ProviderError
from odt.db import connect
from odt.db import repo_fleet as fleet
from odt.db import repo_projects as projects
from odt.db import repo_reference as reference
from odt.db import repo_runs as runs
from odt.domain.chunking import (
    block_reserve,
    lookup_of,
    options_in,
    query_text,
    reference_block,
)
from odt.domain.extra import ExtraError, Retrieval
from odt.engine.runs import (
    CHAT,
    Clock,
    MachineChoice,
    assess_machine,
    csv_files_with,
    database_path,
    record_and_context,
    with_options,
)
from odt.engine.steps import Call, CellState, PrepareError, Steps

log = logging.getLogger("odt.engine")

#: Texts in one ``/api/embed`` request, at most (§23).
EMBED_BATCH = 16
#: A first batch may have to load the model.
INDEX_TIMEOUT_S = 120.0
QUERY_TIMEOUT_S = 60.0
#: How long a stopping engine waits for the batch that is out, so that it is not
#: embedded a second time.
STOP_WAIT_S = 10.0
#: Failures in a row after which a file is given up.
MAX_FAILURES = 5
#: Sets of files whose vectors are kept in memory.
_CACHED_INDEXES = 2

NO_FILES = (
    "a column of this run looks things up, but the run has no reference files; add one and"
    " start a new run"
)

T = TypeVar("T")


class Database(Protocol):
    """Runs one operation in the engine's database thread."""

    async def __call__(self, operation: Callable[[sqlite3.Connection], T]) -> T: ...


@dataclass(frozen=True)
class Embedder:
    """A machine that may be sent project data to make vectors of."""

    host: fleet.Host
    machine_id: str
    label: str


def embedders(
    hosts: dict[str, fleet.Host],
    machines: Iterable[fleet.Machine],
    model: str,
    *,
    project_machines: Collection[str] | None,
    run_machines: Collection[str] | None = None,
    moment: datetime | None = None,
) -> tuple[list[Embedder], list[MachineChoice]]:
    """The machines that would take an embedding call now (I4), and what was
    found of every ``ollama`` machine. ``moment``: as for ``assess_machine``."""
    choices: list[MachineChoice] = []
    usable: list[Embedder] = []
    for machine in machines:
        host = hosts.get(machine.host_id)
        if host is None or host.kind != "ollama":
            continue
        choice = assess_machine(
            machine,
            host,
            models=(model,),
            run_machines=run_machines,
            project_machines=project_machines,
            moment=moment,
        )
        choices.append(choice)
        if choice.usable:
            usable.append(Embedder(host, machine.id, choice.label))
    return usable, choices


def no_embedder(choices: Sequence[MachineChoice], model: str) -> str:
    """Why nothing can make vectors with ``model``, with the way out."""
    if not choices:
        return (
            f"an ollama host with {model} is needed to make vectors, and none is known:"
            " odt host add NAME URL --kind ollama"
        )
    listed = "; ".join(f"{c.label}: {c.reason}" for c in choices if c.reason is not None)
    return f"no allowed ollama machine can make vectors with {model} ({listed})"


def unit_vector(values: Sequence[float]) -> array[float]:
    """The vector at length one, as it is stored."""
    length = math.sqrt(math.sumprod(values, values))
    if not math.isfinite(length) or length == 0:
        raise ProviderError(Outcome.SERVER_ERROR, "a vector of the reply has no direction")
    return array("f", (value / length for value in values))


def to_blob(vector: array[float]) -> bytes:
    """Little-endian float32."""
    if sys.byteorder == "big":
        vector = array("f", vector)
        vector.byteswap()
    return vector.tobytes()


def from_blob(blob: bytes) -> array[float]:
    vector = array("f")
    vector.frombytes(blob)
    if sys.byteorder == "big":
        vector.byteswap()
    return vector


@dataclass(frozen=True)
class _Index:
    sources: list[str]
    texts: list[str]
    vectors: list[array[float]]


@dataclass(frozen=True)
class _Lookup:
    """What one call's lookup needs, gathered while the call was planned."""

    steps: Steps
    state: CellState
    file_ids: tuple[str, ...]
    model: str
    wanted: Retrieval
    eligible: tuple[Embedder, ...]
    query: str
    timeout_s: float


@dataclass(frozen=True)
class _Job:
    """One batch of a file that has no vectors yet."""

    file_id: str
    model: str
    eligible: tuple[Embedder, ...]
    batch: tuple[tuple[int, str], ...]


class Lookups:
    """The engine's part of §23. What it holds in memory is a cache, rests after
    failures and the indexing task: all may be lost in a restart (I6)."""

    #: Seconds a file rests after its first failure; doubling.
    retry_base_s = 2.0

    def __init__(
        self, data_dir: Path, provider: Callable[[fleet.Host], object], clock: Clock
    ) -> None:
        self.data_dir = data_dir
        self._provider = provider
        self._clock = clock  # the time of day, for §24
        self._lock = threading.Lock()
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._busy: Counter[str] = Counter()  # machine id -> embedding calls out
        self._failures: dict[str, int] = {}  # file id -> in a row
        self._rests: dict[str, float] = {}  # file or machine id -> until
        self._reserves: dict[tuple[tuple[str, ...], int], int] = {}
        #: (files of a run, column) -> those of them that are tables with it
        self._tables: dict[tuple[tuple[str, ...], str], tuple[str, ...]] = {}
        self._stored: dict[str, int] = {}  # file id -> the last passage given its vector
        self._indexes: OrderedDict[tuple[str, ...], _Index] = OrderedDict()

    # -- planning (database thread) ----------------------------------------

    def blocked(
        self,
        conn: sqlite3.Connection,
        run: runs.Run,
        hosts: dict[str, fleet.Host],
        machines: dict[str, fleet.Machine],
    ) -> str | None:
        """Why a run that looks things up cannot start yet: a file of it is not
        ready (§23)."""
        if not any(_looks_up(spec) for _, _, spec in run.snapshot.columns):
            return None
        files = reference.files_of_run(conn, run.project_id, run.created_at)
        if not files:
            return NO_FILES
        failed = next((f for f in files if f.status == "failed"), None)
        if failed is not None:
            return (
                f"reference file {failed.filename!r} could not be indexed: {failed.error}."
                " Add the file again to retry it"
            )
        first = next((f for f in files if f.status == "pending"), None)
        if first is None:
            return None
        project = projects.get(conn, run.project_id)
        progress = f"{first.embedded} of {first.chunk_count} passages"
        eligible, choices = embedders(
            hosts,
            machines.values(),
            first.embedding_model,
            project_machines=project.allowed_machines if project else (),
            moment=self._clock(),
        )
        if not eligible:
            why = no_embedder(choices, first.embedding_model)
            return f"waiting to index reference file {first.filename!r} ({progress}): {why}"
        trouble = f"; last error: {first.error}" if first.error else ""
        return f"indexing reference file {first.filename!r}: {progress} done{trouble}"

    def ground(
        self,
        conn: sqlite3.Connection,
        run: runs.Run,
        project: projects.Project,
        steps: Steps,
        state: CellState,
        call: Call,
        hosts: dict[str, fleet.Host],
        machines: dict[str, fleet.Machine],
    ) -> Call | str:
        """``call`` with its lookup, or why it cannot be looked up now. A call
        of a column that looks nothing up is returned as it is."""
        try:
            wanted = lookup_of(state.spec)
        except ExtraError as error:
            return f"column {state.spec.name!r}: {error}"
        if wanted is None or call.kind != CHAT:
            return call
        files = reference.files_of_run(conn, run.project_id, run.created_at)
        if not files:
            return NO_FILES
        model = files[0].embedding_model  # a project has one
        eligible, choices = embedders(
            hosts,
            machines.values(),
            model,
            project_machines=project.allowed_machines,
            run_machines=run.snapshot.machine_ids or None,
            moment=self._clock(),
        )
        if not eligible:
            return (
                f"column {state.spec.name!r} cannot look things up: {no_embedder(choices, model)}"
            )
        file_ids = tuple(f.id for f in files)
        source = wanted.options_from
        if source is not None:  # only rows of a table with that column can offer answers
            key_ = (file_ids, source)
            if key_ not in self._tables:
                self._tables[key_] = csv_files_with(conn, files, source)
            file_ids = self._tables[key_]
            if not file_ids:
                return (
                    f"column {state.spec.name!r} takes its options from {source!r}, which no"
                    " reference CSV of this run has"
                )
        _record, context = record_and_context(
            state.snapshot, state.position, state.input_columns, state.row, state.outputs
        )
        lookup = _Lookup(
            steps,
            state,
            file_ids,
            model,
            wanted,
            tuple(eligible),
            query_text(context),
            min(QUERY_TIMEOUT_S, run.snapshot.timeout_s / 2),
        )
        key = (file_ids, wanted.top_k)
        if key not in self._reserves:
            self._reserves[key] = block_reserve(reference.longest(conn, file_ids, wanted.top_k))
        return replace(
            call, prepare=partial(self._grounded, lookup), reserve_chars=self._reserves[key]
        )

    # -- one lookup (event loop) -------------------------------------------

    async def _grounded(self, lookup: _Lookup) -> Call:
        """The call with the passages in it. Raises :class:`PrepareError`."""
        if not lookup.query.strip():
            raise PrepareError(
                Outcome.BAD_REQUEST,
                "nothing to look up: the columns in this cell's context are empty",
                systemic=False,
            )
        vector = await self._query_vector(lookup)
        found = await asyncio.to_thread(self._search, lookup.file_ids, vector, lookup.wanted.top_k)
        state = replace(lookup.state, before_task=(reference_block(found),))
        source = lookup.wanted.options_from
        if source is not None:
            options = options_in((text for _, text in found), source)
            if not options:
                raise PrepareError(
                    Outcome.BAD_REQUEST,
                    f"the passages found for this cell hold no value of {source!r}",
                    systemic=False,
                )
            snapshot = with_options(state.snapshot, state.position, options)
            state = replace(state, snapshot=snapshot)
        call = lookup.steps.next_call(state)
        if call.prepare is not None:
            call = await call.prepare()
        return replace(call, prepare=None, sources=tuple(source for source, _ in found))

    async def _query_vector(self, lookup: _Lookup) -> array[float]:
        target = self._choose(lookup.eligible)
        self._busy[target.machine_id] += 1
        try:
            async with asyncio.timeout(lookup.timeout_s):
                vectors = await self._embed(target, lookup.model, [lookup.query], lookup.timeout_s)
            return unit_vector(vectors[0])
        except TimeoutError:
            self._rest(target.machine_id, self.retry_base_s)
            raise PrepareError(
                Outcome.TIMEOUT,
                f"reference lookup: no reply from {target.label} within {lookup.timeout_s:g} s",
            ) from None
        except ProviderError as error:
            self._rest(target.machine_id, self.retry_base_s)
            # Never ``invalid``: that is about the model's answer, and there is none.
            outcome = Outcome.SERVER_ERROR if error.outcome is Outcome.INVALID else error.outcome
            raise PrepareError(
                outcome,
                f"reference lookup failed on {target.label}: {error}"[:500],
                lost_machine=target.machine_id if outcome is Outcome.UNREACHABLE else None,
            ) from error
        finally:
            self._busy[target.machine_id] -= 1

    async def _embed(
        self, target: Embedder, model: str, texts: list[str], timeout_s: float
    ) -> list[list[float]]:
        embed = getattr(self._provider(target.host), "embed", None)
        if embed is None:
            raise ProviderError(Outcome.BAD_REQUEST, "this host cannot make vectors")
        vectors: list[list[float]] = await embed(model, texts, timeout_s=timeout_s)
        return vectors

    def _search(
        self, file_ids: tuple[str, ...], vector: array[float], top_k: int
    ) -> list[tuple[str, str]]:
        """``(source, text)`` of the closest passages, the closest first."""
        index = self._load(file_ids)
        if not index.vectors or len(index.vectors[0]) != len(vector):
            raise PrepareError(
                Outcome.BAD_REQUEST,
                "the embedding model answers with vectors unlike those the reference files were"
                " indexed with; remove the files and add them again",
            )
        query = vector.tolist()
        scores = [math.sumprod(query, found) for found in index.vectors]
        best = heapq.nlargest(top_k, range(len(scores)), key=scores.__getitem__)
        return [(index.sources[i], index.texts[i]) for i in best]

    def _load(self, file_ids: tuple[str, ...]) -> _Index:
        """The vectors of a run's files, read on a connection of their own: a
        large index must not hold up the ticks."""
        with self._lock:
            found = self._indexes.get(file_ids)
            if found is None:
                found = _Index([], [], [])
                conn = connect(database_path(self.data_dir))
                try:
                    for _file, _ord, source, text, blob in reference.vectors_of(conn, file_ids):
                        found.sources.append(source)
                        found.texts.append(text)
                        found.vectors.append(from_blob(blob))
                finally:
                    conn.close()
                if len({len(vector) for vector in found.vectors}) > 1:
                    raise PrepareError(
                        Outcome.BAD_REQUEST,
                        "the reference files were indexed with vectors of different sizes;"
                        " remove them and add them again",
                    )
                self._indexes[file_ids] = found
                while len(self._indexes) > _CACHED_INDEXES:
                    self._indexes.popitem(last=False)
            self._indexes.move_to_end(file_ids)
            return found

    # -- machines ----------------------------------------------------------

    def _resting(self, key: str) -> bool:
        return self._rests.get(key, 0.0) > time.monotonic()

    def _rest(self, key: str, seconds: float) -> None:
        self._rests[key] = time.monotonic() + seconds

    def _choose(self, eligible: Sequence[Embedder]) -> Embedder:
        """One that has not just failed, with the fewest calls out."""
        return min(
            eligible,
            key=lambda e: (self._resting(e.machine_id), self._busy[e.machine_id], e.machine_id),
        )

    # -- the index (event loop) --------------------------------------------

    @property
    def indexing(self) -> bool:
        return self._task is not None and not self._task.done()

    def due(self, conn: sqlite3.Connection) -> bool:
        """Whether there is indexing that could be done now."""
        return not self._resting("") and next(self._indexable(conn), None) is not None

    def start(self, database: Database) -> None:
        """Index what is waiting, beside the ticks, if nothing is doing so."""
        if not self._stopping and not self.indexing:
            self._task = asyncio.create_task(self._index(database))

    async def stop(self) -> None:
        """Let the batch that is out be stored, then end."""
        self._stopping = True
        if self._task is None:
            return
        _done, late = await asyncio.wait({self._task}, timeout=STOP_WAIT_S)
        for task in late:
            task.cancel()
        await asyncio.gather(*late, return_exceptions=True)

    async def _index(self, database: Database) -> None:
        try:
            while not self._stopping:
                job = await database(self._next_job)
                if job is None:
                    return
                await self._index_batch(database, job)
        except Exception as error:  # a message could quote a passage: the type only
            log.error("indexing stopped: %s", type(error).__name__)
            self._rest("", 10.0)

    def _indexable(
        self, conn: sqlite3.Connection
    ) -> Iterator[tuple[str, str, tuple[Embedder, ...]]]:
        """``(file_id, model, machines)`` of each pending file that a machine
        may take now."""
        waiting = reference.pending_files(conn)
        if not waiting:
            return
        hosts = {host.id: host for host in fleet.list_hosts(conn)}
        machines = fleet.list_machines(conn)
        for file_id, project_id, model in waiting:
            project = None if self._resting(file_id) else projects.get(conn, project_id)
            if project is None:
                continue
            eligible, _choices = embedders(
                hosts,
                machines,
                model,
                project_machines=project.allowed_machines,
                moment=self._clock(),
            )
            if eligible:
                yield file_id, model, tuple(eligible)

    def _next_job(self, conn: sqlite3.Connection) -> _Job | None:
        for file_id, model, eligible in self._indexable(conn):
            after = self._stored.get(file_id, -1)
            batch = reference.unembedded(conn, file_id, EMBED_BATCH, after)
            if batch:
                return _Job(file_id, model, eligible, tuple(batch))
            self._stored.pop(file_id, None)
            reference.store_embeddings(conn, file_id, ())  # ready, if none is missing
        return None

    async def _index_batch(self, database: Database, job: _Job) -> None:
        target = self._choose(job.eligible)
        self._busy[target.machine_id] += 1
        try:
            async with asyncio.timeout(INDEX_TIMEOUT_S):
                vectors = await self._embed(
                    target, job.model, [text for _, text in job.batch], INDEX_TIMEOUT_S
                )
            blobs = [
                (ord_, to_blob(unit_vector(vector)))
                for (ord_, _), vector in zip(job.batch, vectors, strict=True)
            ]
        except TimeoutError:
            outcome, message = Outcome.TIMEOUT, f"no reply within {INDEX_TIMEOUT_S:g} s"
        except ProviderError as error:
            outcome, message = error.outcome, str(error)
        else:
            self._failures.pop(job.file_id, None)
            await database(partial(reference.store_embeddings, file_id=job.file_id, vectors=blobs))
            self._stored[job.file_id] = job.batch[-1][0]
            return
        finally:
            self._busy[target.machine_id] -= 1
        message = f"{target.label}: {message}"[:500]
        await database(
            partial(self._index_failed, job=job, target=target, outcome=outcome, message=message)
        )

    def _index_failed(
        self,
        conn: sqlite3.Connection,
        *,
        job: _Job,
        target: Embedder,
        outcome: Outcome,
        message: str,
    ) -> None:
        """A machine that is away or busy costs the file nothing. A request the
        server refuses, or failure after failure, gives the file up."""
        log.warning("indexing a reference file failed on host %s: %s", target.host.id, outcome)
        if outcome in (Outcome.UNREACHABLE, Outcome.NO_CAPACITY, Outcome.NO_ELIGIBLE_MACHINE):
            if outcome is Outcome.UNREACHABLE:
                fleet.set_healthy(conn, target.machine_id, False)
            self._rest(job.file_id, self.retry_base_s)
            reference.set_status(conn, job.file_id, "pending", message)
            return
        count = self._failures.get(job.file_id, 0) + 1
        self._failures[job.file_id] = count
        if outcome is Outcome.BAD_REQUEST or count >= MAX_FAILURES:
            self._failures.pop(job.file_id, None)
            reference.set_status(conn, job.file_id, "failed", message)
            return
        self._rest(job.file_id, min(self.retry_base_s * 2 ** (count - 1), 60.0))
        self._rest(target.machine_id, self.retry_base_s)
        reference.set_status(conn, job.file_id, "pending", message)


def _looks_up(spec: ColumnSpec) -> bool:
    """Settings that cannot be read count: the column then waits, rather than
    being asked without its references."""
    try:
        return lookup_of(spec) is not None
    except ExtraError:
        return True
