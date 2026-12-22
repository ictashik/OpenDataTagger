"""Runs: create, control, read their cells, export them (§11)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Response

from odt import ingest
from odt.api import models
from odt.api.deps import State
from odt.api.views import run_or_404
from odt.db import repo_cells

router = APIRouter(tags=["runs"])

#: The most rows one request for cells may cover.
ROWS_PER_REQUEST = 1000

_NOT_WIRED = "the engine is not wired in yet"


@router.get("/projects/{project_id}/runs")
def list_runs(project_id: str, state: State) -> list[models.RunListItem]:
    raise HTTPException(501, _NOT_WIRED)


@router.post("/projects/{project_id}/runs", status_code=201)
def create_run(project_id: str, body: models.RunIn, state: State) -> models.RunSummary:
    """Freeze the project's columns and start the run."""
    raise HTTPException(501, _NOT_WIRED)


@router.get("/runs/{run_id}")
def get_run(run_id: str, state: State) -> models.RunSummary:
    raise HTTPException(501, _NOT_WIRED)


@router.post("/runs/{run_id}/pause")
def pause_run(run_id: str, state: State) -> models.RunSummary:
    raise HTTPException(501, _NOT_WIRED)


@router.post("/runs/{run_id}/resume")
def resume_run(run_id: str, state: State) -> models.RunSummary:
    raise HTTPException(501, _NOT_WIRED)


@router.post("/runs/{run_id}/stop")
def stop_run(run_id: str, state: State) -> models.RunSummary:
    raise HTTPException(501, _NOT_WIRED)


@router.post("/runs/{run_id}/retry-failed")
def retry_failed(run_id: str, state: State) -> models.RunSummary:
    raise HTTPException(501, _NOT_WIRED)


@router.get("/runs/{run_id}/rows")
def run_rows(
    run_id: str,
    state: State,
    row_filter: Annotated[models.RowFilter, Query(alias="filter")] = "all",
    offset: Annotated[int, Query(ge=0, le=2**62)] = 0,
    limit: Annotated[int, Query(ge=1, le=100_000)] = 1000,
) -> models.RowIndexOut:
    """Which rows match, in row order: ``total`` of them, one page of numbers."""
    with state.db(readonly=True) as conn:
        run_or_404(conn, run_id)
        total, indices = repo_cells.row_indices(conn, run_id, row_filter, offset, limit)
    return models.RowIndexOut(total=total, row_idx=indices)


@router.get("/runs/{run_id}/cells")
def run_cells(
    run_id: str,
    state: State,
    row_from: Annotated[int, Query(ge=0, le=2**62)],
    row_to: Annotated[int, Query(ge=0, le=2**62)],
) -> list[models.CellView]:
    """Every cell of rows ``row_from`` to ``row_to``, both included."""
    if row_to < row_from:
        raise HTTPException(422, "row_to is before row_from")
    if row_to - row_from >= ROWS_PER_REQUEST:
        raise HTTPException(422, f"ask for at most {ROWS_PER_REQUEST} rows at a time")
    with state.db(readonly=True) as conn:
        run_or_404(conn, run_id)
        views = repo_cells.cells_by_row_range(conn, run_id, row_from, row_to)
    return [models.CellView.model_validate(asdict(view)) for view in views]


@router.get(
    "/runs/{run_id}/export",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}, "description": "The file."}},
)
def export_run(
    run_id: str,
    state: State,
    fmt: Annotated[models.ExportFormat, Query(alias="format")] = "csv",
    provenance: bool = False,
) -> Response:
    with state.db(readonly=True) as conn:
        run_or_404(conn, run_id)
        try:
            export = ingest.export_run(conn, run_id, fmt=fmt, provenance=provenance)
        except ingest.IngestError as error:
            raise HTTPException(422, str(error)) from error
    return Response(
        export.data,
        media_type=export.media_type,
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(export.filename)}",
            "X-Odt-Rows": str(export.rows),
            "X-Odt-Unfinished": str(export.unfinished),
        },
    )


@router.get("/status")
def status(state: State) -> models.StatusOut:
    """For the phone: what is running and what needs a person."""
    raise HTTPException(501, _NOT_WIRED)


@router.get(
    "/runs/{run_id}/events",
    response_class=Response,
    responses={200: {"content": {"text/event-stream": {}}, "description": "Server-sent events."}},
)
def run_events(run_id: str, state: State, since: int | None = None) -> Response:
    raise HTTPException(501, _NOT_WIRED)
