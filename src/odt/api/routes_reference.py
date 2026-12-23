"""A project's reference files (§23, §26): attach them, watch them being
indexed, remove them. The engine indexes; no request here calls a model."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel

from odt.api.deps import State
from odt.api.views import project_or_404
from odt.db import repo_fleet, repo_projects, repo_reference
from odt.domain.chunking import MAX_CHUNKS, MAX_FILE_BYTES
from odt.engine.retrieval import embedders, no_embedder
from odt.ingest import IngestError
from odt.ingest.reference import add_reference, remove_reference

router = APIRouter(tags=["reference"])


class ReferenceOut(BaseModel):
    id: str
    filename: str
    size_bytes: int
    embedding_model: str
    status: Literal["pending", "ready", "failed"]
    error: str | None
    """Why it failed, or what went wrong at the last try."""
    passages: int
    indexed: int
    """How many of the passages have their vector."""
    added_at: str


class ReferencesOut(BaseModel):
    files: list[ReferenceOut]
    passage_limit: int
    waiting: str | None
    """Why the pending files are not being indexed: no machine may take them."""


def _out(found: repo_reference.ReferenceFile) -> ReferenceOut:
    return ReferenceOut.model_validate(
        {
            "id": found.id,
            "filename": found.filename,
            "size_bytes": found.size_bytes,
            "embedding_model": found.embedding_model,
            "status": found.status,
            "error": found.error,
            "passages": found.chunk_count,
            "indexed": found.embedded,
            "added_at": found.added_at,
        }
    )


def _waiting(
    conn: sqlite3.Connection,
    project: repo_projects.Project,
    files: list[repo_reference.ReferenceFile],
) -> str | None:
    pending = next((found for found in files if found.status == "pending"), None)
    if pending is None:
        return None
    hosts = {host.id: host for host in repo_fleet.list_hosts(conn)}
    eligible, choices = embedders(
        hosts,
        repo_fleet.list_machines(conn),
        pending.embedding_model,
        project_machines=project.allowed_machines,
    )
    return None if eligible else no_embedder(choices, pending.embedding_model)


@router.get("/projects/{project_id}/references")
def list_references(project_id: str, state: State) -> ReferencesOut:
    with state.db(readonly=True) as conn:
        project = project_or_404(conn, project_id)
        files = repo_reference.list_files(conn, project_id)
        waiting = _waiting(conn, project, files)
    return ReferencesOut(
        files=[_out(found) for found in files], passage_limit=MAX_CHUNKS, waiting=waiting
    )


@router.post("/projects/{project_id}/references", status_code=201)
def upload_reference(
    project_id: str,
    file: UploadFile,
    embedding_model: Annotated[str, Form(max_length=200)],
    state: State,
) -> ReferenceOut:
    """A ``.csv``, ``.pdf``, ``.txt`` or ``.md`` file. Runs started from now on
    use it. Sending the same file again retries one that failed."""
    limit = min(state.settings.max_upload_bytes, MAX_FILE_BYTES)
    with state.db(readonly=True) as conn:
        project_or_404(conn, project_id)
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"the file is larger than {limit // (1024 * 1024)} MB")
    with state.db() as conn:
        try:
            added = add_reference(
                conn,
                state.settings.data_dir,
                project_id,
                file.filename or "",
                data,
                embedding_model,
            )
        except IngestError as error:
            raise HTTPException(422, str(error)) from error
    return _out(added.file)


@router.delete("/references/{reference_id}", status_code=204, response_class=Response)
def delete_reference(reference_id: str, state: State) -> None:
    """No later run uses the file. A run that already does keeps it (I2)."""
    with state.db() as conn:
        if not remove_reference(conn, state.settings.data_dir, reference_id):
            raise HTTPException(404, "no such reference file")
