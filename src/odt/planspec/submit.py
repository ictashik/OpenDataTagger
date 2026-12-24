"""``apply`` (PLANSPEC §4): bring the database to what the plan says. Applying
the same plan twice creates nothing the second time.

Run creation is the engine's (T15), so it is passed in as :class:`CreateRun`.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from odt.db import repo_columns, repo_datasets, repo_projects, repo_reference, repo_runs
from odt.db._common import new_id
from odt.db.connection import write
from odt.domain.chunking import lookup_of
from odt.domain.extra import ExtraError
from odt.engine.runs import RunError, default_data_dir
from odt.ingest import IngestError, Table, gold, store_table
from odt.ingest.image_inputs import ImageFileError, import_images
from odt.ingest.image_inputs import discard as discard_images
from odt.ingest.reference import Added
from odt.planspec import assets
from odt.planspec.checks import check
from odt.planspec.compiler import Compiled, RunRequest
from odt.planspec.data import LoadedData, SkippedFile, plan_roots
from odt.planspec.machines import (
    MachineChoice,
    judging_moment,
    machine_choices,
    narrow,
    requested_ids,
    unserved,
    wanted_models,
)
from odt.planspec.problems import PlanError, Problem, fail, pointer

NOTHING_ALLOWED = Problem(
    pointer("run", "machines"),
    "the project allows none of these machines",
    "name a machine the project allows; only a person can widen that",
)


class CreateRun(Protocol):
    """Creates and starts a run of the project's active columns over
    ``dataset_id``; returns the run's id.

    It is called inside :func:`apply`'s open write transaction: use ``conn``
    (``odt.db.write`` joins the transaction), do not commit and do not open
    another connection. An exception undoes everything ``apply`` did. The
    project's ``allowed_machines`` is already what the plan narrowed it to; the
    snapshot's machines must stay within it (I4). ``start_after`` is the plan's
    ``run.schedule.start_after`` (DESIGN §24), or None.
    """

    def __call__(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        dataset_id: str,
        *,
        models: tuple[str, ...],
        sample_rows: int | None,
        priority: int,
        start_after: str | None,
    ) -> str: ...


@dataclass(frozen=True)
class AppliedGold:
    """What one column's ``quality.gold`` did to the gold set."""

    column: str
    source: str
    """As recorded, which through MCP is ``agent``."""
    stored: int
    kept_human: int
    """An agent's labels left out because a person's is there."""
    skipped: int
    """Rows whose answer column is empty."""
    rejected: tuple[gold.Rejected, ...]
    """Values of the answer column that are not answers of the column; their
    ``row`` counts from 1, as the plan's does."""


@dataclass(frozen=True)
class AppliedReference:
    """One of the plan's reference files, as the project now has it."""

    filename: str
    passages: int
    status: str
    """``pending`` until the engine has made its vectors."""
    added: bool
    """False when it was attached already."""


@dataclass(frozen=True)
class Applied:
    project_id: str
    dataset_id: str
    rows: int
    run_id: str | None  # None when the plan has no run
    existing: bool  # the run was already there
    skipped_files: tuple[SkippedFile, ...]
    machines: tuple[MachineChoice, ...]  # empty when the plan has no run
    warnings: tuple[str, ...]
    archived: tuple[str, ...] = ()
    """The columns the plan does not list, which this archived."""
    gold: tuple[AppliedGold, ...] = ()
    references: tuple[AppliedReference, ...] = ()
    image_files: int = 0
    """The different image files of ``data.images``, now kept in the project."""


def find_project(conn: sqlite3.Connection, compiled: Compiled) -> repo_projects.Project | None:
    """The project the plan names; :class:`PlanError` when it cannot be used."""
    named = [p for p in repo_projects.list_projects(conn) if p.name == compiled.name]
    at = pointer("name")
    if len(named) > 1:
        raise fail(at, f"{len(named)} projects are called {compiled.name!r}", "use another name")
    if named and named[0].mode != "text":
        raise fail(at, f"{compiled.name!r} is an image project", "use another name")
    return named[0] if named else None


def _set_up_project(
    conn: sqlite3.Connection,
    compiled: Compiled,
    requested: frozenset[str] | None,
    new_project_id: str,
) -> repo_projects.Project:
    """The project of the plan's name, with the plan's context, and its machines
    narrowed to what the plan asks for (never widened). ``new_project_id`` is
    the id it gets when it is created."""
    project = find_project(conn, compiled)
    if project is None:
        allowed = narrow(None, requested)
        return repo_projects.create(
            conn,
            compiled.name,
            context_columns=compiled.context_columns,
            allowed_machines=None if allowed is None else sorted(allowed),
            project_id=new_project_id,
        )
    allowed = narrow(project.allowed_machines, requested)
    if requested is not None and not allowed:
        raise PlanError([NOTHING_ALLOWED])
    context_changed = project.context_columns != compiled.context_columns
    before = None if project.allowed_machines is None else frozenset(project.allowed_machines)
    machines_changed = requested is not None and before != allowed
    if not (context_changed or machines_changed):
        return project
    updated = repo_projects.update(
        conn,
        project.id,
        context_columns=compiled.context_columns if context_changed else None,
        clear_context_columns=context_changed and compiled.context_columns is None,
        allowed_machines=sorted(allowed) if machines_changed and allowed is not None else None,
    )
    assert updated is not None  # found in this transaction
    return updated


