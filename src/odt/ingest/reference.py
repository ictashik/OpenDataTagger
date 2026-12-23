"""Attaching reference files to a project and removing them (DESIGN §23).

The original is kept in ``files/<project_id>/reference/`` under a name ODT
chooses; the name it came with is a label and never part of a path. Its
passages are written with it, so a file that cannot be read is refused at once
and the engine only has their vectors to make.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import logging
import os
import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from odt.config import cloud_refusal, permitted_models
from odt.db import repo_projects, repo_reference, repo_runs, write
from odt.db._common import new_id
from odt.domain.chunking import (
    MAX_CHUNKS,
    MAX_FILE_BYTES,
    SUFFIXES,
    Chunk,
    lookup_of,
    page_chunks,
    row_chunks,
    window_chunks,
)
from odt.domain.extra import ExtraError
from odt.ingest.csvio import decode_text, parse_delimited
from odt.ingest.errors import IngestError

_LABEL_LIMIT = 200

# What pypdf says about a damaged file quotes it, and logs never hold data.
logging.getLogger("pypdf").setLevel(logging.CRITICAL)


@dataclass(frozen=True)
class Added:
    file: repo_reference.ReferenceFile
    created: bool
    """False when this very file was attached already; a failed one is then
    tried again."""


def label_of(filename: str) -> str:
    """The name a file is known by: its last part, printable and not too long."""
    name = PurePosixPath(filename.replace("\\", "/")).name
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    if len(name) > _LABEL_LIMIT:
        suffix = PurePosixPath(name).suffix[:16]
        name = name[: _LABEL_LIMIT - len(suffix)] + suffix
    return name or "reference"


def _pdf_pages(data: bytes) -> Iterator[str]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        # A file that only restricts printing or copying opens with no password.
        reader.decrypt("")
    for page in reader.pages:
        yield page.extract_text() or ""


def read_chunks(label: str, data: bytes) -> list[Chunk]:
    """The passages of a file, by the suffix of its name."""
    suffix = PurePosixPath(label).suffix.lower()
    if suffix not in SUFFIXES:
        raise IngestError(f"a reference file is one of {', '.join(SUFFIXES)}, not {label!r}")
    if len(data) > MAX_FILE_BYTES:
        raise IngestError(
            f"{label!r} is larger than {MAX_FILE_BYTES // (1024 * 1024)} MB, the most a"
            " reference file may be"
        )
    if suffix == ".csv":
        columns, rows = parse_delimited(decode_text(data))
        chunks = row_chunks(label, columns, rows)
    elif suffix == ".pdf":
        try:
            chunks = page_chunks(label, _pdf_pages(data))
        except Exception as error:  # pypdf raises many kinds for a damaged file
            raise IngestError(
                f"{label!r} could not be read as a PDF: {str(error)[:200] or type(error).__name__}"
            ) from error
    else:
        chunks = window_chunks(decode_text(data), label)
    if not chunks:
        raise IngestError(f"no text could be read from {label!r}")
    if len(chunks) > MAX_CHUNKS:
        raise IngestError(_too_many(label))
    return chunks


def _too_many(label: str) -> str:
    return f"with {label!r} the project would hold more than {MAX_CHUNKS} passages"


def add_reference(
    conn: sqlite3.Connection,
    data_dir: Path,
    project_id: str,
    filename: str,
    data: bytes,
    embedding_model: str,
) -> Added:
    """Attach a file. Runs created from now on look things up in it."""
    model = embedding_model.strip()
    if not model:
        raise IngestError("name the embedding model, for example nomic-embed-text:latest")
    if not permitted_models((model,)):  # I4: the file's text would leave this computer
        raise IngestError(cloud_refusal(model))
    if repo_projects.get(conn, project_id) is None:
        raise IngestError(f"there is no project with id {project_id}")
    label = label_of(filename)
    digest = hashlib.sha256(data).hexdigest()
    chunks = read_chunks(label, data)

    file_id = new_id()
    suffix = PurePosixPath(label).suffix.lower()
    relative = f"files/{project_id}/reference/{file_id}{suffix}"
    target = data_dir / relative
    _save(target, data)
    kept = False
    try:
        with write(conn):
            if repo_projects.get(conn, project_id) is None:
                raise IngestError(f"there is no project with id {project_id}")
            attached = repo_reference.list_files(conn, project_id)
            same = next((f for f in attached if f.filename == label), None)
            if same is not None:
                if (same.sha256, same.embedding_model) != (digest, model):
                    raise IngestError(
                        f"a file called {label!r} is attached already; remove it first"
                    )
                if same.status == "failed":
                    repo_reference.set_status(conn, same.id, "pending")
                found = repo_reference.get_file(conn, same.id)
                assert found is not None
                return Added(found, created=False)
            other = next((f for f in attached if f.embedding_model != model), None)
            if other is not None:
                raise IngestError(
                    f"the project's reference files use {other.embedding_model!r}, and a project"
                    " has one embedding model; use it, or remove those files first"
                )
            if sum(f.chunk_count for f in attached) + len(chunks) > MAX_CHUNKS:
                raise IngestError(_too_many(label))
            added = repo_reference.add_file(
                conn,
                file_id=file_id,
                project_id=project_id,
                filename=label,
                file=relative,
                sha256=digest,
                size_bytes=len(data),
                embedding_model=model,
                chunks=[(chunk.source, chunk.text) for chunk in chunks],
            )
        kept = True
        return Added(added, created=True)
    finally:
        if not kept:
            target.unlink(missing_ok=True)


def _save(target: Path, data: bytes) -> None:
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def remove_reference(conn: sqlite3.Connection, data_dir: Path, file_id: str) -> bool:
    """Detach a file, so that no later run uses it. It is deleted, unless a run
    that looks things up may have used it: that run keeps it (I2). False when
    there is no such file attached."""
    with write(conn):
        found = repo_reference.get_file(conn, file_id)
        if found is None or found.removed_at is not None:
            return False
        used = any(
            run.created_at >= found.added_at and _looks_up(run)
            for run in repo_runs.list_runs(conn, found.project_id, arenas=True)
        )
        if used:
            repo_reference.mark_removed(conn, file_id)
        else:
            repo_reference.delete_file(conn, file_id)
    if not used:
        (data_dir / found.file).unlink(missing_ok=True)
    return True


def _looks_up(run: repo_runs.Run) -> bool:
    for _column_id, _version_id, spec in run.snapshot.columns:
        try:
            if lookup_of(spec) is not None:
                return True
        except ExtraError:  # unreadable settings: keep what the run may need
            return True
    return False


def remove_project_files(data_dir: Path, project_id: str) -> None:
    """The reference files of a project that was deleted."""
    if not project_id.isalnum():
        return
    folder = data_dir / "files" / project_id
    shutil.rmtree(folder / "reference", ignore_errors=True)
    with contextlib.suppress(OSError):  # other files of the project are still there
        folder.rmdir()
