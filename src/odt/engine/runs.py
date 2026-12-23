"""Run lifecycle (DESIGN §6, §10, §11, §15): everything a person does to a run.

The CLI, the HTTP API, the MCP server and the bench command all call these
functions, so each rule is written once. They are synchronous and take a
connection from :func:`open_database`; async callers run them in a thread. They
only change the database: a running engine (``dispatcher.py``), in this process
or another, sees the change at its next tick.
"""

from __future__ import annotations

import json
import os
import random
import secrets
import sqlite3
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from odt.config import cloud_refusal, permitted_models
from odt.contracts import (
    AnswerType,
    ColumnSpec,
    CompletionResult,
    Condition,
    RunSnapshot,
    Think,
)
from odt.db import open_db, repo_images, repo_reference, write
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_datasets as datasets
from odt.db import repo_fleet as fleet
from odt.db import repo_projects as projects
from odt.db import repo_reviews as reviews
from odt.db import repo_runs as runs
from odt.db import repo_votes as votes
from odt.db._common import now
from odt.domain import (
    CUT_OFF,
    ConditionContext,
    build_messages,
    build_schema,
    columns_needed,
    evaluate_condition,
    parse_completion,
    render_prompt,
    resolve_context,
)
from odt.domain.chunking import (
    lookup_of,
    options_in,
    options_source,
    pending_block,
    reference_block,
    value_in,
)
from odt.domain.extra import (
    MAX_SEED,
    ExtraError,
    ImageSettings,
    image_inputs_of,
    image_of,
    is_image,
    with_image_model,
)
from odt.domain.quality import (
    Quality,
    QualityError,
    calls_of,
    first_call_additions,
    quality_of,
)
from odt.domain.schedule import ScheduleError, machine_closed, not_started, start_time

#: The database inside ``$ODT_DATA_DIR`` (§15).
DB_FILENAME = "odt.sqlite3"
DEFAULT_TIMEOUT_S = 300.0
DEFAULT_MAX_TRIES = 3
#: Cells written per transaction while a run is created, so that no other
#: writer waits long for the lock.
CHUNK_CELLS = 5000
#: A sample seed the engine draws is one of these (§5 Sampling): 0 … it-1.
SAMPLE_SEED_SPACE = 2**31
#: The window of ``rate_per_min`` (§11).
RATE_WINDOW_S = 60.0
#: The kinds of call, and the hosts that take each (§22). ``plan()`` runs once
#: per kind, with that kind's hosts.
CHAT = "chat"
IMAGE = "image"
HOST_KINDS = {CHAT: ("ollama", "router"), IMAGE: ("sd",)}


def kinds_of(spec: ColumnSpec) -> tuple[str, ...]:
    """The kinds of call a column's cells take, the first call's first. A
    checked image column (§22) takes both."""
    if not is_image(spec):
        return (CHAT,)
    try:
        image = image_of(spec)
    except ExtraError:  # refused when a run starts
        return (IMAGE,)
    return (IMAGE, CHAT) if image is not None and image.check is not None else (IMAGE,)


_FINISHED = ("finished", "finished_with_errors")


#: A source of "now". The engine takes one, so that a test can set the time.
Clock = Callable[[], datetime]


def local_now() -> datetime:
    """The server's time, with its offset: hours and start times are in it (§24).
    Tests put their own time here."""
    return datetime.now().astimezone()


class RunError(Exception):
    """A request that cannot be carried out. The message says why."""


class NotFoundError(RunError):
    """No such project, run, cell or host."""


class NotAllowedError(RunError):
    """The state machines of DESIGN §6 do not allow this now."""


class InvalidRequestError(RunError):
    """Something in the request is wrong."""


# --- the data directory -------------------------------------------------------


def default_data_dir() -> Path:
    """``$ODT_DATA_DIR``, else ``~/.odt`` (§15)."""
    return Path(os.environ.get("ODT_DATA_DIR") or "~/.odt").expanduser()


def database_path(data_dir: Path | str) -> Path:
    return Path(data_dir) / DB_FILENAME


def open_database(data_dir: Path | str | None = None) -> sqlite3.Connection:
    """Open (and migrate) the database of a data directory, creating both."""
    directory = Path(data_dir) if data_dir is not None else default_data_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return open_db(database_path(directory))


# --- which machines -----------------------------------------------------------


@dataclass(frozen=True)
class MachineChoice:
    """What one machine means for one run."""

    machine_id: str
    host_name: str
    name: str
    allowed: bool
    """The run may send it row data (trusted, and allowed by the project). Only
    these are frozen into a new run."""
    reason: str | None
    """Why it would take no work right now; None when it would."""

    @property
    def usable(self) -> bool:
        return self.reason is None

    @property
    def label(self) -> str:
        """``HOST/MACHINE``, as the CLI names machines."""
        return f"{self.host_name}/{self.name}"


def assess_machine(
    machine: fleet.Machine,
    host: fleet.Host,
    *,
    models: Sequence[str],
    run_machines: Collection[str] | None,
    project_machines: Collection[str] | None,
    moment: datetime | None = None,
) -> MachineChoice:
    """The one rule for whether a machine gets a run's work (I4).

    ``run_machines`` is the run's frozen set, or None when it froze none (no
    trusted machine existed yet: the project's rule then applies as it stands).
    ``project_machines`` is the project's allowed list, or None for every
    trusted machine. Trust, drain and health are always read as they are now,
    so taking trust away stops the data at once.
    ``moment`` is when the work would be sent, for the machine's hours; None: now.
    """
    allowed = False
    reason: str | None = None
    if project_machines is not None and machine.id not in project_machines:
        reason = "not allowed by the project"
    elif run_machines is not None and machine.id not in run_machines:
        reason = "not part of this run"
    elif not machine.trusted:
        reason = "not trusted"
    else:
        allowed = True
        if not host.enabled:
            reason = "its host is disabled"
        elif machine.drained:
            reason = "drained"
        elif not machine.healthy:
            reason = "down"
        elif (closed := machine_closed(machine.hours, moment or local_now())) is not None:
            reason = closed
        elif models and not _sendable(host, models):
            reason = cloud_refusal(models[0])
        elif not set(_sendable(host, models)) & set(machine.models):
            has = ", ".join(machine.models) or "no model"
            reason = f"does not have {', '.join(models)} (has {has})"
    return MachineChoice(machine.id, host.name, machine.name, allowed, reason)


def _sendable(host: fleet.Host, models: Sequence[str]) -> tuple[str, ...]:
    """``models`` without those no row may be sent to (I4). Cloud tags are
    Ollama's (§15); an image server's models are its own downloads."""
    if host.kind in HOST_KINDS[IMAGE]:
        return tuple(models)
    return permitted_models(models)


