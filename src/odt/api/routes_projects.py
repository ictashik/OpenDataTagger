"""Projects, their data and their output columns (§11)."""

from __future__ import annotations

from dataclasses import replace
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, UploadFile

from odt import ingest
from odt.api import models
from odt.api.column_rules import check_condition, check_image_inputs, check_name, check_spec
from odt.api.deps import State
from odt.api.preview import preview_cell
from odt.api.views import column_or_404, column_out, dataset_out, project_or_404, project_out
from odt.contracts import ColumnSpec, Condition
from odt.db import (
    repo_cells,
    repo_columns,
    repo_datasets,
    repo_fleet,
    repo_projects,
    repo_runs,
    write,
)
from odt.ingest.images import remove_project
from odt.ingest.reference import remove_project_files

router = APIRouter(tags=["projects"])


def _check_machines(conn: Any, machine_ids: list[str] | None) -> None:
    for machine_id in machine_ids or []:
        if repo_fleet.get_machine(conn, machine_id) is None:
            raise HTTPException(422, f"there is no machine with id {machine_id}")


def _name(value: str) -> str:
    if not value.strip():
        raise HTTPException(422, "a project needs a name")
    return value.strip()


@router.get("/projects")
def list_projects(state: State) -> list[models.ProjectOut]:
    with state.db(readonly=True) as conn:
        return [project_out(conn, project) for project in repo_projects.list_projects(conn)]


@router.post("/projects", status_code=201)
def create_project(body: models.ProjectIn, state: State) -> models.ProjectOut:
    with state.db() as conn, write(conn):
        _check_machines(conn, body.allowed_machines)
        project = repo_projects.create(
            conn, _name(body.name), body.mode, body.context_columns, body.allowed_machines
        )
        return project_out(conn, project)


# Before the route below, which would take "usage" for a project's id.
@router.get("/projects/usage")
def project_usage(state: State) -> list[models.ProjectUsage]:
    """Tokens per project, for every project whose calls reported any."""
    with state.db(readonly=True) as conn:
        totals = state.token_totals.by_project(conn)
    return [
        models.ProjectUsage(project_id=key, prompt_tokens=sent, completion_tokens=received)
        for key, (sent, received) in totals.items()
    ]


@router.get("/projects/{project_id}")
def get_project(project_id: str, state: State) -> models.ProjectOut:
    with state.db(readonly=True) as conn:
        return project_out(conn, project_or_404(conn, project_id))


@router.patch("/projects/{project_id}")
def patch_project(project_id: str, body: models.ProjectPatch, state: State) -> models.ProjectOut:
    sent = body.model_fields_set
    with state.db() as conn, write(conn):
        project_or_404(conn, project_id)
        _check_machines(conn, body.allowed_machines)
        if sent:
            project = repo_projects.update(
                conn,
                project_id,
                name=None if body.name is None else _name(body.name),
                context_columns=body.context_columns,
                allowed_machines=body.allowed_machines,
                clear_context_columns="context_columns" in sent and body.context_columns is None,
                clear_allowed_machines="allowed_machines" in sent and body.allowed_machines is None,
            )
        else:
            project = repo_projects.get(conn, project_id)
        assert project is not None
        return project_out(conn, project)


@router.delete("/projects/{project_id}", status_code=204, response_class=Response)
def delete_project(project_id: str, state: State) -> None:
    """Refused while a run is working: stop it first. Its images go with it."""
    with state.db() as conn, write(conn):
        project_or_404(conn, project_id)
        for run in repo_runs.list_runs(conn, project_id, arenas=True):
            if run.status in ("running", "waiting") or repo_cells.status_counts(conn, run.id).get(
                "leased"
            ):
                raise HTTPException(409, f"run {run.number} is still working; stop it first")
        repo_projects.delete(conn, project_id)
    # After the commit: a delete that fails must not have cost the files.
    remove_project(state.settings.data_dir, project_id)
    remove_project_files(state.settings.data_dir, project_id)


# --- data ------------------------------------------------------------------------


@router.post("/projects/{project_id}/dataset", status_code=201)
def upload_dataset(project_id: str, file: UploadFile, state: State) -> models.DatasetOut:
    """CSV, TSV, JSONL or XLSX. It becomes the project's current data."""
    limit = state.settings.max_upload_bytes
    with state.db(readonly=True) as conn:
        project_or_404(conn, project_id)
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"the file is larger than {limit // (1024 * 1024)} MB")
    with state.db() as conn:
        try:
            dataset = ingest.load_dataset(
                conn, project_id, data, filename=file.filename or "data.csv", max_bytes=limit
            )
        except ingest.IngestError as error:
            raise HTTPException(422, str(error)) from error
    return dataset_out(dataset)


