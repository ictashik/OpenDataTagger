"""Arenas (DESIGN §21): several contenders answer the same rows of one column,
and are scored against gold.

Each contender is an ordinary run with the arena's id: the engine works on it
like on any other, and run lists leave it out. The gold is copied into the arena
when it is made. Without gold an arena is a comparison: answers side by side,
no scores. Reports read only (I5); the numbers are ``odt.domain.stats``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from odt.contracts import AnswerType, ColumnSpec
from odt.db import (
    repo_arenas,
    repo_cells,
    repo_columns,
    repo_datasets,
    repo_gold,
    repo_projects,
    repo_runs,
    write,
)
from odt.domain import stats
from odt.domain.extra import image_of, is_image
from odt.engine.runs import (
    CHAT,
    HOST_KINDS,
    IMAGE,
    CreatedRun,
    InvalidRequestError,
    NotFoundError,
    _fleet,
    assess_machine,
    canonical_value,
    create_run,
)
from odt.ingest import gold

_OVER = ("finished", "finished_with_errors", "stopped")


@dataclass(frozen=True)
class Contender:
    models: tuple[str, ...]
    """Tags treated as the same model."""
    label: str | None = None
    column_version_id: str | None = None
    """Another version of the column's prompt; None: the latest."""
    image_model: str | None = None
    """For an image column: the model its pictures are made with, one per row,
    instead of the column's own."""


@dataclass(frozen=True)
class CreatedArena:
    arena: repo_arenas.Arena
    runs: tuple[CreatedRun, ...]


@dataclass(frozen=True)
class ContenderReport:
    label: str
    run_id: str
    models: tuple[str, ...]
    image_model: str | None
    """The model the pictures are made with; None for a column that makes text."""
    column_version_id: str
    version: int
    status: str
    wait_reason: str | None
    total: int
    """Cells of the scored column, one per row."""
    done: int
    failed: int
    answered: int
    flagged: int
    seconds_per_cell: float | None
    tokens_per_cell: float | None
    projected_seconds: float | None
    """For the whole data on the machines that could take the work now."""
    human: stats.Score | None
    agent: stats.Score | None


@dataclass(frozen=True)
class Report:
    id: str
    project_id: str
    column_id: str
    column: str
    type: str
    options: tuple[str, ...]
    dataset_id: str
    dataset_rows: int
    rows: int
    human_gold: int
    agent_gold: int
    comparison: bool
    finished: bool
    created_at: str
    contenders: tuple[ContenderReport, ...]
    """Best first when there is gold: by accuracy against people's labels, else
    against an agent's. A comparison keeps the order they were given in."""


@dataclass(frozen=True)
class Answer:
    run_id: str
    label: str
    cell_id: int
    status: str
    value: str | None
    explanation: str | None
    flag: str | None
    correct: bool | None
    """None without gold, and while the cell is not finished."""


@dataclass(frozen=True)
class Row:
    row: int
    data: dict[str, str]
    gold: str | None
    source: str | None
    differs: bool
    """The contenders disagree with each other, or one of them with the gold."""
    answers: tuple[Answer, ...]


# --- making one ---------------------------------------------------------------


def _choose_rows(
    column_id: str,
    dataset_id: str,
    total: int,
    labelled: set[int],
    rows: int | Sequence[int] | None,
) -> list[int]:
    """The arena's rows: those given; else the gold rows, or a sample of the
    data for a comparison. A number takes that many, in the sampled order."""
    if rows is not None and not isinstance(rows, int):
        chosen = sorted(set(rows))
    else:
        if rows is not None and rows < 1:
            raise InvalidRequestError("rows must be 1 or more")
        if rows is None and not labelled:
            raise InvalidRequestError(
                "there is no gold for this column yet; label some rows, or give the number"
                " of rows to compare"
            )
        order = gold.sampled_order(column_id, dataset_id, total)
        if labelled:
            order = [row for row in order if row in labelled]
        chosen = sorted(order[:rows])
    if not chosen:
        raise InvalidRequestError("the arena has no rows")
    return chosen