def describe_wait(choices: Sequence[MachineChoice], kind: str = CHAT) -> str:
    """Why no machine can take a run's work, with the way out."""
    if not choices:
        wanted = "|".join(HOST_KINDS[kind])
        return f"no machine is known; add a host: odt host add NAME URL --kind {wanted}"
    listed = "; ".join(f"{c.label}: {c.reason}" for c in choices if c.reason is not None)
    if any(choice.allowed for choice in choices):
        return f"no machine can take the work ({listed})"
    untrusted = [choice.label for choice in choices if choice.reason == "not trusted"]
    if untrusted:
        return (
            "no trusted machine; trust one: odt machine trust HOST/MACHINE"
            f" (not trusted: {', '.join(untrusted)})"
        )
    return f"no machine is allowed for this run ({listed})"


def _fleet(conn: sqlite3.Connection) -> list[tuple[fleet.Machine, fleet.Host]]:
    hosts = {host.id: host for host in fleet.list_hosts(conn)}
    return [
        (machine, hosts[machine.host_id])
        for machine in fleet.list_machines(conn)
        if machine.host_id in hosts
    ]


# --- creating a run -----------------------------------------------------------


@dataclass(frozen=True)
class ModelNeed:
    """One model a column needs, and who could answer with it now (§20)."""

    column: str
    role: str
    """What its answer is: ``answer``, ``escalation``, ``voter`` or ``verdict``."""
    models: tuple[str, ...]
    """Tags treated as the same model."""
    machines: tuple[str, ...]
    """``HOST/MACHINE`` of those that would take the call."""


@dataclass(frozen=True)
class AddedColumn:
    """A column that runs although it was not chosen: chosen ones depend on it."""

    column_id: str
    column: str
    needed_by: tuple[str, ...]
    """The columns of the run that depend on it directly."""


@dataclass(frozen=True)
class RunPreview:
    """What a run would do, before and without starting it."""

    project_id: str
    project_name: str
    dataset_id: str
    columns: tuple[str, ...]
    rows: int
    cells: int
    models: tuple[str, ...]
    sample_rows: int | None
    priority: int
    machines: tuple[MachineChoice, ...]
    unprobed_hosts: tuple[str, ...]
    """Hosts that have never answered a probe, so their machines are unknown."""
    wait_reason: str | None
    """Set when no machine would take work now."""
    needs: tuple[ModelNeed, ...] = ()
    """Every model each column needs, in column order."""
    start_after: str | None = None
    """The start time asked for, as it would be stored (§24)."""
    added: tuple[AddedColumn, ...] = ()
    """What was added to the columns chosen, in column order (§6)."""
    sample_mode: str = "first"
    """Which rows a sample takes (§5 Sampling): ``first`` or ``random``."""
    sample_seed: int | None = None
    """The seed of a random sample: the one asked for, or once the run is created
    the one it stored. None before that when none was asked for."""

    @property
    def used(self) -> tuple[MachineChoice, ...]:
        return tuple(choice for choice in self.machines if choice.usable)

    @property
    def excluded(self) -> tuple[MachineChoice, ...]:
        return tuple(choice for choice in self.machines if not choice.usable)


@dataclass(frozen=True)
class CreatedRun:
    run_id: str
    number: int
    status: str
    preview: RunPreview


def sampled_row_idxs(seed: int, total: int, k: int) -> list[int]:
    """The ``k`` row indexes a random sample of ``total`` rows takes for ``seed``
    (§5 Sampling). Sorted and distinct: the same seed and the same total give the
    same rows, so two runs made with one seed can be compared row for row."""
    return sorted(random.Random(seed).sample(range(total), k))


