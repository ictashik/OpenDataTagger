"""Getting gold in (DESIGN §21): labels, a run's reviews, a data column, a file;
and the queue of rows still to label.

Every label is checked and written the way the column's type writes a model's
answer; one that does not fit is reported and not stored. ``source`` is
``human`` for the web app and the CLI, ``agent`` for what arrives through MCP;
an agent's label never replaces or removes a person's.
"""

from __future__ import annotations

import os
import random
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from odt.contracts import ColumnSpec
from odt.db import (
    repo_cells,
    repo_columns,
    repo_datasets,
    repo_gold,
    repo_projects,
    repo_runs,
    write,
)
from odt.domain import column_dependencies, resolve_context
from odt.domain.extra import images_waited_for
from odt.engine.runs import InvalidRequestError, NotFoundError, canonical_value
from odt.ingest.tables import read_table

#: The columns of a labels file.
FILE_COLUMNS = ("row", "value")


@dataclass(frozen=True)
class Rejected:
    row: int | str
    """The row index, or what stood where one was expected."""
    value: str
    reason: str


@dataclass(frozen=True)
class Changes:
    """What one call did."""

    dataset_id: str
    stored: int = 0
    removed: int = 0
    kept_human: int = 0
    """An agent's labels left out because a person's is there."""
    skipped: int = 0
    """Nothing to take: an empty value, a rejected answer."""
    rejected: tuple[Rejected, ...] = ()


@dataclass(frozen=True)
class Queue:
    dataset_id: str
    columns: tuple[str, ...]
    total: int
    labelled: int
    rows: tuple[tuple[int, dict[str, str]], ...]
    """``(row, data)`` of rows without a label, in a stable sampled order."""


@dataclass(frozen=True)
class Target:
    """The column gold is for."""

    project: repo_projects.Project
    column: repo_columns.Column
    version: repo_columns.ColumnVersion

    @property
    def spec(self) -> ColumnSpec:
        return self.version.spec


def target(conn: sqlite3.Connection, project_id: str, column_id: str) -> Target:
    project = repo_projects.get(conn, project_id)
    if project is None:
        raise NotFoundError(f"no project with id {project_id}")
    column = repo_columns.get_column(conn, column_id)
    version = repo_columns.latest_version(conn, column_id)
    if column is None or version is None or column.project_id != project_id or column.archived:
        raise NotFoundError(f"the project has no column with id {column_id}")
    return Target(project, column, version)


def current_dataset(conn: sqlite3.Connection, project_id: str) -> repo_datasets.Dataset:
    dataset = repo_datasets.current_dataset(conn, project_id)
    if dataset is None:
        raise InvalidRequestError("the project has no data; add a data file first")
    return dataset


def own_dataset(conn: sqlite3.Connection, project_id: str, dataset_id: str) -> repo_datasets.Dataset:
    """The project's dataset ``dataset_id``; labels pinned to another project's
    data are refused, as unknown ones are."""
    dataset = repo_datasets.get_dataset(conn, dataset_id)
    if dataset is None or dataset.project_id != project_id:
        raise NotFoundError(f"the project has no dataset with id {dataset_id}")
    return dataset


def sampled_order(column_id: str, dataset_id: str, rows: int) -> list[int]:
    """Every row index in an order that looks random and never changes, so that
    a labeller sees a sample of the data and can stop at any point."""
    return random.Random(f"{column_id}:{dataset_id}").sample(range(rows), rows)