def _unlisted_columns(
    conn: sqlite3.Connection, project_id: str, compiled: Compiled
) -> list[repo_columns.Column]:
    """The project's active columns the plan does not list, in their order:
    those :func:`apply` archives."""
    wanted = {spec.name for spec in compiled.columns}
    return [c for c in repo_columns.list_columns(conn, project_id) if c.name not in wanted]


def would_archive(conn: sqlite3.Connection, compiled: Compiled) -> tuple[str, ...]:
    """The names of the columns :func:`apply` would archive; nothing is written."""
    try:
        project = find_project(conn, compiled)
    except PlanError:  # the preview reports it with the machines
        return ()
    if project is None:
        return ()
    return tuple(column.name for column in _unlisted_columns(conn, project.id, compiled))


def _would_lose(conn: sqlite3.Connection, project_id: str, compiled: Compiled) -> list[Problem]:
    """The refusal for a plan that leaves columns out, or nothing."""
    names = ", ".join(repr(c.name) for c in _unlisted_columns(conn, project_id, compiled))
    if not names:
        return []
    return [
        Problem(
            pointer("columns"),
            f"submitting would archive {names}, which the plan does not list",
            "list them in the plan; or, if they should leave the next run, submit with"
            " --archive-unlisted (MCP: archive_unlisted true)",
        )
    ]


def _set_up_columns(
    conn: sqlite3.Connection, project_id: str, compiled: Compiled
) -> tuple[list[tuple[str, str]], tuple[str, ...]]:
    """Make the active columns match the plan: ``(column id, stored spec)`` in
    order, and the names of those archived. A changed spec is a new version, a
    missing column is archived."""
    unlisted = _unlisted_columns(conn, project_id, compiled)
    for column in unlisted:
        repo_columns.set_archived(conn, column.id, True)
    active = {c.name: c for c in repo_columns.list_columns(conn, project_id)}
    result = []
    for position, spec in enumerate(compiled.columns):
        encoded = repo_columns.encode_spec(spec)
        found = active.get(spec.name)
        if found is None:
            column_id = repo_columns.create_column(
                conn, project_id, spec.name, position, spec
            ).column_id
        else:
            column_id = found.id
            latest = repo_columns.latest_version(conn, column_id)
            if latest is None or repo_columns.encode_spec(latest.spec) != encoded:
                repo_columns.edit_spec(conn, column_id, spec)
            if found.position != position:
                repo_columns.set_position(conn, column_id, position)
        result.append((column_id, encoded))
    return result, tuple(column.name for column in unlisted)


def _set_up_dataset(
    conn: sqlite3.Connection, project_id: str, loaded: LoadedData
) -> repo_datasets.Dataset:
    """The project's dataset with this content, made current; else a new one."""
    sha256 = loaded.table.sha256()
    existing = repo_datasets.list_datasets(conn, project_id)
    for dataset in reversed(existing):
        if dataset.sha256 == sha256 and dataset.columns == loaded.table.columns:
            current = repo_datasets.current_dataset(conn, project_id)
            if current is not None and current.id != dataset.id:
                repo_datasets.make_current(conn, dataset.id)
            return dataset
    return store_table(conn, project_id, loaded.table, loaded.label)


def _same_references(conn: sqlite3.Connection, project_id: str, run: repo_runs.Run) -> bool:
    """Whether a new run would look things up in the files ``run`` does: a run
    keeps those it was created with (I2)."""
    try:
        if not any(lookup_of(spec) for _, _, spec in run.snapshot.columns):
            return True
    except ExtraError:
        return False
    then = repo_reference.files_of_run(conn, project_id, run.created_at)
    now = repo_reference.list_files(conn, project_id)
    return {found.id for found in then} == {found.id for found in now}


def _same_start(planned: str | None, stored: str | None) -> bool:
    """Whether a run's start time is the instant a plan asks for: both absent,
    or the same moment written in whatever offset (§24)."""
    if planned is None or stored is None:
        return planned is None and stored is None
    try:
        return datetime.fromisoformat(planned) == datetime.fromisoformat(stored)
    except ValueError:
        return False


