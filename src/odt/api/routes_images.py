"""Images (DESIGN §22, §26): the gallery, one image's file, the zip, and what an
image column may be set to.

Choosing another candidate, accepting and rejecting are reviews of the cell
(``POST /api/cells/{id}/review``). A file is asked for by its image's id, never
by a path.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import tempfile
from collections.abc import Iterator
from typing import IO, Annotated, Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from odt.api import models
from odt.api.deps import State
from odt.api.views import project_or_404, run_or_404
from odt.contracts import ProviderError
from odt.db import repo_cells, repo_datasets, repo_fleet, repo_images, repo_projects, repo_runs
from odt.domain.extra import image_of
from odt.ingest import IngestError
from odt.ingest import images as image_files
from odt.providers import SdProvider
from odt.providers.sd import SdCatalog

router = APIRouter(tags=["images"])

#: A cell id is a SQLite integer; a larger number names nothing.
_MAX_ID = 2**63 - 1
_LABEL_LENGTH = 200

GalleryFilter = Literal["all", "failed", "unreviewed", "approved", "rejected"]


# --- the gallery --------------------------------------------------------------


class GalleryImage(BaseModel):
    id: str
    url: str
    file: str
    """What an ``edit`` review sends to choose this image."""
    seed: int
    current: bool
    """False once the cell was run again."""
    verdict: str | None
    verdict_reason: str | None
    machine: str
    model: str
    elapsed_ms: int
    params: dict[str, Any]
    """The request as sent."""
    created_at: str


class GalleryReview(BaseModel):
    action: models.ReviewAction
    value: str | None


class GalleryCell(BaseModel):
    cell_id: int
    project_id: str
    project_name: str
    run_id: str
    run_number: int
    row_idx: int
    column_id: str
    column: str
    status: models.CellStatus
    error: str | None
    flag: str | None
    review: GalleryReview | None
    label: str | None
    """The row's value in the column that names the images, if there is one."""
    shown: str | None
    """The id of the image the cell holds; None when rejected or failed."""
    images: list[GalleryImage]


class GalleryCounts(BaseModel):
    all: int
    failed: int
    unreviewed: int
    approved: int
    rejected: int


class GalleryOut(BaseModel):
    total: int
    """How many cells pass the filter."""
    offset: int
    counts: GalleryCounts
    items: list[GalleryCell]


def _runs(
    conn: sqlite3.Connection, project_id: str | None, run_id: str | None, cell_id: int | None
) -> list[repo_runs.Run]:
    """The runs a gallery request covers, newest first. An arena's contenders
    only when the run or cell is named."""
    if cell_id is not None:
        try:
            named = repo_cells.get_cell(conn, cell_id).run_id
        except KeyError:
            raise HTTPException(404, "no such cell") from None
        if run_id is not None and run_id != named:
            raise HTTPException(404, "that cell is not in that run")
        run_id = named
    if project_id is not None:
        project_or_404(conn, project_id)
    if run_id is not None:
        run = run_or_404(conn, run_id)
        if project_id is not None and run.project_id != project_id:
            raise HTTPException(404, "that run is not in that project")
        return [run]
    projects = (
        [project_id]
        if project_id is not None
        else [project.id for project in repo_projects.list_projects(conn)]
    )
    found = [run for each in projects for run in repo_runs.list_runs(conn, each)]
    return sorted(found, key=lambda run: (run.created_at, run.number), reverse=True)


def _label(
    conn: sqlite3.Connection, run: repo_runs.Run, column_id: str, row_idx: int
) -> str | None:
    spec = next(spec for cid, _, spec in run.snapshot.columns if cid == column_id)
    image = image_of(spec)
    name_from = image.name_from if image else None
    if name_from is None:
        return None
    rows = repo_datasets.get_rows(conn, run.dataset_id, offset=row_idx, limit=1)
    if rows and name_from in rows[0][1]:
        return rows[0][1][name_from][:_LABEL_LENGTH] or None
    named = {spec.name: cid for cid, _, spec in run.snapshot.columns}.get(name_from)
    for cell in repo_cells.row_cells(conn, run.id, row_idx) if named else ():
        if cell.column_id == named:
            return (cell.effective_value or "")[:_LABEL_LENGTH] or None
    return None


