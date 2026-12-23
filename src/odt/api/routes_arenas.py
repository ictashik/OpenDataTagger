"""Arenas (§21, §26): start one, its report, its rows side by side."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from odt.api.deps import State
from odt.api.models import RunStatus
from odt.api.views import project_or_404
from odt.engine import arena

router = APIRouter(tags=["arenas"])


class _Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ContenderIn(_Input):
    models: list[str] = Field(default_factory=list, max_length=50)
    """Tags treated as the same model."""
    label: str | None = Field(default=None, max_length=100)
    column_version_id: str | None = None
    image_model: str | None = Field(default=None, min_length=1, max_length=200)
    """For an image column: make its pictures with this model (§21)."""


class ArenaIn(_Input):
    column_id: str
    contenders: list[ContenderIn] = Field(min_length=1, max_length=20)
    rows: int | list[int] | None = None
    """Row indexes, or how many rows. Default: the gold rows."""


class ConfusionCell(BaseModel):
    gold: str
    answer: str
    count: int


class ScoreOut(BaseModel):
    n: int
    answered: int
    failed: int
    correct: int
    accuracy: float | None
    interval: tuple[float, float] | None
    kappa: float | None
    confusion: list[ConfusionCell] | None
    mae: float | None
    flagged: int
    accuracy_unflagged: float | None


class ContenderOut(BaseModel):
    label: str
    run_id: str
    models: list[str]
    image_model: str | None
    column_version_id: str
    version: int
    status: RunStatus
    wait_reason: str | None
    total: int
    done: int
    failed: int
    answered: int
    flagged: int
    seconds_per_cell: float | None
    tokens_per_cell: float | None
    projected_seconds: float | None
    human: ScoreOut | None
    """Against people's labels."""
    agent: ScoreOut | None
    """Agreement with an agent's labels, which is not accuracy."""


class ReportOut(BaseModel):
    id: str
    project_id: str
    column_id: str
    column: str
    type: str
    options: list[str]
    dataset_id: str
    dataset_rows: int
    rows: int
    human_gold: int
    agent_gold: int
    comparison: bool
    finished: bool
    created_at: str
    contenders: list[ContenderOut]


class AnswerOut(BaseModel):
    run_id: str
    label: str
    cell_id: int
    status: str
    value: str | None
    explanation: str | None
    flag: str | None
    correct: bool | None


class ArenaRow(BaseModel):
    row: int
    data: dict[str, str]
    gold: str | None
    source: str | None
    differs: bool
    answers: list[AnswerOut]


class ArenaRows(BaseModel):
    total: int
    rows: list[ArenaRow]


def _report_out(report: arena.Report) -> ReportOut:
    values: dict[str, Any] = asdict(report)
    for contender in values["contenders"]:
        for source in ("human", "agent"):
            score = contender[source]
            if score is not None and score["confusion"] is not None:
                score["confusion"] = [
                    {"gold": gold, "answer": answer, "count": count}
                    for gold, answer, count in score["confusion"]
                ]
    return ReportOut.model_validate(values)


@router.get("/projects/{project_id}/arenas")
def list_arenas(project_id: str, state: State) -> list[ReportOut]:
    """Newest first."""
    with state.db(readonly=True) as conn:
        project_or_404(conn, project_id)
        return [_report_out(report) for report in arena.list_arenas(conn, project_id)]


@router.post("/projects/{project_id}/arenas", status_code=201)
def create_arena(project_id: str, body: ArenaIn, state: State) -> ReportOut:
    """Start a run per contender."""
    contenders = [
        arena.Contender(tuple(c.models), c.label, c.column_version_id, c.image_model)
        for c in body.contenders
    ]
    with state.db() as conn:
        made = arena.create_arena(conn, project_id, body.column_id, contenders, rows=body.rows)
        return _report_out(arena.report(conn, made.arena.id))


@router.get("/arenas/{arena_id}")
def get_arena(arena_id: str, state: State) -> ReportOut:
    with state.db(readonly=True) as conn:
        return _report_out(arena.report(conn, arena_id))


@router.get("/arenas/{arena_id}/rows")
def arena_rows(
    arena_id: str,
    state: State,
    offset: Annotated[int, Query(ge=0, le=2**62)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> ArenaRows:
    """Every contender's answer per row, disagreements first."""
    with state.db(readonly=True) as conn:
        total, rows = arena.rows(conn, arena_id, offset, limit)
    return ArenaRows(total=total, rows=[ArenaRow.model_validate(asdict(row)) for row in rows])