def _image_model(spec: ColumnSpec) -> str | None:
    image = image_of(spec)
    return None if image is None else image.model


def _labels(contenders: Sequence[Contender], versions: Sequence[int | None]) -> list[str]:
    found: list[str] = []
    for contender, version in zip(contenders, versions, strict=True):
        label = (contender.label or "").strip()
        if not label:
            label = contender.image_model or "+".join(contender.models) or "pictures"
            if version is not None:
                label += f" (v{version})"
        base, number = label, 1
        while label in found:
            number += 1
            label = f"{base} #{number}"
        found.append(label)
    return found


def create_arena(
    conn: sqlite3.Connection,
    project_id: str,
    column_id: str,
    contenders: Sequence[Contender],
    *,
    rows: int | Sequence[int] | None = None,
) -> CreatedArena:
    """Make the arena and start a run per contender, all or nothing.

    Rows default to the gold rows of the newest data that has gold for the
    column. A run also fills the columns the scored one depends on. Pictures
    have no right answer: an image column is compared without gold, on rows of
    the current data.
    """
    if not contenders:
        raise InvalidRequestError("name at least one contender")
    with write(conn):
        found = gold.target(conn, project_id, column_id)
        pictures = is_image(found.spec)
        if not pictures and any(c.image_model is not None for c in contenders):
            raise InvalidRequestError("only a column that makes images takes an image model")
        if pictures and rows is None:
            raise InvalidRequestError("give the number of rows to compare; pictures are not scored")
        dataset_id = None if pictures else repo_gold.newest_dataset(conn, column_id)
        if dataset_id is None:
            dataset_id = gold.current_dataset(conn, project_id).id
        dataset = repo_datasets.get_dataset(conn, dataset_id)
        assert dataset is not None  # it was just found
        known = [] if pictures else repo_gold.list_labels(conn, column_id, dataset_id)
        labels = {label.row_idx: label for label in known}
        chosen = _choose_rows(
            column_id,
            dataset_id,
            repo_datasets.count_rows(conn, dataset_id),
            set(labels),
            rows,
        )
        entries: dict[int, repo_arenas.GoldEntry] = {}
        for row in chosen:
            label = labels.get(row)
            if label is None:
                continue
            try:
                value = canonical_value(found.spec, label.value)
            except InvalidRequestError as error:
                raise InvalidRequestError(
                    f"the gold label of row {row} no longer fits the column ({error});"
                    " label it again"
                ) from error
            entries[row] = repo_arenas.GoldEntry(value, label.source)

        # A number per contender that names its version; gold of one type cannot
        # score answers of another.
        versions: list[int | None] = []
        for contender in contenders:
            if contender.column_version_id is None:
                versions.append(None)
                continue
            version = repo_columns.get_version(conn, contender.column_version_id)
            if version is None or version.column_id != column_id:
                raise NotFoundError(
                    f"the column has no version with id {contender.column_version_id}"
                )
            if version.spec.type is not found.spec.type:
                raise InvalidRequestError(
                    f"version {version.version} of the column answers with {version.spec.type},"
                    f" the column now with {found.spec.type}; they cannot be compared"
                )
            if is_image(version.spec) is not pictures:
                raise InvalidRequestError(
                    f"version {version.version} of the column and the column now do not both"
                    " make images; they cannot be compared"
                )
            versions.append(version.version)

        arena = repo_arenas.create(conn, project_id, column_id, dataset_id, chosen, entries)
        runs: list[CreatedRun] = []
        for contender, name in zip(contenders, _labels(contenders, versions), strict=True):
            pinned = contender.column_version_id
            needed = gold.needed_columns(
                conn, found.project, dataset.columns, column_id, pinned
            )
            runs.append(
                create_run(
                    conn,
                    project_id,
                    models=contender.models,
                    rows=chosen,
                    column_ids=list(needed),
                    version_ids={column_id: pinned} if pinned is not None else None,
                    image_models=(
                        {column_id: contender.image_model}
                        if contender.image_model is not None
                        else None
                    ),
                    dataset_id=dataset_id,
                    arena_id=arena.id,
                    arena_label=name,
                )
            )
    return CreatedArena(arena, tuple(runs))