def preview_run(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    models: Sequence[str],
    sample_rows: int | None = None,
    sample_mode: str = "first",
    sample_seed: int | None = None,
    priority: int = 0,
    machine_ids: Sequence[str] | None = None,
    rows: Sequence[int] | None = None,
    column_ids: Collection[str] | None = None,
    version_ids: Mapping[str, str] | None = None,
    dataset_id: str | None = None,
    start_after: str | None = None,
    image_models: Mapping[str, str] | None = None,
    with_dependencies: bool = False,
) -> RunPreview:
    """Check a run request and state what it would do. Writes nothing.

    ``machine_ids`` only narrows: it can never add a machine the project does
    not allow or a person has not trusted (I4).

    The last five narrow or pin what is run (an arena's contender, §21): the
    row indexes instead of every row, some of the columns, a version of a
    column other than its latest, a dataset other than the newest, and the
    model an image column makes its pictures with instead of its own.

    The columns a chosen one depends on are the caller's to name, unless
    ``with_dependencies``: then, as for a person's choice (§6), they are added
    and named in ``added``.

    ``start_after`` (§24, ISO-8601 with an offset) holds the run back until
    then. A run that is to wait is described as it will be when it starts.

    ``sample_mode`` says which rows a ``sample_rows`` sample takes (§5
    Sampling): ``first`` takes rows 0…N-1; ``random`` takes N of them, drawn
    from ``sample_seed`` when given, else from one the run stores.
    """
    project = projects.get(conn, project_id)
    if project is None:
        raise NotFoundError(f"no project with id {project_id}")
    if dataset_id is None:
        dataset = datasets.current_dataset(conn, project_id)
    else:
        dataset = datasets.get_dataset(conn, dataset_id)
        if dataset is not None and dataset.project_id != project_id:
            dataset = None
    if dataset is None:
        raise InvalidRequestError("the project has no data; add a data file first")
    if sample_rows is not None and sample_rows < 1:
        raise InvalidRequestError("sample_rows must be 1 or more")
    if sample_mode not in ("first", "random"):
        raise InvalidRequestError("sample_mode is first or random")
    if sample_mode == "random" and sample_rows is None:
        raise InvalidRequestError("sample_mode random needs sample_rows")
    if sample_seed is not None:
        if sample_mode != "random":
            raise InvalidRequestError("sample_seed needs sample_mode random")
        if not 0 <= sample_seed < SAMPLE_SEED_SPACE:
            raise InvalidRequestError(f"sample_seed is 0 to {SAMPLE_SEED_SPACE - 1}")
    start: str | None = None
    if start_after is not None:
        try:
            start = start_time(start_after)
        except ScheduleError as error:
            raise InvalidRequestError(f"start_after: {error}") from error
    moment = local_now()
    later = not_started(start, moment)
    if later is not None:
        assert start is not None
        moment = datetime.fromisoformat(start)
    row_count = datasets.count_rows(conn, dataset.id)
    if sample_rows is not None:
        row_count = min(row_count, sample_rows)
    if rows is not None:
        if sample_rows is not None:
            raise InvalidRequestError("give rows or sample_rows, not both")
        outside = [idx for idx in rows if not 0 <= idx < row_count]
        if outside:
            raise InvalidRequestError(f"the data has no row {outside[0]}")
        row_count = len(set(rows))
    if row_count == 0:
        raise InvalidRequestError("the data has no rows")
    chosen, added = _run_columns(
        _columns(conn, project_id, version_ids, image_models),
        column_ids,
        project.context_columns,
        dataset.columns,
        with_dependencies,
    )
    specs = [spec for _, _, spec in chosen]
    if not specs:
        raise InvalidRequestError("the project has no output columns; add one first")
    modes: list[Quality | None] = []
    images: list[ImageSettings | None] = []
    for spec in specs:
        if spec.type is AnswerType.CATEGORY and not spec.options and not options_source(spec):
            raise InvalidRequestError(f"column {spec.name!r} is a category with no options")
        try:
            modes.append(quality_of(spec))
            images.append(image_of(spec))
        except (QualityError, ExtraError) as error:
            raise InvalidRequestError(f"column {spec.name!r}: {error}") from error
        image = images[-1]
        if image is not None and not image.model:
            raise InvalidRequestError(f"column {spec.name!r}: choose an image model")
    _refuse_unmakeable(specs, images)
    _refuse_missing_images(specs, images, dataset.columns)
    embedding_model = _lookup_model(conn, project_id, specs)
    tags = tuple(dict.fromkeys(tag.strip() for tag in models if tag.strip()))
    if not tags and any(image is None for image in images):
        raise InvalidRequestError("name at least one model")
    checkers = tuple(
        tag for image in images if image is not None and image.check for tag in image.check.models
    )
    # I4: the run's tags, those its quality settings name and those that check images
    for wanted in (*(wanted for mode in modes for _role, wanted in calls_of(mode, tags)), checkers):
        refused = set(wanted) - set(permitted_models(wanted))
        if refused:
            raise InvalidRequestError(cloud_refusal(min(refused)))
    #: What each kind of call needs a machine to serve.
    wanted_models: dict[str, tuple[str, ...]] = {}
    if any(image is None for image in images) or checkers:
        chat = tags if any(image is None for image in images) else ()
        wanted_models[CHAT] = tuple(dict.fromkeys((*chat, *checkers)))
    if any(image is not None for image in images):
        wanted_models[IMAGE] = tuple(dict.fromkeys(i.model for i in images if i is not None))

    known = _fleet(conn)
    if machine_ids is not None:
        unknown = set(machine_ids) - {machine.id for machine, _ in known}
        if unknown:
            raise NotFoundError(f"no machine with id {', '.join(sorted(unknown))}")
    by_kind = {
        kind: tuple(
            assess_machine(
                machine,
                host,
                models=needed,
                run_machines=None if machine_ids is None else set(machine_ids),
                project_machines=project.allowed_machines,
                moment=moment,
            )
            for machine, host in known
            if host.kind in HOST_KINDS[kind]
        )
        for kind, needed in wanted_models.items()
    }
    if machine_ids is not None:  # every kind of call needs one of them
        for kind, found in by_kind.items():
            if not any(choice.allowed for choice in found):
                what = " for the image columns" if kind == IMAGE else ""
                raise InvalidRequestError(
                    "none of the selected machines is trusted and allowed by the project" + what
                )
    choices = tuple(choice for found in by_kind.values() for choice in found)
    no_vectors = None
    if embedding_model is not None:
        makers = [
            assess_machine(
                machine,
                host,
                models=(embedding_model,),
                run_machines=None if machine_ids is None else set(machine_ids),
                project_machines=project.allowed_machines,
                moment=moment,
            )
            for machine, host in known
            if host.kind == "ollama"
        ]
        if machine_ids is not None and not any(choice.allowed for choice in makers):
            raise InvalidRequestError(
                "none of the selected machines can make vectors: columns that look things up"
                " need an ollama machine that is trusted and allowed by the project"
            )
        if not any(choice.usable for choice in makers):
            listed = "; ".join(f"{c.label}: {c.reason}" for c in makers if c.reason is not None)
            no_vectors = f"no allowed ollama machine can make vectors with {embedding_model}"
            no_vectors += f" ({listed})" if listed else ""
    with_machines = {machine.host_id for machine, _ in known}
    stuck = next(
        (
            describe_wait(found, kind)
            for kind, found in by_kind.items()
            if not any(choice.usable for choice in found)
        ),
        no_vectors,
    )
    wait_reason = stuck if later is None else later
    if later is not None and stuck is not None:  # say now what will stop it then
        wait_reason = f"{later}; and then {stuck}"
    return RunPreview(
        project_id=project.id,
        project_name=project.name,
        dataset_id=dataset.id,
        columns=tuple(spec.name for spec in specs),
        rows=row_count,
        cells=row_count * len(specs),
        models=tags,
        sample_rows=sample_rows,
        priority=priority,
        machines=choices,
        unprobed_hosts=tuple(
            host.name for host in fleet.list_hosts(conn) if host.id not in with_machines
        ),
        wait_reason=wait_reason,
        start_after=start,
        added=added,
        sample_mode=sample_mode,
        sample_seed=sample_seed,
        needs=tuple(
            ModelNeed(
                spec.name,
                role,
                wanted,
                tuple(
                    choice.label
                    for machine, host in known
                    if host.kind in HOST_KINDS[kind]
                    and (
                        choice := assess_machine(
                            machine,
                            host,
                            models=wanted,
                            run_machines=None if machine_ids is None else set(machine_ids),
                            project_machines=project.allowed_machines,
                            moment=moment,
                        )
                    ).usable
                ),
            )
            for spec, mode, image in zip(specs, modes, images, strict=True)
            for role, wanted, kind in _calls(mode, image, tags)
        ),
    )


def _calls(
    mode: Quality | None, image: ImageSettings | None, tags: tuple[str, ...]
) -> list[tuple[str, tuple[str, ...], str]]:
    """``(role, models, kind)`` of every different call a column may make."""
    if image is None:
        return [(role, wanted, CHAT) for role, wanted in calls_of(mode, tags)]
    found: list[tuple[str, tuple[str, ...], str]] = [("answer", (image.model,), IMAGE)]
    if image.check is not None:
        found.append(("verdict", image.check.models, CHAT))
    return found


def csv_files_with(
    conn: sqlite3.Connection,
    files: Sequence[repo_reference.ReferenceFile],
    column: str,
) -> tuple[str, ...]:
    """The ids of the CSV files among ``files`` that have this column."""
    tables = [f.id for f in files if f.filename.lower().endswith(".csv")]
    if not tables:
        return ()
    first = repo_reference.first_texts(conn, tables)
    return tuple(i for i in tables if value_in(first.get(i, ""), column) is not None)


