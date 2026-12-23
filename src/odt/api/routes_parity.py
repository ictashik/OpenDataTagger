"""Small parity with v1 (T46): counts per answer, a config file for a project,
work per machine and the job schema (DESIGN §26)."""

from __future__ import annotations

from dataclasses import asdict
from importlib.resources import files

from fastapi import APIRouter, HTTPException, Response, UploadFile
from pydantic import BaseModel, ValidationError

from odt import ingest
from odt.api import models
from odt.api.column_rules import check_condition, check_spec
from odt.api.deps import State
from odt.api.views import column_out, project_or_404, run_or_404
from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_counts, repo_datasets, write
from odt.mcp_server import reads

router = APIRouter()


class ValueCount(BaseModel):
    value: str
    """Cut when very long."""
    count: int


class ColumnCounts(BaseModel):
    """What one column of a run holds now: the effective values (§5)."""

    column_id: str
    name: str
    answered: int
    """Cells with a value, from a model, a condition's default or a person."""
    distinct_values: int
    values: list[ValueCount]
    """The most frequent first, at most 30. A column of several labels counts
    each label."""
    failed: int
    blocked: int
    pending: int
    cancelled: int
    rejected: int
    """Answered cells whose answer a person rejected."""


class CountsOut(BaseModel):
    columns: list[ColumnCounts]


class UsageOut(BaseModel):
    machine_id: str
    cells: int
    prompt_tokens: int
    completion_tokens: int


class ConfigOut(BaseModel):
    columns: list[models.ColumnOut]
    """The columns the file added, in its order."""
    warnings: list[str]


@router.get("/runs/{run_id}/counts", tags=["runs"])
def run_counts(run_id: str, state: State, column_id: str | None = None) -> CountsOut:
    """How often each value occurs, per column of the run or for one of them.
    A failure is not a value and is not counted as one (I1)."""
    with state.db(readonly=True) as conn:
        run = run_or_404(conn, run_id)
        ids = [found for found, _version, _spec in run.snapshot.columns]
        if column_id is not None and column_id not in ids:
            raise HTTPException(404, "the run has no such column")
        # The same numbers an agent reads through MCP, in the snapshot's order.
        summary = reads.summary(conn, run_id)
        totals = repo_counts.column_totals(conn, run_id)
    columns = []
    for found, column in zip(ids, summary["columns"], strict=True):
        if column_id not in (None, found):
            continue
        accounted = sum(column[k] for k in ("answered", "failed", "blocked", "pending", "cancelled"))
        columns.append(
            ColumnCounts.model_validate(
                column | {"column_id": found, "rejected": max(0, totals.get(found, 0) - accounted)}
            )
        )
    return CountsOut(columns=columns)


@router.get("/machines/usage", tags=["hosts"])
def machine_usage(state: State) -> list[UsageOut]:
    """Cells answered and tokens used, per machine that has done anything."""
    with state.db(readonly=True) as conn:
        return [UsageOut(**asdict(found)) for found in repo_counts.machine_usage(conn)]


@router.get("/planspec/schema", tags=["planspec"], response_class=Response)
def planspec_schema() -> Response:
    """The schema of a job file (PLANSPEC.md), as a download."""
    return Response(
        files("odt.planspec").joinpath("planspec.schema.json").read_bytes(),
        media_type="application/schema+json",
        headers={"Content-Disposition": 'attachment; filename="planspec.schema.json"'},
    )


def _checked(spec: ColumnSpec) -> None:
    """A column from a file passes what one typed into the editor passes."""
    try:
        models.ColumnSpecIn.model_validate(asdict(spec))
        check_spec(spec)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise HTTPException(422, f"column {spec.name[:80]!r}: {where}: {first['msg']}") from error


@router.post("/projects/{project_id}/config", status_code=201, tags=["projects"])
def upload_config(project_id: str, file: UploadFile, state: State) -> ConfigOut:
    """Add the output columns of a v1 config CSV after the project's own. All of
    them or none: a column the project already has is never overwritten."""
    with state.db(readonly=True) as conn:
        project_or_404(conn, project_id)
    data = file.file.read(ingest.CONFIG_MAX_BYTES + 1)
    if len(data) > ingest.CONFIG_MAX_BYTES:
        raise HTTPException(413, "a config file is at most 1 MB")
    try:
        specs, warnings = ingest.parse_config(data, filename=file.filename or "config.csv")
    except ingest.IngestError as error:
        raise HTTPException(422, str(error)) from error
    for spec in specs:
        _checked(spec)
    with state.db() as conn, write(conn):
        project_or_404(conn, project_id)
        existing = repo_columns.list_columns(conn, project_id)
        have = {column.name for column in existing}
        twice = [spec.name for spec in specs if spec.name in have]
        if twice:
            listed = ", ".join(repr(name) for name in twice[:10])
            raise HTTPException(
                409, f"the project already has these columns: {listed}. Remove or rename them first"
            )
        dataset = repo_datasets.current_dataset(conn, project_id)
        inputs = dataset.columns if dataset else ()
        names = [*have, *(spec.name for spec in specs)]
        for spec in specs:
            if inputs:
                check_condition(spec, [name for name in names if name != spec.name], inputs)
            if spec.name in inputs:
                warnings.append(
                    f"output column {spec.name!r} has the name of a data column;"
                    f" exports write it as {spec.name + '_2'!r}"
                )
        start = max((column.position for column in existing), default=-1) + 1
        added = []
        for position, spec in enumerate(specs, start):
            version = repo_columns.create_column(conn, project_id, spec.name, position, spec)
            column = repo_columns.get_column(conn, version.column_id)
            assert column is not None
            added.append(column_out(conn, column))
    return ConfigOut(columns=added, warnings=warnings)
