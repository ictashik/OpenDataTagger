"""What a plan brings besides its rows: reference files (DESIGN §23) and the
image files its data names (§22), read under the path rules of PLANSPEC §5.

A message may quote what the plan says, never a value of its data: whoever
validates a plan sees it, and through MCP that is a model.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from odt.db import repo_projects, repo_reference
from odt.domain.chunking import (
    MAX_CHUNKS,
    MAX_FILE_BYTES,
    SUFFIXES,
    lookup_of,
    value_in,
)
from odt.domain.extra import ExtraError, Retrieval
from odt.engine.runs import csv_files_with
from odt.ingest import IngestError, Table
from odt.ingest.image_inputs import ImageFileError, check_images
from odt.ingest.reference import Added, add_reference, label_of, read_chunks
from odt.planspec.compiler import Compiled, ReferenceRequest
from odt.planspec.data import checked_file
from odt.planspec.problems import PlanError, Problem, pointer

_REMOVE = "a person removes files with: odt ref remove PROJECT FILE"


@dataclass(frozen=True)
class ReferenceData:
    """One file of the plan's ``references``, read."""

    place: int  # in references.files
    label: str
    data: bytes
    passages: int
    first: str
    """The text of the first passage, which names a CSV's columns."""


def _lookups(compiled: Compiled) -> list[tuple[int, Retrieval]]:
    """``(column index, what it looks up)`` of the columns that do."""
    found = []
    for index, spec in enumerate(compiled.columns):
        try:
            wanted = lookup_of(spec)
        except ExtraError:  # reported with the column's settings
            continue
        if wanted is not None:
            found.append((index, wanted))
    return found


def read_references(
    compiled: Compiled, base_dir: str | os.PathLike[str], roots: Sequence[Path]
) -> tuple[tuple[ReferenceData, ...], list[Problem]]:
    """The plan's reference files, and everything wrong with them whatever the
    project holds."""
    request = compiled.references
    if request is None:
        return (), []
    problems: list[Problem] = []
    if not _lookups(compiled):
        problems.append(
            Problem(
                pointer("references"),
                "no column looks anything up, so no model would see these files",
                'add "retrieval" to the column that should read them, or remove "references"',
            )
        )
    if not request.embedding_model:
        at = pointer("references", "embedding_model")
        problems.append(Problem(at, "the tag is blank", "name an embedding model"))
    found: list[ReferenceData] = []
    labels: set[str] = set()
    for place, given in enumerate(request.files):
        at = pointer("references", "files", place)
        kinds = ", ".join(SUFFIXES)
        if Path(given).suffix.lower() not in SUFFIXES:
            problems.append(Problem(at, f"{given!r} is not a reference file", f"use one of {kinds}"))
            continue
        try:
            path = checked_file(given, base_dir, roots, at=at)
            with path.open("rb") as handle:
                data = handle.read(MAX_FILE_BYTES + 1)
            label = label_of(Path(given).name)
            chunks = read_chunks(label, data)
        except PlanError as error:
            problems.extend(error.problems)
            continue
        except IngestError as error:
            problems.append(Problem(at, str(error), "fix the file, or leave it out"))
            continue
        except OSError:
            problems.append(Problem(at, f"{given!r} cannot be read", "check its permissions"))
            continue
        if label in labels:
            problems.append(
                Problem(at, f"two files are called {label!r}", "give them different names")
            )
        labels.add(label)
        found.append(ReferenceData(place, label, data, len(chunks), chunks[0].text))
    if sum(item.passages for item in found) > MAX_CHUNKS:
        problems.append(
            Problem(
                pointer("references", "files"),
                f"these files hold more than {MAX_CHUNKS} passages together",
                "attach less",
            )
        )
    return tuple(found), problems


def attached_files(
    conn: sqlite3.Connection, project: repo_projects.Project | None
) -> list[repo_reference.ReferenceFile]:
    return [] if project is None else repo_reference.list_files(conn, project.id)


def embedding_model(
    compiled: Compiled, attached: Sequence[repo_reference.ReferenceFile]
) -> str | None:
    """The model the plan's lookups would use; None when nothing is looked up."""
    if not _lookups(compiled):
        return None
    if compiled.references is not None:
        return compiled.references.embedding_model
    return attached[0].embedding_model if attached else None