def _image_out(image: repo_images.Image) -> GalleryImage:
    return GalleryImage(
        id=image.id,
        url=f"/api/images/{image.id}/file",
        file=image.file,
        seed=image.seed,
        current=image.current,
        verdict=image.verdict,
        verdict_reason=image.verdict_reason,
        machine=image.machine_name,
        model=image.served_model,
        elapsed_ms=image.elapsed_ms,
        params=image.params,
        created_at=image.created_at,
    )


@router.get("/images")
def list_images(
    state: State,
    project_id: str | None = None,
    run_id: str | None = None,
    cell_id: Annotated[int | None, Query(ge=1, le=_MAX_ID)] = None,
    wanted: Annotated[GalleryFilter, Query(alias="filter")] = "all",
    offset: Annotated[int, Query(ge=0, le=_MAX_ID)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 60,
) -> GalleryOut:
    """Image cells that hold an image or failed: newest run first, then by row."""
    with state.db(readonly=True) as conn:
        runs = _runs(conn, project_id, run_id, cell_id)
        columns = [
            (run.id, column_id, run_place, column_place)
            for run_place, run in enumerate(runs)
            for column_place, (column_id, _, spec) in enumerate(run.snapshot.columns)
            if image_of(spec) is not None
        ]
        counts, cells = repo_images.gallery(
            conn, columns, wanted=wanted, offset=offset, limit=limit, cell_id=cell_id
        )
        held = repo_images.of_cells(conn, [cell.cell_id for cell in cells])
        by_id = {run.id: run for run in runs}
        names = {project.id: project.name for project in repo_projects.list_projects(conn)}
        items: list[GalleryCell] = []
        for cell in cells:
            run = by_id[cell.run_id]
            images = held.get(cell.cell_id, [])
            items.append(
                GalleryCell(
                    cell_id=cell.cell_id,
                    project_id=run.project_id,
                    project_name=names.get(run.project_id, ""),
                    run_id=run.id,
                    run_number=run.number,
                    row_idx=cell.row_idx,
                    column_id=cell.column_id,
                    column=next(
                        spec.name
                        for cid, _, spec in run.snapshot.columns
                        if cid == cell.column_id
                    ),
                    status=cast(models.CellStatus, cell.status),
                    error=cell.error,
                    flag=cell.flag,
                    review=(
                        GalleryReview(
                            action=cast(models.ReviewAction, cell.review_action),
                            value=cell.review_value,
                        )
                        if cell.review_action
                        else None
                    ),
                    label=_label(conn, run, cell.column_id, cell.row_idx),
                    shown=next(
                        (image.id for image in images if image.file == cell.effective_value),
                        None,
                    ),
                    images=[_image_out(image) for image in images],
                )
            )
    return GalleryOut(
        total=counts[wanted], offset=offset, counts=GalleryCounts(**counts), items=items
    )


@router.get(
    "/images/{image_id}/file",
    response_class=FileResponse,
    responses={200: {"content": {"image/png": {}, "image/jpeg": {}}}},
)
def image_file(image_id: str, state: State) -> FileResponse:
    with state.db(readonly=True) as conn:
        image = repo_images.get(conn, image_id)
    path = image_files.path_of(state.settings.data_dir, image.file) if image else None
    if path is None:
        raise HTTPException(404, "no such image")
    return FileResponse(
        path,
        media_type="image/jpeg" if path.suffix == ".jpg" else "image/png",
        filename=path.name,
        content_disposition_type="inline",
        # An image never changes; only the signed-in browser may keep it.
        headers={"Cache-Control": "private, max-age=86400"},
    )


# --- the zip ------------------------------------------------------------------


class ImageZipIn(BaseModel):
    """The images of these cells, else of one project, else of every project."""

    model_config = ConfigDict(extra="forbid")

    project_id: str | None = None
    cell_ids: list[Annotated[int, Field(ge=1, le=_MAX_ID)]] | None = Field(
        default=None, min_length=1, max_length=10_000
    )

    @model_validator(mode="after")
    def _not_both(self) -> ImageZipIn:
        if self.project_id is not None and self.cell_ids is not None:
            raise ValueError("send project_id or cell_ids, not both")
        return self


def _chunks(handle: IO[bytes]) -> Iterator[bytes]:
    with handle:
        while block := handle.read(1024 * 1024):
            yield block


@router.post(
    "/images/zip",
    response_class=StreamingResponse,
    responses={200: {"content": {"application/zip": {}}}},
)
def zip_images(body: ImageZipIn, state: State) -> StreamingResponse:
    """Each run's CSV with its images beside it, under the names the CSV holds."""
    handle = tempfile.TemporaryFile(dir=state.settings.data_dir)  # gone once closed
    try:
        stem = "images"
        with state.db(readonly=True) as conn:
            if body.project_id is not None:
                name = project_or_404(conn, body.project_id).name
                safe = re.sub(r"[^A-Za-z0-9._-]+", "-", name).strip("-.")
                stem = f"{safe[:80]}-images" if safe else stem
            image_files.write_zip(
                conn,
                state.settings.data_dir,
                handle,
                project_id=body.project_id,
                cell_ids=body.cell_ids,
            )
        size = handle.tell()
        handle.seek(0)
    except IngestError as error:
        handle.close()
        raise HTTPException(422, str(error)) from error
    except BaseException:
        handle.close()
        raise
    return StreamingResponse(
        _chunks(handle),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{stem}.zip"',
            "Content-Length": str(size),
        },
    )