# --- reading one ----------------------------------------------------------------


@dataclass(frozen=True)
class _Entry:
    """One contender as the database holds it."""

    run: repo_runs.Run
    spec: ColumnSpec
    version_id: str
    cells: dict[int, repo_cells.CellView]  # row -> the scored column's cell


def _require(conn: sqlite3.Connection, arena_id: str) -> repo_arenas.Arena:
    arena = repo_arenas.get(conn, arena_id)
    if arena is None:
        raise NotFoundError(f"no arena with id {arena_id}")
    return arena


def _entries(conn: sqlite3.Connection, arena: repo_arenas.Arena) -> list[_Entry]:
    found: list[_Entry] = []
    for run in repo_runs.list_arena_runs(conn, arena.id):
        version_id, spec = next(
            (vid, spec) for cid, vid, spec in run.snapshot.columns if cid == arena.column_id
        )
        views = repo_cells.cells_by_row_range(conn, run.id, arena.rows[0], arena.rows[-1])
        cells = {view.row_idx: view for view in views if view.column_id == arena.column_id}
        found.append(_Entry(run, spec, version_id, cells))
    return found


def _slots(
    conn: sqlite3.Connection,
    run: repo_runs.Run,
    allowed: tuple[str, ...] | None,
    image_model: str | None,
) -> int:
    """Requests at once on the machines that would take this contender's work."""
    kind = CHAT if image_model is None else IMAGE
    return sum(
        machine.slots
        for machine, host in _fleet(conn)
        if host.kind in HOST_KINDS[kind]
        and assess_machine(
            machine,
            host,
            models=run.snapshot.models if image_model is None else (image_model,),
            run_machines=run.snapshot.machine_ids or None,
            project_machines=allowed,
        ).usable
    )


def _score(arena: repo_arenas.Arena, entry: _Entry, source: str) -> stats.Score | None:
    graded = []
    for row, label in sorted(arena.gold.items()):
        if label.source != source:
            continue
        cell = entry.cells.get(row)
        # cells.value, never the effective value: a review must not raise a score.
        graded.append(
            stats.Graded(
                gold=label.value,
                answer=cell.value if cell is not None else None,
                failed=cell is not None and cell.status == "failed",
                flagged=cell is not None and cell.flag is not None,
            )
        )
    return stats.score(entry.spec.type, graded) if graded else None


