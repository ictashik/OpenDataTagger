"""Runs: create, control, read their cells, export them (§11)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from odt import engine, ingest
from odt.api import models
from odt.api.deps import State
from odt.api.sse import stream
from odt.api.views import project_or_404, run_or_404
from odt.db import repo_cells, repo_datasets, repo_projects, repo_runs

router = APIRouter(tags=["runs"])

#: The most rows one request for cells may cover.
ROWS_PER_REQUEST = 1000


class EventStream(JSONResponse):
    """Only describes the events route in the OpenAPI document, which would
    call any other kind of response a string as well as the event it names."""

    media_type = "text/event-stream"


def summary_model(summary: engine.RunSummary) -> models.RunSummary:
    return models.RunSummary.model_validate(asdict(summary))


@router.get("/projects/{project_id}/runs")
def list_runs(project_id: str, state: State) -> list[models.RunListItem]:
    with state.db(readonly=True) as conn:
        project_or_404(conn, project_id)
        return [
            models.RunListItem.model_validate(
                {
                    **asdict(engine.run_summary(conn, run.id)),
                    "models": list(run.snapshot.models),
                    "sample_rows": run.sample_rows,
                    "sample_seed": run.sample_seed,
                    "priority": run.priority,
                    "created_at": run.created_at,
                }
            )
            for run in repo_runs.list_runs(conn, project_id)
        ]


@router.post("/projects/{project_id}/runs", status_code=201)
def create_run(project_id: str, body: models.RunIn, state: State) -> models.RunSummary:
    """Freeze the project's columns and start the run."""
    with state.db() as conn:
        created = engine.create_run(
            conn,
            project_id,
            models=body.models,
            sample_rows=body.sample_rows,
            sample_mode=body.sample_mode or "first",
            sample_seed=body.sample_seed,
            priority=body.priority,
            seeds_from=body.seeds_from,
            start_after=body.start_after,
            column_ids=body.column_ids,
            with_dependencies=True,
        )
        return summary_model(engine.run_summary(conn, created.run_id))


@router.post("/projects/{project_id}/runs/preview")
def preview_run(project_id: str, body: models.RunIn, state: State) -> models.RunPreviewOut:
    """What a run would do, checked and stated. Writes nothing (I5)."""
    with state.db(readonly=True) as conn:
        preview = engine.preview_run(
            conn,
            project_id,
            models=body.models,
            sample_rows=body.sample_rows,
            sample_mode=body.sample_mode or "first",
            sample_seed=body.sample_seed,
            priority=body.priority,
            start_after=body.start_after,
            column_ids=body.column_ids,
            with_dependencies=True,
        )
    # Built field by field: dataclasses.asdict would leave out MachineChoice.label.
    return models.RunPreviewOut(
        project_id=preview.project_id,
        dataset_id=preview.dataset_id,
        columns=list(preview.columns),
        rows=preview.rows,
        cells=preview.cells,
        models=list(preview.models),
        sample_rows=preview.sample_rows,
        priority=preview.priority,
        machines=[
            models.MachineChoiceOut(
                machine_id=choice.machine_id,
                host_name=choice.host_name,
                name=choice.name,
                allowed=choice.allowed,
                reason=choice.reason,
                label=choice.label,
            )
            for choice in preview.machines
        ],
        unprobed_hosts=list(preview.unprobed_hosts),
        wait_reason=preview.wait_reason,
        needs=[
            models.ModelNeedOut(
                column=need.column,
                role=need.role,
                models=list(need.models),
                machines=list(need.machines),
            )
            for need in preview.needs
        ],
        added=[
            models.AddedColumnOut(
                column_id=extra.column_id, column=extra.column, needed_by=list(extra.needed_by)
            )
            for extra in preview.added
        ],
    )


@router.get("/runs/{run_id}")
def get_run(run_id: str, state: State) -> models.RunSummary:
    with state.db(readonly=True) as conn:
        return summary_model(engine.run_summary(conn, run_id))