def project_reference_problems(
    conn: sqlite3.Connection,
    project: repo_projects.Project | None,
    compiled: Compiled,
    files: Sequence[ReferenceData],
) -> list[Problem]:
    """What is wrong with the lookups of a plan against what the project holds."""
    problems: list[Problem] = []
    attached = attached_files(conn, project)
    wanting = _lookups(compiled)
    request = compiled.references
    if request is None:
        if not wanting:
            return []
        at = pointer("columns", wanting[0][0], "retrieval")
        if not attached:
            return [
                Problem(
                    at,
                    "there are no reference files to look things up in",
                    'add "references" to the plan, or remove "retrieval"',
                )
            ]
    else:
        total = sum(item.passages for item in files)
        named = {item.label: item for item in files}
        for existing in attached:
            item = named.get(existing.filename)
            if item is None:
                total += existing.chunk_count
            elif not _same(existing, item):
                problems.append(
                    Problem(
                        pointer("references", "files", item.place),
                        f"a file called {item.label!r} is attached already, with other content",
                        f"{_REMOVE}; or give this file another name, and both are looked up",
                    )
                )
        other = next((f for f in attached if f.embedding_model != request.embedding_model), None)
        if other is not None:
            problems.append(
                Problem(
                    pointer("references", "embedding_model"),
                    f"the project's reference files use {other.embedding_model!r}, and a project"
                    " has one embedding model",
                    f"use that model ({_REMOVE})",
                )
            )
        if total > MAX_CHUNKS:
            problems.append(
                Problem(
                    pointer("references", "files"),
                    f"the project would hold more than {MAX_CHUNKS} passages",
                    _REMOVE,
                )
            )
    named_labels = {item.label for item in files}
    broken = next(
        (f for f in attached if f.status == "failed" and f.filename not in named_labels), None
    )
    if wanting and broken is not None:
        problems.append(
            Problem(
                pointer("columns", wanting[0][0], "retrieval"),
                f"reference file {broken.filename!r} could not be indexed",
                f"name it in references.files to try it again ({_REMOVE})",
            )
        )
    for index, wanted in wanting:
        source = wanted.options_from
        if source is None:
            continue
        in_plan = any(
            item.label.lower().endswith(".csv") and value_in(item.first, source) is not None
            for item in files
        )
        if not in_plan and not csv_files_with(conn, attached, source):
            problems.append(
                Problem(
                    pointer("columns", index, "retrieval", "options_from"),
                    f"no reference CSV has a column {source!r}",
                    "name a column of a .csv file in references.files",
                )
            )
    return problems


def _same(existing: repo_reference.ReferenceFile, item: ReferenceData) -> bool:
    return existing.sha256 == hashlib.sha256(item.data).hexdigest()


def unnamed_files(
    attached: Sequence[repo_reference.ReferenceFile], files: Sequence[ReferenceData]
) -> list[str]:
    """Labels of the project's files the plan does not name."""
    named = {item.label for item in files}
    return [existing.filename for existing in attached if existing.filename not in named]


def attach(
    conn: sqlite3.Connection,
    data_dir: Path,
    project_id: str,
    request: ReferenceRequest,
    files: Sequence[ReferenceData],
    added: list[Added],
) -> None:
    """Attach the plan's files; a file attached already is left as it is. Each
    goes into ``added`` as it is done, so that the caller can
    :func:`discard` them when the plan is not applied after all."""
    for item in files:
        try:
            added.append(
                add_reference(
                    conn, data_dir, project_id, item.label, item.data, request.embedding_model
                )
            )
        except IngestError as error:
            at = pointer("references", "files", item.place)
            raise PlanError([Problem(at, str(error), _REMOVE)]) from error


def discard(data_dir: Path, added: Sequence[Added]) -> None:
    """Take away the copies of files whose rows were rolled back."""
    for item in added:
        if item.created:
            (data_dir / item.file.file).unlink(missing_ok=True)


def data_image_problems(
    compiled: Compiled,
    table: Table,
    base_dir: str | os.PathLike[str],
    roots: Sequence[Path],
    relative: bool,
) -> list[Problem]:
    """``data.images`` against the data: the columns exist and every file they
    name can be imported. Nothing is written."""
    names = compiled.data_images
    if not names:
        return []
    problems = [
        Problem(
            pointer("data", "images", place),
            f"there is no column {name!r}",
            f"use one of {', '.join(table.columns)}",
        )
        for place, name in enumerate(names)
        if name not in table.columns
    ]
    if problems:
        return problems
    fix = (
        "name a PNG or JPEG file in the plan's folder or in one of ODT_PLAN_ROOTS,"
        " or leave the value empty"
    )
    try:
        check_images(table, names, base_dir=base_dir, roots=roots, relative=relative)
    except ImageFileError as error:  # its path is a value of the data: not quoted
        said = f"row {error.row}, column {error.column!r}: {error.why}"
        return [Problem(pointer("data", "images"), said, fix)]
    except IngestError as error:
        return [Problem(pointer("data", "images"), str(error), fix)]
    return []