def with_options(snapshot: RunSnapshot, position: int, options: tuple[str, ...]) -> RunSnapshot:
    """The snapshot with these options for the column at ``position``: what one
    cell's ``options_from`` found."""
    columns = list(snapshot.columns)
    column_id, version_id, spec = columns[position]
    columns[position] = (column_id, version_id, replace(spec, options=options))
    return replace(snapshot, columns=tuple(columns))


def _lookup_model(
    conn: sqlite3.Connection, project_id: str, specs: Sequence[ColumnSpec]
) -> str | None:
    """The embedding model a run of these columns looks things up with, None
    when none of them does (§23). A run that could never start is refused."""
    try:
        found_lookups = ((spec.name, lookup_of(spec)) for spec in specs)
        wanting = {name: wanted for name, wanted in found_lookups if wanted is not None}
    except ExtraError as error:
        raise InvalidRequestError(str(error)) from error
    if not wanting:
        return None
    files = repo_reference.list_files(conn, project_id)
    if not files:
        raise InvalidRequestError(
            f"column {next(iter(wanting))!r} looks things up; add a reference file first"
        )
    for name, wanted in wanting.items():
        source = wanted.options_from
        if source is not None and not csv_files_with(conn, files, source):
            raise InvalidRequestError(
                f"column {name!r} takes its options from {source!r}, and no reference CSV of"
                " the project has such a column"
            )
    failed = next((found for found in files if found.status == "failed"), None)
    if failed is not None:
        raise InvalidRequestError(
            f"reference file {failed.filename!r} could not be indexed: {failed.error}."
            " Add the file again to retry it, or remove it"
        )
    return files[0].embedding_model


def _refuse_unmakeable(specs: Sequence[ColumnSpec], images: Sequence[ImageSettings | None]) -> None:
    """An image column needs steps that make images (the seam of §19). Without
    them a run would send its prompt to a chat model and store the words. What
    those steps do not do is refused, not silently left out."""
    from odt.engine.steps import extension_steps  # steps imports this module

    for spec, image in zip(specs, images, strict=True):
        if image is not None and extension_steps(spec) is None:
            reason = "this version cannot generate images yet"
            raise InvalidRequestError(f"column {spec.name!r}: {reason}")


def _refuse_missing_images(
    specs: Sequence[ColumnSpec],
    images: Sequence[ImageSettings | None],
    data_columns: Sequence[str],
) -> None:
    """``extra["images"]`` (§22) names earlier image columns, or columns of the
    data."""
    earlier: dict[str, bool] = {}  # output column -> whether it makes images
    for spec, image in zip(specs, images, strict=True):
        try:
            names = image_inputs_of(spec)
        except ExtraError as error:
            raise InvalidRequestError(f"column {spec.name!r}: {error}") from error
        if names and image is not None:
            raise InvalidRequestError(f"column {spec.name!r}: an image column sends no images")
        for name in names:
            if not earlier.get(name, name in data_columns):
                raise InvalidRequestError(
                    f"column {spec.name!r}: images names {name!r}, which is neither an earlier"
                    " image column nor a column of the data"
                )
        earlier[spec.name] = image is not None


def _frozen_machines(
    conn: sqlite3.Connection,
    specs: Sequence[ColumnSpec],
    narrowed: Collection[str] | None,
    project_machines: Collection[str] | None,
) -> tuple[str, ...]:
    """The machines a new run keeps: every one that may see its rows, whatever
    calls it takes (a call of another kind may follow, as §22's check does).

    None at all when a kind of call has no such machine, so that the run follows
    the project's list, as one does when no machine is trusted yet (§15): else
    trusting one later would not let it go on. A narrowed run has one of every
    kind of column, so it stays narrowed."""
    allowed = [
        (machine, host)
        for machine, host in _fleet(conn)
        if assess_machine(
            machine,
            host,
            models=(),
            run_machines=narrowed,
            project_machines=project_machines,
        ).allowed
    ]
    served = {host.kind for _, host in allowed}
    if not all(served.intersection(HOST_KINDS[kind]) for spec in specs for kind in kinds_of(spec)):
        return ()
    # The vectors of a lookup are a kind of call too, and only ollama makes them.
    if "ollama" not in served and any(lookup_of(spec) is not None for spec in specs):
        return ()
    return tuple(machine.id for machine, _ in allowed)


def create_run(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    models: Sequence[str],
    sample_rows: int | None = None,
    sample_mode: str = "first",
    sample_seed: int | None = None,
    priority: int = 0,
    machine_ids: Sequence[str] | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_tries: int = DEFAULT_MAX_TRIES,
    rows: Sequence[int] | None = None,
    column_ids: Collection[str] | None = None,
    version_ids: Mapping[str, str] | None = None,
    dataset_id: str | None = None,
    arena_id: str | None = None,
    arena_label: str | None = None,
    seeds_from: str | None = None,
    start_after: str | None = None,
    image_models: Mapping[str, str] | None = None,
    with_dependencies: bool = False,
) -> CreatedRun:
    """Freeze the configuration (I2), materialise the cells and start the run.

    The run is ``draft`` while its cells are written, in chunks, then
    ``running`` — or ``waiting`` when no trusted machine exists. A creation
    that was interrupted stays ``draft``; :func:`resume_run` completes it.

    With ``rows``, the cells of exactly those rows are written together with
    the run, so it is never half made, and it is stored with ``sample_rows`` 0:
    there is nothing for :func:`resume_run` to complete. ``arena_id`` and
    ``arena_label`` mark an arena's contender (§21).

    ``sample_mode`` ``random`` draws the sampled rows once, from ``sample_seed``
    when given, else from one the run stores (§5 Sampling); the run keeps that
    seed, so resuming it completes the same rows.

    ``seeds_from`` is an earlier run of the project: an image cell asks for the
    seed that run used for the same row and column (§22).

    With ``start_after`` still to come the run is ``waiting``, saying until
    when, and nothing is leased for it before then (§24).
    """
    if not timeout_s > 0:
        raise InvalidRequestError("timeout_s must be more than 0")
    if max_tries < 1:
        raise InvalidRequestError("max_tries must be 1 or more")
    with write(conn):
        preview = preview_run(
            conn,
            project_id,
            models=models,
            sample_rows=sample_rows,
            sample_mode=sample_mode,
            sample_seed=sample_seed,
            priority=priority,
            machine_ids=machine_ids,
            rows=rows,
            column_ids=column_ids,
            version_ids=version_ids,
            dataset_id=dataset_id,
            start_after=start_after,
            image_models=image_models,
            with_dependencies=with_dependencies,
        )
        project = projects.get(conn, project_id)
        assert project is not None  # preview_run checked, in this transaction
        if seeds_from is not None:
            source = runs.get_run(conn, seeds_from)
            if source is None or source.project_id != project_id:
                raise InvalidRequestError("seeds_from: the project has no run with that id")
        dataset = datasets.get_dataset(conn, preview.dataset_id)
        assert dataset is not None  # likewise
        found, _ = _run_columns(
            _columns(conn, project_id, version_ids, image_models),
            column_ids,
            project.context_columns,
            dataset.columns,
            with_dependencies,
        )
        chosen = tuple(found)
        if sample_mode == "random" and sample_seed is None:
            preview = replace(preview, sample_seed=secrets.randbelow(SAMPLE_SEED_SPACE))
        snapshot = RunSnapshot(
            columns=chosen,
            context_columns=project.context_columns,
            models=preview.models,
            machine_ids=_frozen_machines(
                conn,
                [spec for _, _, spec in chosen],
                None if machine_ids is None else set(machine_ids),
                project.allowed_machines,
            ),
            timeout_s=timeout_s,
            max_tries=max_tries,
        )
        run = runs.create_run(
            conn,
            project_id,
            preview.dataset_id,
            runs.next_run_number(conn, project_id),
            snapshot,
            priority=priority,
            sample_rows=sample_rows if rows is None else 0,
            sample_seed=preview.sample_seed,
            arena_id=arena_id,
            arena_label=arena_label,
            start_after=preview.start_after,
        )
        if seeds_from is not None:
            repo_images.set_seeds_from(conn, run.id, seeds_from)
            run = replace(run, seeds_from=seeds_from)
        if rows is not None:
            _materialise(conn, run, while_status="draft", only=sorted(set(rows)))
    if rows is None:
        _materialise(conn, run, while_status="draft")
    started = _start(conn, run.id)
    return CreatedRun(run.id, run.number, started.status, preview)