@router.get("/projects/{project_id}/rows")
def list_rows(
    project_id: str,
    state: State,
    offset: Annotated[int, Query(ge=0, le=2**62)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
) -> models.RowsOut:
    with state.db(readonly=True) as conn:
        project_or_404(conn, project_id)
        dataset = repo_datasets.current_dataset(conn, project_id)
        if dataset is None:
            return models.RowsOut(total=0, offset=offset, columns=[], rows=[])
        rows = repo_datasets.get_rows(conn, dataset.id, offset, limit)
        return models.RowsOut(
            total=dataset.row_count,
            offset=offset,
            columns=list(dataset.columns),
            rows=[models.RowOut(idx=idx, data=data) for idx, data in rows],
        )


# --- output columns ----------------------------------------------------------------


def _spec(fields: dict[str, Any]) -> ColumnSpec:
    condition = fields.get("condition")
    context = fields.get("context")
    return ColumnSpec(
        **{
            **fields,
            "name": fields["name"].strip(),
            "options": tuple(fields["options"]),
            "context": None if context is None else tuple(context),
            "condition": None if condition is None else Condition(**condition),
        }
    )


def _input_columns(conn: Any, project_id: str) -> list[str]:
    dataset = repo_datasets.current_dataset(conn, project_id)
    return list(dataset.columns) if dataset else []


def _move(conn: Any, project_id: str, column_id: str, position: int) -> None:
    """Put a column at ``position`` among the active ones and number them 0…n-1."""
    order = [c.id for c in repo_columns.list_columns(conn, project_id) if c.id != column_id]
    order.insert(min(position, len(order)), column_id)
    for index, found in enumerate(order):
        repo_columns.set_position(conn, found, index)


@router.get("/projects/{project_id}/columns")
def list_columns(project_id: str, state: State) -> list[models.ColumnOut]:
    with state.db(readonly=True) as conn:
        project_or_404(conn, project_id)
        return [column_out(conn, c) for c in repo_columns.list_columns(conn, project_id)]


@router.post("/projects/{project_id}/columns", status_code=201)
def create_column(project_id: str, body: models.ColumnIn, state: State) -> models.ColumnOut:
    spec = _spec(body.model_dump(exclude={"position"}))
    check_spec(spec)
    with state.db() as conn, write(conn):
        project_or_404(conn, project_id)
        existing = repo_columns.list_columns(conn, project_id)
        others = [c.name for c in existing]
        inputs = _input_columns(conn, project_id)
        check_name(spec.name, others, inputs)
        if inputs:
            check_condition(spec, others, inputs)
            check_image_inputs(spec, others, inputs)
        last = max((c.position for c in existing), default=-1)
        version = repo_columns.create_column(conn, project_id, spec.name, last + 1, spec)
        if body.position is not None:
            _move(conn, project_id, version.column_id, body.position)
        return column_out(conn, column_or_404(conn, version.column_id))


@router.patch("/columns/{column_id}")
def patch_column(column_id: str, body: models.ColumnPatch, state: State) -> models.ColumnOut:
    """A change to the column's settings makes a new version; runs keep the one
    they started with."""
    changes = body.model_dump(exclude_unset=True, exclude={"position", "archived"})
    for field in ("name", "prompt", "type", "options", "explain", "think", "temperature", "extra"):
        if field in changes and changes[field] is None:
            raise HTTPException(422, f"{field} cannot be null")
    with state.db() as conn, write(conn):
        column = column_or_404(conn, column_id)
        version = repo_columns.latest_version(conn, column_id)
        assert version is not None
        existing = repo_columns.list_columns(conn, column.project_id)
        others = [c.name for c in existing if c.id != column_id]
        inputs = _input_columns(conn, column.project_id)
        if "name" in changes:
            changes["name"] = changes["name"].strip()
        if "options" in changes:
            changes["options"] = tuple(changes["options"])
        if changes.get("context") is not None:
            changes["context"] = tuple(changes["context"])
        if changes.get("condition") is not None:
            changes["condition"] = Condition(**changes["condition"])
        spec = replace(version.spec, **changes)
        if spec != version.spec:
            check_spec(spec)
            if spec.name != version.spec.name:
                check_name(spec.name, others, inputs)
            if "condition" in changes and inputs:
                check_condition(spec, others, inputs)
            if "extra" in changes and inputs:
                check_image_inputs(spec, others, inputs)
            repo_columns.edit_spec(conn, column_id, spec)
        restored = body.archived is False and column.archived
        if restored:
            check_name(spec.name, others, inputs)
        if body.archived is not None:
            repo_columns.set_archived(conn, column_id, body.archived)
        if body.position is not None and not (body.archived or (column.archived and not restored)):
            _move(conn, column.project_id, column_id, body.position)
        return column_out(conn, column_or_404(conn, column_id))


@router.post("/projects/{project_id}/preview")
def preview(project_id: str, body: models.PreviewIn, state: State) -> models.PreviewOut:
    """The exact messages one cell would send. Writes nothing."""
    with state.db(readonly=True) as conn:
        project = project_or_404(conn, project_id)
        return preview_cell(conn, project, body.column_id, body.row_idx)