@router.post("/runs/{run_id}/pause")
def pause_run(run_id: str, state: State) -> models.RunSummary:
    with state.db() as conn:
        return summary_model(engine.pause_run(conn, run_id))


@router.post("/runs/{run_id}/resume")
def resume_run(run_id: str, state: State) -> models.RunSummary:
    with state.db() as conn:
        return summary_model(engine.resume_run(conn, run_id))


@router.post("/runs/{run_id}/stop")
def stop_run(run_id: str, state: State) -> models.RunSummary:
    with state.db() as conn:
        return summary_model(engine.stop_run(conn, run_id))


@router.post("/runs/{run_id}/retry-failed")
def retry_failed(run_id: str, state: State) -> models.RunSummary:
    with state.db() as conn:
        return summary_model(engine.retry_failed(conn, run_id))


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


@router.get("/runs/{run_id}/columns")
def run_columns(run_id: str, state: State) -> models.RunColumnsOut:
    """The columns as they were when the run started."""
    with state.db(readonly=True) as conn:
        run = run_or_404(conn, run_id)
        dataset = repo_datasets.get_dataset(conn, run.dataset_id)
    return models.RunColumnsOut.model_validate(
        {
            "inputs": list(dataset.columns) if dataset else [],
            "outputs": [
                {"id": column_id, "version_id": version_id, "spec": asdict(spec)}
                for column_id, version_id, spec in run.snapshot.columns
            ],
        }
    )


@router.get("/runs/{run_id}/data")
def run_data(
    run_id: str,
    state: State,
    offset: Annotated[int, Query(ge=0, le=2**62)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> models.RowsOut:
    """The input rows the run reads: its own upload, whatever came after it."""
    with state.db(readonly=True) as conn:
        run = run_or_404(conn, run_id)
        dataset = repo_datasets.get_dataset(conn, run.dataset_id)
        if dataset is None:  # pragma: no cover — a run's data goes only with its project
            raise HTTPException(404, "the run's data is gone")
        rows = repo_datasets.get_rows(conn, dataset.id, offset, limit)
    return models.RowsOut(
        total=dataset.row_count,
        offset=offset,
        columns=list(dataset.columns),
        rows=[models.RowOut(idx=idx, data=data) for idx, data in rows],
    )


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
    """For the phone: the runs that are going, and the newest run of each project."""
    with state.db(readonly=True) as conn:
        wanted = {
            run.id: run
            for run in repo_runs.list_runs_by_status(conn, ("running", "waiting", "paused"))
        }
        for project in repo_projects.list_projects(conn):
            runs = repo_runs.list_runs(conn, project.id)
            if runs:
                wanted.setdefault(runs[-1].id, runs[-1])
        found = []
        for run_id in wanted:
            summary = engine.run_summary(conn, run_id)
            found.append(
                models.StatusRun.model_validate(
                    {
                        **asdict(summary),
                        "machines_working": sum(m.state == "working" for m in summary.machines),
                        "attention": summary.status == "waiting"
                        or summary.counts.failed > 0
                        or summary.needs_review > 0,
                    }
                )
            )
    return models.StatusOut(
        engine_running=engine.engine_is_running(state.settings.data_dir), runs=found
    )


@router.get(
    "/runs/{run_id}/events",
    response_class=EventStream,
    responses={
        200: {
            "model": models.CellsEvent,
            "description": "Server-sent events: `summary` (a RunSummary) and `cells` (this).",
        }
    },
)
def run_events(
    run_id: str,
    request: Request,
    state: State,
    since: Annotated[int, Query(ge=0, le=2**62)] = 0,
) -> Response:
    """``summary`` once a second, ``cells`` as they change. ``Last-Event-ID``
    wins over ``since``: a browser that reconnects keeps the old URL."""
    with state.db(readonly=True) as conn:
        run_or_404(conn, run_id)
    last = request.headers.get("last-event-id", "")
    if last.isascii() and last.isdigit() and len(last) < 19:
        since = int(last)
    return StreamingResponse(
        stream(request, state, run_id, since),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