# --- what a column may be set to ----------------------------------------------


class ImageModelOption(BaseModel):
    id: str
    label: str
    default_width: int | None
    default_height: int | None
    default_steps: int | None
    default_guidance: float | None
    hosts: list[str]
    """The image servers that have it."""


class LoraOption(BaseModel):
    id: str
    label: str
    downloaded: bool
    notes: str | None
    hosts: list[str]
    """The image servers that have it downloaded."""


class SchedulerOption(BaseModel):
    key: str
    label: str


class ImageHostError(BaseModel):
    host: str
    detail: str


class ImageOptions(BaseModel):
    models: list[ImageModelOption]
    loras: list[LoraOption]
    schedulers: list[SchedulerOption]
    errors: list[ImageHostError]
    """Image servers that could not be asked."""


async def _ask(hosts: list[repo_fleet.Host]) -> list[SdCatalog | ProviderError]:
    async def one(host: repo_fleet.Host) -> SdCatalog | ProviderError:
        try:
            return await SdProvider(host.base_url, host_name=host.name).catalog()
        except ProviderError as error:
            return error

    return await asyncio.gather(*(one(host) for host in hosts))


def _whole(value: Any) -> int | None:
    return value if type(value) is int else None


def _options(hosts: list[repo_fleet.Host], found: list[SdCatalog | ProviderError]) -> ImageOptions:
    """One entry per id, over every server that answered."""
    models_: dict[str, ImageModelOption] = {}
    loras: dict[str, LoraOption] = {}
    schedulers: dict[str, SchedulerOption] = {}
    errors: list[ImageHostError] = []
    for host, catalog in zip(hosts, found, strict=True):
        if isinstance(catalog, ProviderError):
            errors.append(ImageHostError(host=host.name, detail=str(catalog)))
            continue
        for entry in catalog.models:
            guidance = entry.get("default_guidance")
            option = models_.setdefault(
                entry["id"],
                ImageModelOption(
                    id=entry["id"],
                    label=str(entry.get("label") or entry["id"]),
                    default_width=_whole(entry.get("default_width")),
                    default_height=_whole(entry.get("default_height")),
                    default_steps=_whole(entry.get("default_steps")),
                    default_guidance=(
                        float(guidance) if isinstance(guidance, (int, float)) else None
                    ),
                    hosts=[],
                ),
            )
            option.hosts.append(host.name)
        for entry in catalog.loras:
            notes = entry.get("notes")
            lora = loras.setdefault(
                entry["id"],
                LoraOption(
                    id=entry["id"],
                    label=str(entry.get("label") or entry["id"]),
                    downloaded=False,
                    notes=notes if isinstance(notes, str) else None,
                    hosts=[],
                ),
            )
            if entry.get("downloaded") is True:
                lora.downloaded = True
                lora.hosts.append(host.name)
        for entry in catalog.schedulers:
            schedulers.setdefault(
                entry["key"],
                SchedulerOption(key=entry["key"], label=str(entry.get("label") or entry["key"])),
            )
    return ImageOptions(
        models=list(models_.values()),
        loras=list(loras.values()),
        schedulers=list(schedulers.values()),
        errors=errors,
    )


@router.get("/images/options")
def image_options(state: State) -> ImageOptions:
    """The models, LoRAs and schedulers of the enabled image servers, asked now.
    Nothing is sent but the question."""
    with state.db(readonly=True) as conn:
        hosts = [h for h in repo_fleet.list_hosts(conn) if h.kind == "sd" and h.enabled]
    return _options(hosts, asyncio.run(_ask(hosts)) if hosts else [])