def needed_columns(
    conn: sqlite3.Connection,
    project: repo_projects.Project,
    input_columns: Sequence[str],
    column_id: str,
    version_id: str | None = None,
) -> dict[str, ColumnSpec]:
    """``{column_id: spec}`` of a column (in ``version_id``) and of every column
    it depends on (§6), by position."""
    specs: list[tuple[str, ColumnSpec]] = []
    for column in repo_columns.list_columns(conn, project.id):
        version = repo_columns.latest_version(conn, column.id)
        if column.id == column_id and version_id is not None:
            version = repo_columns.get_version(conn, version_id)
            if version is None or version.column_id != column_id:
                raise NotFoundError(f"the column has no version with id {version_id}")
        if version is not None:
            specs.append((column.id, version.spec))
    position = {cid: i for i, (cid, _) in enumerate(specs)}
    if column_id not in position:
        raise NotFoundError(f"the project has no column with id {column_id}")
    by_name = {spec.name: i for i, (_, spec) in enumerate(specs)}
    wanted = {position[column_id]}
    for i in range(position[column_id], -1, -1):  # dependencies point backwards
        if i not in wanted:
            continue
        spec = specs[i][1]
        names = column_dependencies(
            spec.context,
            project.context_columns,
            input_columns,
            [other.name for _, other in specs[:i]],
            spec.condition.field if spec.condition is not None else "",
            images_waited_for(spec),
        )
        wanted.update(by_name[name] for name in names)
    return {cid: spec for i, (cid, spec) in enumerate(specs) if i in wanted}


def _shown_to(
    conn: sqlite3.Connection, found: Target, input_columns: Sequence[str], data_column: str
) -> str | None:
    """The name of a column whose model would see ``data_column``: the gold
    column itself, or one whose answer it is given."""
    needed = needed_columns(conn, found.project, input_columns, found.column.id)
    outputs = [c.name for c in repo_columns.list_columns(conn, found.project.id)]
    for spec in needed.values():
        context = resolve_context(
            spec.context,
            found.project.context_columns,
            input_columns,
            outputs[: outputs.index(spec.name)],
        )
        if data_column in context:
            return spec.name
    return None


def set_labels(
    conn: sqlite3.Connection,
    project_id: str,
    column_id: str,
    labels: Iterable[tuple[int, str | None]],
    *,
    source: str = "human",
    dataset_id: str | None = None,
) -> Changes:
    """Set, or with a value of None remove, labels of ``(row, value)``, on the
    project's current data unless ``dataset_id`` says otherwise."""
    if source not in repo_gold.SOURCES:
        raise InvalidRequestError(f"unknown label source {source!r}")
    with write(conn):
        found = target(conn, project_id, column_id)
        if dataset_id is None:
            dataset_id = current_dataset(conn, project_id).id
        else:
            dataset_id = own_dataset(conn, project_id, dataset_id).id
        total = repo_datasets.count_rows(conn, dataset_id)
        stored = removed = kept = 0
        rejected: list[Rejected] = []
        for row, value in labels:
            if not 0 <= row < total:
                rejected.append(Rejected(row, value or "", "the data has no such row"))
                continue
            if value is None:
                label = repo_gold.get(conn, column_id, dataset_id, row)
                if label is not None and label.source == "human" and source == "agent":
                    kept += 1
                elif repo_gold.remove(conn, column_id, dataset_id, row):
                    removed += 1
                continue
            try:
                canonical = canonical_value(found.spec, value)
            except InvalidRequestError as error:
                rejected.append(Rejected(row, value, str(error)))
                continue
            if repo_gold.put(conn, column_id, dataset_id, row, canonical, source):
                stored += 1
            else:
                kept += 1
    return Changes(dataset_id, stored, removed, kept, rejected=tuple(rejected))


def labels_from_run(
    conn: sqlite3.Connection,
    project_id: str,
    column_id: str,
    run_id: str,
    *,
    source: str = "human",
) -> Changes:
    """The reviews of a run: an accepted answer, or the edited value; a
    rejected one says only what is wrong, so it is left out."""
    with write(conn):
        found = target(conn, project_id, column_id)
        run = repo_runs.get_run(conn, run_id)
        if run is None or run.project_id != project_id:
            raise NotFoundError(f"the project has no run with id {run_id}")
        if all(cid != column_id for cid, _, _ in run.snapshot.columns):
            raise InvalidRequestError(f"run {run.number} has no column {found.spec.name!r}")
        labels: list[tuple[int, str | None]] = []
        skipped = 0
        total = repo_datasets.count_rows(conn, run.dataset_id)
        for view in repo_cells.cells_by_row_range(conn, run_id, 0, total):
            if view.column_id != column_id or view.review is None:
                continue
            if view.review.action == "reject" or not view.effective_value:
                skipped += 1
                continue
            labels.append((view.row_idx, view.effective_value))
        changes = set_labels(
            conn, project_id, column_id, labels, source=source, dataset_id=run.dataset_id
        )
    return Changes(
        changes.dataset_id,
        changes.stored,
        changes.removed,
        changes.kept_human,
        skipped,
        changes.rejected,
    )