def report(conn: sqlite3.Connection, arena_id: str) -> Report:
    """The §21 report. Reads only. It can still be read after the column was
    taken out of the project."""
    arena = _require(conn, arena_id)
    project = repo_projects.get(conn, arena.project_id)
    column = repo_columns.get_column(conn, arena.column_id)
    assert project is not None and column is not None  # an arena goes when they do
    entries = _entries(conn, arena)
    scored = entries[0].spec
    dataset_rows = repo_datasets.count_rows(conn, arena.dataset_id)
    contenders: list[ContenderReport] = []
    for entry in entries:
        run, cells = entry.run, list(entry.cells.values())
        totals = repo_arenas.attempt_totals(conn, run.id, arena.column_id)
        seconds = sum(ms for ms, _ in totals.values()) / 1000 / len(totals) if totals else None
        image_model = _image_model(entry.spec)
        tokens = (
            sum(t for _, t in totals.values()) / len(totals)
            if totals and image_model is None
            else None
        )
        slots = _slots(conn, run, project.allowed_machines, image_model)
        version = repo_columns.get_version(conn, entry.version_id)
        contenders.append(
            ContenderReport(
                label=run.arena_label or "",
                run_id=run.id,
                models=run.snapshot.models,
                image_model=image_model,
                column_version_id=entry.version_id,
                version=version.version if version is not None else 0,
                status=run.status,
                wait_reason=run.wait_reason,
                total=len(cells),
                done=sum(c.status in ("done", "skipped") for c in cells),
                failed=sum(c.status == "failed" for c in cells),
                answered=sum(c.value is not None for c in cells),
                flagged=sum(c.flag is not None for c in cells),
                seconds_per_cell=seconds,
                tokens_per_cell=tokens,
                projected_seconds=(
                    seconds * dataset_rows / slots if seconds is not None and slots else None
                ),
                human=_score(arena, entry, "human"),
                agent=_score(arena, entry, "agent"),
            )
        )
    if arena.gold:

        def rank(contender: ContenderReport) -> tuple[float, float]:
            human, agent = contender.human, contender.agent
            return (
                -(human.accuracy or 0.0) if human else 0.0,
                -(agent.accuracy or 0.0) if agent else 0.0,
            )

        contenders.sort(key=rank)
    return Report(
        id=arena.id,
        project_id=arena.project_id,
        column_id=column.id,
        column=column.name,
        type=str(scored.type),
        options=scored.options,
        dataset_id=arena.dataset_id,
        dataset_rows=dataset_rows,
        rows=len(arena.rows),
        human_gold=sum(label.source == "human" for label in arena.gold.values()),
        agent_gold=sum(label.source == "agent" for label in arena.gold.values()),
        comparison=not arena.gold,
        finished=all(c.status in _OVER for c in contenders),
        created_at=arena.created_at,
        contenders=tuple(contenders),
    )


def _same(kind: AnswerType, first: str | None, other: str | None) -> bool:
    if first is None or other is None:
        return first is other
    return stats.matches(kind, first, other)


def rows(
    conn: sqlite3.Connection, arena_id: str, offset: int = 0, limit: int = 100
) -> tuple[int, list[Row]]:
    """The arena's rows with every contender's answer, disagreements first.
    Reads only."""
    arena = _require(conn, arena_id)
    entries = _entries(conn, arena)
    pictures = is_image(entries[0].spec)  # two pictures always differ: say nothing
    found: list[Row] = []
    for row in arena.rows:
        label = arena.gold.get(row)
        answers: list[Answer] = []
        given: list[tuple[AnswerType, str | None]] = []  # of the finished cells
        for entry in entries:
            cell = entry.cells.get(row)
            if cell is None:
                continue
            over = cell.status in ("done", "skipped", "failed")
            correct = None
            if label is not None and over:
                correct = cell.value is not None and stats.matches(
                    entry.spec.type, label.value, cell.value
                )
            if over:
                given.append((entry.spec.type, cell.value))
            answers.append(
                Answer(
                    run_id=entry.run.id,
                    label=entry.run.arena_label or "",
                    cell_id=cell.id,
                    status=cell.status,
                    value=cell.value,
                    explanation=cell.explanation,
                    flag=cell.flag,
                    correct=correct,
                )
            )
        disagree = any(not _same(kind, given[0][1], value) for kind, value in given[1:])
        differs = not pictures and (
            disagree or any(answer.correct is False for answer in answers)
        )
        found.append(
            Row(
                row=row,
                data={},
                gold=label.value if label else None,
                source=label.source if label else None,
                differs=differs,
                answers=tuple(answers),
            )
        )
    found.sort(key=lambda item: (not item.differs, item.row))
    page = found[offset : offset + limit]
    with_data = [
        Row(
            item.row,
            repo_datasets.get_rows(conn, arena.dataset_id, offset=item.row, limit=1)[0][1],
            item.gold,
            item.source,
            item.differs,
            item.answers,
        )
        for item in page
    ]
    return len(found), with_data


def list_arenas(conn: sqlite3.Connection, project_id: str) -> list[Report]:
    """The project's arenas, newest first."""
    return [report(conn, arena.id) for arena in repo_arenas.list_for_project(conn, project_id)]