def _latest_columns(conn: sqlite3.Connection, project_id: str) -> list[tuple[str, str, ColumnSpec]]:
    """``(column_id, version_id, spec)`` of the active columns, by position."""
    found: list[tuple[str, str, ColumnSpec]] = []
    for column in columns.list_columns(conn, project_id):
        version = columns.latest_version(conn, column.id)
        if version is not None:
            found.append((column.id, version.id, version.spec))
    return found


def _columns(
    conn: sqlite3.Connection,
    project_id: str,
    version_ids: Mapping[str, str] | None,
    image_models: Mapping[str, str] | None = None,
) -> list[tuple[str, str, ColumnSpec]]:
    """:func:`_latest_columns`, each in the version ``version_ids`` names for
    it, an image column with the model ``image_models`` names for it."""
    latest = _latest_columns(conn, project_id)
    unknown = set(version_ids or ()) - {column_id for column_id, _, _ in latest}
    if unknown:
        raise NotFoundError(f"the project has no column with id {sorted(unknown)[0]}")
    found: list[tuple[str, str, ColumnSpec]] = []
    for column_id, version_id, spec in latest:
        pinned = (version_ids or {}).get(column_id)
        if pinned is not None and pinned != version_id:
            version = columns.get_version(conn, pinned)
            if version is None or version.column_id != column_id:
                raise NotFoundError(f"the column {spec.name!r} has no version with id {pinned}")
            version_id, spec = version.id, version.spec
        if (model := (image_models or {}).get(column_id)) is not None:
            spec = with_image_model(spec, model)
        found.append((column_id, version_id, spec))
    return found


def _run_columns(
    every: list[tuple[str, str, ColumnSpec]],
    column_ids: Collection[str] | None,
    context_columns: tuple[str, ...] | None,
    input_columns: Sequence[str],
    with_dependencies: bool,
) -> tuple[list[tuple[str, str, ColumnSpec]], tuple[AddedColumn, ...]]:
    """The columns a run freezes, by position: all of ``every``, or those of
    ``column_ids`` and, ``with_dependencies``, the ones they depend on (§6);
    and which of them were added."""
    if column_ids is None:
        return every, ()
    if not column_ids:
        raise InvalidRequestError("choose at least one column, or choose none to run them all")
    position = {column_id: place for place, (column_id, _, _) in enumerate(every)}
    unknown = set(column_ids) - set(position)
    if unknown:
        raise NotFoundError(f"the project has no column with id {sorted(unknown)[0]}")
    wanted = {position[column_id] for column_id in column_ids}
    if not with_dependencies:
        return [every[place] for place in sorted(wanted)], ()
    specs = [spec for _, _, spec in every]
    taken = columns_needed(specs, context_columns, input_columns, wanted)
    added = tuple(
        AddedColumn(every[place][0], specs[place].name, tuple(specs[i].name for i in needed_by))
        for place, needed_by in taken.items()
        if place not in wanted
    )
    return [every[place] for place in taken], added


def _sampled_rows(conn: sqlite3.Connection, run: runs.Run) -> list[int]:
    """The row indexes a random-sample run takes, drawn again from its stored
    seed: the same seed gives the same rows, so completing a run never takes
    other rows than the ones it started with."""
    assert run.sample_seed is not None and run.sample_rows is not None
    total = datasets.count_rows(conn, run.dataset_id)
    return sampled_row_idxs(run.sample_seed, total, min(run.sample_rows, total))