def labels_from_column(
    conn: sqlite3.Connection,
    project_id: str,
    column_id: str,
    data_column: str,
    *,
    source: str = "human",
    dataset_id: str | None = None,
) -> Changes:
    """A column of the data holds the right answers. Refused when the model
    would be shown it: it would be scored on copying. ``dataset_id`` reads that
    dataset's rows instead of the project's current data."""
    with write(conn):
        found = target(conn, project_id, column_id)
        if dataset_id is None:
            dataset = current_dataset(conn, project_id)
        else:
            dataset = own_dataset(conn, project_id, dataset_id)
        if data_column not in dataset.columns:
            raise InvalidRequestError(
                f"the data has no column {data_column!r}; it has {', '.join(dataset.columns)}"
            )
        seen_by = _shown_to(conn, found, dataset.columns, data_column)
        if seen_by is not None:
            raise InvalidRequestError(
                f"the model that fills {seen_by!r} is shown {data_column!r}, so it cannot be"
                " the answer key; take it out of that column's context (or the project's"
                " context columns) first"
            )
        labels: list[tuple[int, str | None]] = []
        skipped = 0
        for row, data in repo_datasets.get_rows(conn, dataset.id):
            value = data.get(data_column, "")
            if value.strip():
                labels.append((row, value))
            else:
                skipped += 1
        changes = set_labels(
            conn, project_id, column_id, labels, source=source, dataset_id=dataset.id
        )
    return Changes(
        changes.dataset_id,
        changes.stored,
        changes.removed,
        changes.kept_human,
        skipped,
        changes.rejected,
    )


def labels_from_file(
    conn: sqlite3.Connection,
    project_id: str,
    column_id: str,
    path: str | os.PathLike[str],
    *,
    source: str = "human",
) -> Changes:
    """A table with the columns ``row`` and ``value``. A person writes it, so a
    row counts from 1, as in ``odt gold show``, a plan's gold and results. A row
    0 means the file counts from 0: nothing is stored. An empty value is left
    out. The rows of the returned ``rejected`` are indexes from 0, like every
    other function here, except those that are not a row at all (text)."""
    table = read_table(path)
    if not set(FILE_COLUMNS) <= set(table.columns):
        raise InvalidRequestError("the labels file needs the columns row and value")
    labels: list[tuple[int, str | None]] = []
    rejected: list[Rejected] = []
    skipped = 0
    for line in table.rows:
        row, value = line.get("row", "").strip(), line.get("value", "")
        number = int(row) if row.isascii() and row.isdigit() and len(row) < 19 else None
        if number == 0:  # the rest would land one row off, and nobody would see it
            raise InvalidRequestError(
                "rows count from 1, and this file has a row 0: nothing was stored"
            )
        if not value.strip():
            skipped += 1
        elif number is not None:
            labels.append((number - 1, value))
        else:
            rejected.append(Rejected(row, value, "row is not a whole number"))
    changes = set_labels(conn, project_id, column_id, labels, source=source)
    return Changes(
        changes.dataset_id,
        changes.stored,
        changes.removed,
        changes.kept_human,
        skipped,
        (*rejected, *changes.rejected),
    )


def queue(conn: sqlite3.Connection, project_id: str, column_id: str, limit: int) -> Queue:
    """The next rows to label. Reads only (I5)."""
    target(conn, project_id, column_id)
    dataset = current_dataset(conn, project_id)
    total = repo_datasets.count_rows(conn, dataset.id)
    labelled = {label.row_idx for label in repo_gold.list_labels(conn, column_id, dataset.id)}
    wanted = [
        row for row in sampled_order(column_id, dataset.id, total) if row not in labelled
    ][:limit]
    rows = tuple(
        repo_datasets.get_rows(conn, dataset.id, offset=row, limit=1)[0] for row in wanted
    )
    return Queue(dataset.id, dataset.columns, total, len(labelled), rows)