def _find_run(
    conn: sqlite3.Connection,
    project: repo_projects.Project,
    dataset_id: str,
    columns: list[tuple[str, str]],
    request: RunRequest,
    sample: int | None,
) -> repo_runs.Run | None:
    """The newest run with the same specs, data, models, sample, start time and
    reference files that is not stopped. A plan's sample is the first rows, so a
    random one is never it. The engine applies the project's machines as they
    are now (I4), so narrowing them does not make a run another run; but an
    unfinished run with none of its machines still allowed could never go on,
    and is passed over."""
    for run in reversed(repo_runs.list_runs(conn, project.id)):
        snapshot = run.snapshot
        if run.status == "stopped" or run.dataset_id != dataset_id or run.sample_rows != sample:
            continue
        if run.sample_seed is not None:
            continue
        specs = [(cid, repo_columns.encode_spec(spec)) for cid, _v, spec in snapshot.columns]
        if specs != columns or snapshot.context_columns != project.context_columns:
            continue
        if not _same_start(request.start_after, run.start_after):
            continue
        if not _same_references(conn, project.id, run):
            continue
        if set(snapshot.models) != set(request.models):
            continue
        allowed = project.allowed_machines
        finished = run.status in ("finished", "finished_with_errors")
        if not finished and allowed is not None and snapshot.machine_ids:
            if not set(snapshot.machine_ids) & set(allowed):
                continue
        return run
    return None


def _outside_warnings(conn: sqlite3.Connection, project: repo_projects.Project) -> list[str]:
    """Unfinished runs that were started with more machines than are allowed now."""
    if project.allowed_machines is None:
        return []
    allowed = set(project.allowed_machines)
    return [
        f"run {run.number} was started with machines the project no longer allows"
        for run in repo_runs.list_runs(conn, project.id)
        if run.status in ("draft", "running", "paused", "waiting")
        and not set(run.snapshot.machine_ids) <= allowed
    ]


def _set_up_gold(
    conn: sqlite3.Connection,
    project_id: str,
    dataset_id: str,
    compiled: Compiled,
    columns: list[tuple[str, str]],
    gold_source: str | None,
) -> list[AppliedGold]:
    """Put the plan's labels into the gold set of this data (§25). Nothing is
    removed; a person's label is never replaced by an agent's."""
    ids = {spec.name: column[0] for spec, column in zip(compiled.columns, columns, strict=True)}
    done = []
    for request in compiled.gold:
        source = gold_source or request.source
        column_id = ids[request.column]
        if request.data_column is None:
            changes = gold.set_labels(
                conn,
                project_id,
                column_id,
                request.labels or (),
                source=source,
                dataset_id=dataset_id,
            )
        else:
            try:  # reads the project's current data, which this is
                changes = gold.labels_from_column(
                    conn, project_id, column_id, request.data_column, source=source
                )
            except RunError as error:
                at = [spec.name for spec in compiled.columns].index(request.column)
                where = pointer("columns", at, "quality", "gold", "column")
                raise fail(where, str(error), "choose another column, or give labels") from None
        done.append(
            AppliedGold(
                column=request.column,
                source=source,
                stored=changes.stored,
                kept_human=changes.kept_human,
                skipped=changes.skipped,
                rejected=tuple(
                    replace(item, row=item.row + 1) if isinstance(item.row, int) else item
                    for item in changes.rejected
                ),
            )
        )
    return done


def _import_images(
    data_dir: Path,
    project_id: str,
    compiled: Compiled,
    loaded: LoadedData,
    base_dir: str | os.PathLike[str],
    roots: Sequence[Path],
    relative: bool,
    created: list[str],
) -> Table:
    """The data with its image files copied into the project (§22); ``created``
    gets the copies this made."""
    if not compiled.data_images:
        return loaded.table
    try:
        found = import_images(
            data_dir,
            project_id,
            loaded.table,
            compiled.data_images,
            base_dir=base_dir,
            roots=roots,
            relative=relative,
        )
    except ImageFileError as error:  # changed since it was checked; no value quoted
        said = f"row {error.row}, column {error.column!r}: {error.why}"
        raise fail(pointer("data", "images"), said, "submit the plan again") from None
    except (IngestError, OSError):
        raise fail(
            pointer("data", "images"), "the images could not be copied", "submit the plan again"
        ) from None
    created.extend(found.created)
    return found.table


def _image_files(compiled: Compiled, table: Table) -> int:
    return len({row[name] for row in table.rows for name in compiled.data_images if row[name]})