def _materialise(
    conn: sqlite3.Connection,
    run: runs.Run,
    *,
    while_status: str,
    only: Sequence[int] | None = None,
) -> None:
    """Write the run's missing cells, chunk by chunk, while it has that status.

    Writing only what is missing makes it safe to run twice, so an interrupted
    or stopped creation can be completed. A cell whose condition no model
    answer can change is stored ``skipped`` at once, without a call.

    A run with a ``sample_seed`` takes its rows from that seed alone (§5
    Sampling), whichever way it is completed.
    """
    if only is None and run.sample_seed is not None:
        only = _sampled_rows(conn, run)
    total = datasets.count_rows(conn, run.dataset_id)
    if run.sample_rows is not None:
        total = min(total, run.sample_rows)
    if only is not None:
        total = len(only)
    spec_columns = run.snapshot.columns
    if sum(cells.status_counts(conn, run.id).values()) >= total * len(spec_columns):
        return
    names = [spec.name for _, _, spec in spec_columns]
    early = [
        (column_id, spec.condition)
        for position, (column_id, _, spec) in enumerate(spec_columns)
        if spec.condition is not None and spec.condition.field.strip() not in names[:position]
    ]
    step = max(1, CHUNK_CELLS // len(spec_columns))
    for start in range(0, total, step):
        if only is None:
            batch = datasets.get_rows(
                conn, run.dataset_id, offset=start, limit=min(step, total - start)
            )
        else:
            batch = [
                datasets.get_rows(conn, run.dataset_id, offset=idx, limit=1)[0]
                for idx in only[start : start + step]
            ]
        if not batch:
            return
        with write(conn):
            current = runs.get_run(conn, run.id)
            if current is None or current.status != while_status:
                return
            first, last = batch[0][0], batch[-1][0]
            existing = cells.cell_ids_in_rows(conn, run.id, first, last)
            missing = [
                (idx, column_id, version_id)
                for idx, _ in batch
                for column_id, version_id, _ in spec_columns
                if (idx, column_id) not in existing
            ]
            cells.materialise(conn, run.id, missing)
            if run.seeds_from is not None and missing:
                repo_images.copy_seeds(conn, run.id, run.seeds_from, first, last)
            if not early or not missing:
                continue
            ids = cells.cell_ids_in_rows(conn, run.id, first, last)
            new = {(idx, column_id) for idx, column_id, _ in missing}
            for idx, data in batch:
                for column_id, condition in early:
                    if (idx, column_id) in new and not evaluate_condition(condition, data):
                        cells.mark_skipped(conn, ids[idx, column_id], value=skip_value(condition))


def _start(conn: sqlite3.Connection, run_id: str) -> runs.Run:
    """``draft → running``, or ``waiting`` when it is scheduled for later or no
    trusted machine was found."""
    with write(conn):
        run = _require_run(conn, run_id)
        if run.status != "draft":
            return run
        status, reason = "running", None
        later = not_started(run.start_after, local_now())
        if later is not None:
            status, reason = "waiting", later
        elif not run.snapshot.machine_ids:
            project = projects.get(conn, run.project_id)
            kinds = dict.fromkeys(k for _, _, spec in run.snapshot.columns for k in kinds_of(spec))
            choices = [
                assess_machine(
                    machine,
                    host,
                    models=run.snapshot.models,
                    run_machines=None,
                    project_machines=project.allowed_machines if project else None,
                )
                for machine, host in _fleet(conn)
                if any(host.kind in HOST_KINDS[kind] for kind in kinds)
            ]
            if not any(choice.allowed for choice in choices):
                status, reason = "waiting", describe_wait(choices, next(iter(kinds)))
        runs.set_status(conn, run_id, status, wait_reason=reason, started_at=now())
        return _require_run(conn, run_id)


def skip_value(condition: Condition) -> str:
    """What a skipped cell holds: the column's default, "N/A" if unset (§6)."""
    return condition.default.strip() or "N/A"


# --- what a person does to a run ----------------------------------------------


def pause_run(conn: sqlite3.Connection, run_id: str) -> RunSummary:
    """Nothing new is leased; requests already sent finish and are recorded."""
    if runs.pause_run(conn, run_id) is None:
        _refuse(conn, run_id, done="paused", action="only a running or waiting run can be paused")
    return run_summary(conn, run_id)


def stop_run(conn: sqlite3.Connection, run_id: str) -> RunSummary:
    """Open cells are cancelled; the engine abandons the requests in flight."""
    if runs.stop_run(conn, run_id) is None:
        _refuse(conn, run_id, done="stopped", action="a finished run cannot be stopped")
    return run_summary(conn, run_id)


def resume_run(conn: sqlite3.Connection, run_id: str) -> RunSummary:
    """Continue a paused, waiting or stopped run, or finish creating a draft.
    A start time still to come holds: the run is ``waiting`` for it again."""
    run = _require_run(conn, run_id)
    if run.status == "draft":
        _materialise(conn, run, while_status="draft")
        _start(conn, run_id)
    elif run.status in ("paused", "waiting", "stopped"):
        if run.status == "stopped":  # it may have been stopped while being created
            _materialise(conn, run, while_status="stopped")
        later = not_started(run.start_after, local_now())
        with write(conn):
            if runs.resume_run(conn, run_id) is None:
                _refuse(conn, run_id, done="running", action="it cannot be resumed now")
            elif later is not None:
                runs.set_status(conn, run_id, "waiting", wait_reason=later, expected=("running",))
    elif run.status != "running":
        raise NotAllowedError(
            f"run {run.number} is {run.status}; use retry failed, or run a cell again"
        )
    return run_summary(conn, run_id)


def retry_failed(conn: sqlite3.Connection, run_id: str) -> RunSummary:
    """Failed cells that no person answered go back to ``pending``; a finished
    run runs again. A paused, waiting or stopped run keeps its status."""
    run = _require_run(conn, run_id)
    if run.status == "draft":
        raise NotAllowedError(f"run {run.number} is still being created")
    with write(conn):
        if cells.has_status(conn, run_id, "failed"):
            repo_images.reseed_failed(
                conn, run_id, [cid for cid, _, spec in run.snapshot.columns if is_image(spec)]
            )
            runs.retry_failed_run(conn, run_id)
    return run_summary(conn, run_id)


def rerun_cell(
    conn: sqlite3.Connection, cell_id: int, *, same_seed: bool = False
) -> cells.CellView:
    """Ask a ``done``, ``failed`` or ``skipped`` cell again; its reviews go.

    An image cell asks for a new seed, or with ``same_seed`` for that of the
    image it holds (§22); its earlier images are kept.
    """
    cell = _require_cell(conn, cell_id)
    run = _require_run(conn, cell.run_id)
    if run.status == "draft":
        raise NotAllowedError(f"run {run.number} is still being created")
    with write(conn):
        pictured = is_image(_spec_of(run, cell.column_id))
        seed: int | None = None
        if pictured:  # read before the reviews, which may name the image, are gone
            seed = (
                repo_images.shown_seed(conn, cell_id)
                if same_seed
                else secrets.randbelow(MAX_SEED + 1)
            )
        if cells.rerun_cell(conn, cell_id) is None:
            raise NotAllowedError(
                f"only a done, failed or skipped cell can be run again; this one is {cell.status}"
            )
        votes.clear(conn, cell_id)  # a failed cell's too (§19: a re-run starts over)
        if seed is not None:
            repo_images.set_seed(conn, cell_id, seed)
    return _cell_view(conn, cell_id)


def _spec_of(run: runs.Run, column_id: str) -> ColumnSpec:
    return next(spec for cid, _, spec in run.snapshot.columns if cid == column_id)


def review_cell(
    conn: sqlite3.Connection, cell_id: int, action: str, value: str | None = None
) -> cells.CellView:
    """Accept, edit or reject an answer (§5). The stored answer is never
    overwritten.

    An ``edit`` is checked against the column's type and can answer a ``failed``
    cell; on a finished run, cells it unblocks make the run ``running`` again.
    In an image column it chooses one of the cell's images: its value is that
    image's file (§22).
    """
    if action not in reviews.ACTIONS:
        raise InvalidRequestError(f"unknown review action {action!r}")
    with write(conn):
        cell = _require_cell(conn, cell_id)
        run = _require_run(conn, cell.run_id)
        allowed = ("done", "skipped", "failed") if action == "edit" else ("done", "skipped")
        if run.status == "draft" or cell.status not in allowed:
            raise NotAllowedError(f"a {cell.status} cell cannot take the review {action!r}")
        stored: str | None = None
        if action == "edit":
            if value is None:
                raise InvalidRequestError("an edit needs a value")
            spec = _spec_of(run, cell.column_id)
            if is_image(spec):
                held = repo_images.of_cells(conn, [cell_id]).get(cell_id, [])
                if value not in {image.file for image in held}:
                    raise InvalidRequestError(
                        "choose one of this cell's images: the value is its file path"
                    )
                stored = value
            else:
                stored = canonical_value(spec, value)
        reviews.add_review(conn, cell_id, action, stored)
        if action == "edit":
            reopen_if_ready(conn, run.id)
    return _cell_view(conn, cell_id)


def reopen_if_ready(conn: sqlite3.Connection, run_id: str) -> bool:
    """``finished|finished_with_errors → running`` when cells became ready.

    DESIGN §6 does not say this: an ``edit`` of a failed cell unblocks the
    cells that depend on it, and without it they would never run.
    """
    with write(conn):
        run = runs.get_run(conn, run_id)
        if run is None or run.status not in _FINISHED:
            return False
        if not cells.ready_pending_cells(conn, run_id, limit=1):
            return False
        return runs.reopen_finished_run(conn, run_id) is not None


def canonical_value(spec: ColumnSpec, value: str) -> str:
    """A person's answer, checked and written the way a model's would be (§7)."""
    answer: Any = value
    if spec.type is AnswerType.CATEGORY and not spec.options and options_source(spec):
        # Which values the row's passages offered is not known here (§23).
        if not value.strip():
            raise InvalidRequestError("the answer is empty")
        return value.strip()
    if spec.type in (AnswerType.BOOL, AnswerType.CATEGORY):
        options = ("yes", "no") if spec.type is AnswerType.BOOL else spec.options
        wanted = value.strip().casefold()
        matches = [value] if value in options else []
        matches += [option for option in options if option.casefold() == wanted]
        if not matches:
            raise InvalidRequestError(f"{value!r} is not one of {', '.join(options)}")
        answer = matches[0]
    elif spec.type in (AnswerType.NUMBER, AnswerType.JSON):
        try:
            answer = json.loads(value)
        except (ValueError, RecursionError) as error:
            raise InvalidRequestError(f"not valid {spec.type}: {error}") from error
    reply = CompletionResult(
        text=json.dumps({"answer": answer}),
        prompt_tokens=0,
        completion_tokens=0,
        thinking_chars=0,
        elapsed_ms=0,
        served_by="",
        model="",
        finish_reason="stop",
    )
    parsed = parse_completion(reply, replace(spec, explain=False))
    if parsed.value is None:
        raise InvalidRequestError(parsed.error)
    return parsed.value


def _require_run(conn: sqlite3.Connection, run_id: str) -> runs.Run:
    run = runs.get_run(conn, run_id)
    if run is None:
        raise NotFoundError(f"no run with id {run_id}")
    return run


def _require_cell(conn: sqlite3.Connection, cell_id: int) -> cells.Cell:
    try:
        return cells.get_cell(conn, cell_id)
    except KeyError:
        raise NotFoundError(f"no cell with id {cell_id}") from None


def _cell_view(conn: sqlite3.Connection, cell_id: int) -> cells.CellView:
    view = cells.get_cell_view(conn, cell_id)
    if view is None:
        raise NotFoundError(f"no cell with id {cell_id}")
    return view


def _refuse(conn: sqlite3.Connection, run_id: str, *, done: str, action: str) -> None:
    """Raise for a refused transition, unless the run already is where it was
    asked to go: asking twice is not an error."""
    run = _require_run(conn, run_id)
    if run.status != done:
        raise NotAllowedError(f"run {run.number} is {run.status}; {action}")


# --- prompts ------------------------------------------------------------------


@dataclass(frozen=True)
class CellPrompt:
    """Exactly what a cell's request carries (§7)."""

    messages: tuple[dict[str, str], ...]
    schema: dict[str, Any]


def max_tokens_for(spec: ColumnSpec) -> int:
    if spec.max_tokens is not None:
        return spec.max_tokens
    return 1024 if spec.think is Think.OFF else 8000


def build_prompt(
    snapshot: RunSnapshot,
    position: int,
    input_columns: Sequence[str],
    row: Mapping[str, str],
    outputs: Mapping[str, cells.RowCell],
    *,
    before_task: Sequence[str] = (),
    after_task: Sequence[str] = (),
    extra: Mapping[str, Any] | None = None,
) -> CellPrompt:
    """The messages and schema of the column at ``position`` for one row, from
    the frozen snapshot and the row's effective values so far. The last three
    arguments add to them: see ``build_messages`` and ``build_schema``.

    An image column sends its rendered prompt alone, with no schema (§22)."""
    spec = snapshot.columns[position][2]
    record, context = record_and_context(snapshot, position, input_columns, row, outputs)
    if is_image(spec):
        prompt = render_prompt(spec.prompt, context)
        return CellPrompt(messages=({"role": "user", "content": prompt},), schema={})
    condition_context: ConditionContext | None = None
    condition = spec.condition
    if condition is not None and condition.send_context:
        for earlier in range(position):
            column_id, _, other = snapshot.columns[earlier]
            cell = outputs.get(column_id)
            generated = cell is not None and cell.status == "done" and cell.review != "reject"
            if other.name != condition.field.strip() or cell is None or not generated:
                continue
            _, other_context = record_and_context(snapshot, earlier, input_columns, row, outputs)
            condition_context = ConditionContext(
                column=other.name,
                prompt=render_prompt(other.prompt, other_context),
                answer=cell.effective_value or "",
                # An edited answer is a person's: the model's reasons for its own
                # answer do not belong to it.
                explanation="" if cell.review == "edit" else cell.explanation or "",
            )
    return CellPrompt(
        messages=build_messages(
            spec,
            record,
            context,
            condition_context,
            before_task=before_task,
            after_task=after_task,
        ),
        schema=build_schema(spec, extra),
    )


def record_and_context(
    snapshot: RunSnapshot,
    position: int,
    input_columns: Sequence[str],
    row: Mapping[str, str],
    outputs: Mapping[str, cells.RowCell],
) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """The row as the column at ``position`` may see it: every value so far in
    display order, and those in its resolved context (§7)."""
    record = [(name, row.get(name, "")) for name in input_columns]
    for column_id, _, spec in snapshot.columns[:position]:
        cell = outputs.get(column_id)
        if cell is not None and (cell.status in ("done", "skipped") or cell.review == "edit"):
            record.append((spec.name, cell.effective_value or ""))
    values = dict(record)
    names = resolve_context(
        snapshot.columns[position][2].context,
        snapshot.context_columns,
        input_columns,
        [spec.name for _, _, spec in snapshot.columns[:position]],
    )
    return record, {name: values[name] for name in names if name in values}


def cell_prompt(conn: sqlite3.Connection, cell_id: int) -> CellPrompt:
    """The prompt of a cell as it would be sent now (§11 cell detail)."""
    cell = _require_cell(conn, cell_id)
    run = _require_run(conn, cell.run_id)
    dataset = datasets.get_dataset(conn, run.dataset_id)
    if dataset is None:
        raise NotFoundError(f"run {run.number} has lost its data")
    row = datasets.get_rows(conn, dataset.id, offset=cell.row_idx, limit=1)[0][1]
    position = next(
        i for i, (column_id, _, _) in enumerate(run.snapshot.columns) if column_id == cell.column_id
    )
    outputs = {c.column_id: c for c in cells.row_cells(conn, run.id, cell.row_idx)}
    spec = run.snapshot.columns[position][2]
    additions = first_call_additions(spec)
    wanted = lookup_of(spec)
    if wanted is not None:  # the block that was sent, or where it will go
        files = repo_reference.files_of_run(conn, run.project_id, run.created_at)
        found = repo_reference.passages(
            conn, [f.id for f in files], repo_reference.cell_sources(conn, cell_id)
        )
        block = reference_block(found) if found else pending_block(wanted.top_k)
        additions["before_task"] = (block,)
        if wanted.options_from is not None:
            options = options_in((text for _, text in found), wanted.options_from)
            snapshot = with_options(run.snapshot, position, options)
            return build_prompt(snapshot, position, dataset.columns, row, outputs, **additions)
    return build_prompt(run.snapshot, position, dataset.columns, row, outputs, **additions)


# --- RunSummary (§11), computed here and nowhere else --------------------------


@dataclass(frozen=True)
class RunCounts:
    """``pending`` leaves out ``blocked``, so the parts add up to ``total``."""

    total: int
    pending: int
    leased: int
    done: int
    skipped: int
    failed: int
    blocked: int
    cancelled: int


@dataclass(frozen=True)
class MachineSummary:
    id: str
    name: str
    state: str
    """``working``, ``idle``, ``drained``, ``down`` or ``not_allowed``."""
    in_flight: int
    slots: int
    rate_per_min: float


@dataclass(frozen=True)
class CutOffColumn:
    """A column's cells left without an answer, or flagged, because a reply was
    cut off at the token limit."""

    column: str
    cells: int


@dataclass(frozen=True)
class RunSummary:
    id: str
    project_id: str
    project_name: str
    number: int
    status: str
    wait_reason: str | None
    counts: RunCounts
    needs_review: int
    rate_per_min: float
    eta_seconds: int | None
    started_at: str | None
    finished_at: str | None
    machines: tuple[MachineSummary, ...]
    last_seq: int
    """The newest change of the run's cells; where an event stream starts."""
    cut_off: tuple[CutOffColumn, ...] = ()
    """By position; a column with no such cell is left out."""


def run_summary(conn: sqlite3.Connection, run_id: str) -> RunSummary:
    """The §11 RunSummary. ``dataclasses.asdict`` gives its JSON shape."""
    run = _require_run(conn, run_id)
    project = projects.get(conn, run.project_id)
    # Read before the counts: a change in between is then replayed, not lost.
    last_seq = cells.last_seq(conn, run_id)
    found = cells.status_counts(conn, run_id)
    blocked = len(cells.blocked_pending_cell_ids(conn, run_id)) if found.get("pending") else 0
    cut = cells.count_by_reason(conn, run_id, CUT_OFF)
    counts = RunCounts(
        total=sum(found.values()),
        pending=found.get("pending", 0) - blocked,
        leased=found.get("leased", 0),
        done=found.get("done", 0),
        skipped=found.get("skipped", 0),
        failed=found.get("failed", 0),
        blocked=blocked,
        cancelled=found.get("cancelled", 0),
    )
    # The rate is over the last minute, or less for a run younger than that.
    window = RATE_WINDOW_S
    if run.started_at is not None:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(run.started_at)).total_seconds()
        window = min(RATE_WINDOW_S, max(age, 1.0))
    moving = run.status in ("running", "waiting", "paused")
    activity = {a.machine_id: a for a in cells.machine_activity(conn, run_id, RATE_WINDOW_S)}

    def per_minute(done: int) -> float:
        return round(done * 60.0 / window, 1) if moving else 0.0

    rate = per_minute(sum(a.done_in_window for a in activity.values()))
    eta: int | None = None
    if run.status == "running" and rate > 0:
        eta = round((counts.pending + counts.leased) * 60.0 / rate)

    # A router names the machine only in its reply, so its cells in flight
    # carry none: a backend that just answered counts as working then.
    unattributed = activity[None].in_flight if None in activity else 0
    machines: list[MachineSummary] = []
    kinds = {kind for _, _, spec in run.snapshot.columns for kind in kinds_of(spec)}
    for machine, host in _fleet(conn):
        if not any(host.kind in HOST_KINDS[kind] for kind in kinds):
            continue  # an image server has no part in a run of text, nor the reverse
        choice = assess_machine(
            machine,
            host,
            models=run.snapshot.models,
            run_machines=run.snapshot.machine_ids or None,
            project_machines=project.allowed_machines if project else None,
        )
        seen = activity.get(machine.id)
        in_flight = seen.in_flight if seen else 0
        done = seen.done_in_window if seen else 0
        if not choice.allowed:
            state = "not_allowed"
        elif machine.drained:
            state = "drained"
        elif not machine.healthy or not host.enabled:
            state = "down"
        elif in_flight or (host.kind == "router" and unattributed and done):
            state = "working"
        else:
            state = "idle"
        machines.append(
            MachineSummary(
                id=machine.id,
                name=machine.name,
                state=state,
                in_flight=in_flight,
                slots=machine.slots,
                rate_per_min=per_minute(done),
            )
        )
    return RunSummary(
        id=run.id,
        project_id=run.project_id,
        project_name=project.name if project else "",
        number=run.number,
        status=run.status,
        wait_reason=run.wait_reason,
        counts=counts,
        needs_review=cells.count_needs_review(conn, run_id),
        rate_per_min=rate,
        eta_seconds=eta,
        started_at=run.started_at,
        finished_at=run.finished_at,
        machines=tuple(machines),
        last_seq=last_seq,
        cut_off=tuple(
            CutOffColumn(spec.name, cut[column_id])
            for column_id, _version, spec in run.snapshot.columns
            if column_id in cut
        ),
    )
