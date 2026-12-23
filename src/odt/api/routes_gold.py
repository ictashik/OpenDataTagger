"""Gold labels (§21, §26): set them, take them from a run or a data column, and
the queue of rows to label. What arrives here is a person's."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from odt.api.deps import State
from odt.db import repo_datasets, repo_gold
from odt.ingest import gold

router = APIRouter(tags=["gold"])

#: The most rejected labels one reply lists; ``rejected_count`` has them all.
REJECTED_LISTED = 100


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LabelIn(_Input):
    row: int = Field(ge=0, le=2**62)
    value: str | None
    """None removes the row's label."""


class GoldIn(_Input):
    column_id: str
    labels: list[LabelIn] | None = Field(default=None, max_length=10_000)
    from_run: str | None = None
    """A run whose accepted and edited answers become labels."""
    from_column: str | None = None
    """A data column that holds the right answers."""
    dataset_id: str | None = None
    """The dataset the labels are of. For ``labels``: pin them to it. For
    ``from_column``: read the data column from it. ``from_run`` gives none:
    a run's labels are of the run's own data."""

    @model_validator(mode="after")
    def one_source(self) -> GoldIn:
        given = [self.labels is not None, self.from_run is not None, self.from_column is not None]
        if sum(given) != 1:
            raise ValueError("give exactly one of labels, from_run and from_column")
        if self.from_run is not None and self.dataset_id is not None:
            raise ValueError("from_run's labels are of the run's data; give no dataset_id")
        return self


class LabelOut(BaseModel):
    row: int
    value: str
    source: str
    updated_at: str


class ArenaGold(BaseModel):
    """The gold an arena would use now: that of the newest data with any."""

    dataset_id: str
    human: int
    agent: int


class GoldOut(BaseModel):
    dataset_id: str
    """The project's current data, which the labels are of."""
    rows: int
    labelled: int
    labels: list[LabelOut]
    arena: ArenaGold | None


class RejectedOut(BaseModel):
    row: int | str
    value: str
    reason: str


class ChangesOut(BaseModel):
    dataset_id: str
    stored: int
    removed: int
    kept_human: int
    skipped: int
    rejected_count: int
    rejected: list[RejectedOut]


class QueueRow(BaseModel):
    row: int
    data: dict[str, str]


class QueueOut(BaseModel):
    dataset_id: str
    columns: list[str]
    total: int
    labelled: int
    rows: list[QueueRow]


@router.get("/projects/{project_id}/gold")
def get_gold(project_id: str, column_id: str, state: State) -> GoldOut:
    with state.db(readonly=True) as conn:
        gold.target(conn, project_id, column_id)
        dataset = gold.current_dataset(conn, project_id)
        labels = repo_gold.list_labels(conn, column_id, dataset.id)
        newest = repo_gold.newest_dataset(conn, column_id)
        for_arena = repo_gold.list_labels(conn, column_id, newest) if newest else []
        rows = repo_datasets.count_rows(conn, dataset.id)
    return GoldOut(
        dataset_id=dataset.id,
        rows=rows,
        labelled=len(labels),
        labels=[
            LabelOut(row=x.row_idx, value=x.value, source=x.source, updated_at=x.updated_at)
            for x in labels
        ],
        arena=ArenaGold(
            dataset_id=newest,
            human=sum(x.source == "human" for x in for_arena),
            agent=sum(x.source == "agent" for x in for_arena),
        )
        if newest
        else None,
    )


@router.post("/projects/{project_id}/gold")
def set_gold(project_id: str, body: GoldIn, state: State) -> ChangesOut:
    """Labels that do not fit the column are listed, not stored."""
    with state.db() as conn:
        if body.labels is not None:
            changes = gold.set_labels(
                conn,
                project_id,
                body.column_id,
                [(x.row, x.value) for x in body.labels],
                dataset_id=body.dataset_id,
            )
        elif body.from_run is not None:
            changes = gold.labels_from_run(conn, project_id, body.column_id, body.from_run)
        else:
            assert body.from_column is not None  # the validator saw to it
            changes = gold.labels_from_column(
                conn, project_id, body.column_id, body.from_column, dataset_id=body.dataset_id
            )
    return ChangesOut(
        dataset_id=changes.dataset_id,
        stored=changes.stored,
        removed=changes.removed,
        kept_human=changes.kept_human,
        skipped=changes.skipped,
        rejected_count=len(changes.rejected),
        rejected=[RejectedOut(**asdict(x)) for x in changes.rejected[:REJECTED_LISTED]],
    )


@router.get("/projects/{project_id}/gold/queue")
def gold_queue(
    project_id: str,
    column_id: str,
    state: State,
    limit: Annotated[int, Query(ge=1, le=500)] = 20,
) -> QueueOut:
    """Rows without a label, in a stable sampled order. No model's answer."""
    with state.db(readonly=True) as conn:
        queue = gold.queue(conn, project_id, column_id, limit)
    return QueueOut(
        dataset_id=queue.dataset_id,
        columns=list(queue.columns),
        total=queue.total,
        labelled=queue.labelled,
        rows=[QueueRow(row=row, data=data) for row, data in queue.rows],
    )