def apply(
    plan: Any,
    conn: sqlite3.Connection,
    base_dir: str | os.PathLike[str],
    *,
    create_run: CreateRun | None = None,
    force_new_run: bool = False,
    roots: Sequence[Path] | None = None,
    gold_source: str | None = None,
    data_dir: Path | None = None,
    relative_images: bool = True,
    archive_unlisted: bool = False,
) -> Applied:
    """Apply a plan in one transaction. Raises :class:`PlanError`, and then
    nothing has changed. ``create_run`` is needed when the plan has a ``run``.

    ``gold_source`` records every gold label as that source instead of the one
    the plan claims: MCP passes ``agent`` (§21). Reference files and images are
    copied under ``data_dir`` (by default the engine's). ``relative_images`` is
    as :func:`~odt.planspec.checks.check` takes it.

    A plan that would archive a column of the project is refused unless
    ``archive_unlisted`` says this submission may (PLANSPEC §4).
    """
    checked = check(plan, base_dir, roots=roots, relative_images=relative_images)
    if checked.problems:
        raise PlanError(checked.problems)
    compiled, loaded = checked.compiled, checked.loaded
    assert compiled is not None and loaded is not None  # no problems
    request = compiled.run
    if request is not None and create_run is None:
        raise ValueError("this plan has a run: apply needs create_run")
    folder = default_data_dir() if data_dir is None else data_dir
    allowed_roots = plan_roots(base_dir) if roots is None else tuple(roots)

    before = find_project(conn, compiled)
    project_id = before.id if before else new_id()  # images are copied under it
    copies: list[str] = []
    attached: list[Added] = []
    try:
        # before the transaction: copying many files must not hold the database
        table = _import_images(
            folder,
            project_id,
            compiled,
            loaded,
            base_dir,
            allowed_roots,
            relative_images,
            copies,
        )
        with write(conn):
            requested, problems = requested_ids(conn, request.machines if request else None)
            if problems:
                raise PlanError(problems)
            existing = find_project(conn, compiled)
            if (existing.id if existing else None) != (before.id if before else None):
                raise fail(
                    pointer("name"),
                    "the project changed while the plan was being applied",
                    "submit the plan again",
                )
            allowed_now = existing.allowed_machines if existing else None
            problems = assets.project_reference_problems(
                conn, existing, compiled, checked.references
            )
            problems += unserved(conn, compiled, requested, allowed_now)
            if problems:
                raise PlanError(problems)
            # asked only of a plan that is otherwise good, and never by ``preview`` (§4)
            if existing is not None and not archive_unlisted:
                if lost := _would_lose(conn, existing.id, compiled):
                    raise PlanError(lost)
            project = _set_up_project(conn, compiled, requested, project_id)
            columns, archived = _set_up_columns(conn, project.id, compiled)
            if compiled.references is not None:  # before the run: it freezes the files (I2)
                assets.attach(
                    conn, folder, project.id, compiled.references, checked.references, attached
                )
            dataset = _set_up_dataset(conn, project.id, replace(loaded, table=table))
            labelled = _set_up_gold(conn, project.id, dataset.id, compiled, columns, gold_source)
            warnings = _outside_warnings(conn, project)
            files = repo_reference.list_files(conn, project.id)
            vectors = assets.embedding_model(compiled, files)
            if compiled.references is not None:
                warnings += [
                    f"the project also looks things up in {name!r}, which the plan does not name"
                    for name in assets.unnamed_files(files, checked.references)
                ]
            run_id, again, machines = None, False, []
            if request is not None and create_run is not None:
                # a sample of every row is the full run
                sample = request.sample
                if sample is not None and sample >= dataset.row_count:
                    sample = None
                machines = machine_choices(
                    conn,
                    **wanted_models(compiled, vectors),
                    allowed=project.allowed_machines,
                    requested=requested,
                    moment=judging_moment(request.start_after),
                )
                found = None
                if not force_new_run:
                    found = _find_run(conn, project, dataset.id, columns, request, sample)
                if found is not None:
                    run_id, again = found.id, True
                else:
                    run_id = create_run(
                        conn,
                        project.id,
                        dataset.id,
                        models=request.models,
                        sample_rows=sample,
                        priority=request.priority,
                        start_after=request.start_after,
                    )
    except BaseException:  # the rows are rolled back: so are the files
        assets.discard(folder, attached)
        discard_images(folder, copies)
        raise
    named = {item.label for item in checked.references}
    new_files = {item.file.filename for item in attached if item.created}
    return Applied(
        project_id=project.id,
        dataset_id=dataset.id,
        rows=dataset.row_count,
        run_id=run_id,
        existing=again,
        skipped_files=loaded.skipped,
        machines=tuple(machines),
        warnings=tuple(warnings),
        archived=archived,
        gold=tuple(labelled),
        references=tuple(
            AppliedReference(
                found.filename, found.chunk_count, found.status, found.filename in new_files
            )
            for found in files
            if found.filename in named
        ),
        image_files=_image_files(compiled, table),
    )
