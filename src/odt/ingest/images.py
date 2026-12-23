"""Generated images as files (DESIGN §22): where they are written, what they are
called when they leave, and the zip.

ODT names every file itself, ``files/<project_id>/images/<image_id>.<ext>``
under the data directory, so row data is never part of a path on this computer.
A name made from row data appears only in an export and a zip, reduced to
letters, digits, ``_`` and ``-``.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import zipfile
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from PIL import Image

from odt.db import repo_datasets, repo_images, repo_projects, repo_runs
from odt.db._common import new_id
from odt.domain.extra import MAX_SEED, image_of, is_image
from odt.ingest.errors import IngestError
from odt.ingest.image_inputs import GENERATED, IMPORTED

#: The longest name made from row data.
NAME_LENGTH = 80
JPEG_QUALITY = 92
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_EXTENSIONS = ("png", "jpg")
_PROJECT_ID = re.compile(r"[A-Za-z0-9_-]+")
_IMAGE_FILE = re.compile(r"files/[A-Za-z0-9_-]+/images/[A-Za-z0-9_-]+\.(png|jpg)")
_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")


@dataclass(frozen=True)
class Generation:
    """What an image server's reply holds."""

    images: tuple[bytes, ...]
    """PNG files."""
    seed: int | None


def read_reply(text: str) -> Generation:
    """``POST /generate``'s reply. Raises ``ValueError`` saying what is wrong
    with it; the message never quotes it."""
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise ValueError("the reply is not JSON") from None
    listed = data.get("images") if isinstance(data, dict) else None
    if not isinstance(listed, list) or not listed:
        raise ValueError("no image in the reply")
    found: list[bytes] = []
    for item in listed:
        try:
            blob = base64.b64decode(item, validate=True)
        except (binascii.Error, TypeError, ValueError):
            raise ValueError("an image in the reply is not base64") from None
        if not blob.startswith(_PNG_SIGNATURE):
            raise ValueError("an image in the reply is not a PNG file")
        found.append(blob)
    seed = data.get("seed_used")
    usable = type(seed) is int and 0 <= seed <= MAX_SEED
    return Generation(tuple(found), seed if usable else None)


# --- files --------------------------------------------------------------------


def _encode(png: bytes, extension: str) -> bytes:
    """The bytes to store: the PNG as sent, or a JPEG of it on white. A file
    that cannot be read whole raises."""
    with Image.open(io.BytesIO(png), formats=("PNG",)) as picture:
        picture.load()
        if extension == "png":
            return png
        if picture.mode in ("RGBA", "LA", "PA", "P"):  # JPEG has no transparency
            rgba = picture.convert("RGBA")
            flat = Image.new("RGB", rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.getchannel("A"))
        else:
            flat = picture.convert("RGB")
        out = io.BytesIO()
        flat.save(out, "JPEG", quality=JPEG_QUALITY)
        return out.getvalue()


def store(
    data_dir: Path, project_id: str, images: Sequence[bytes], extension: str
) -> list[tuple[str, str]]:
    """Write each PNG as a new file of the project: ``(image id, path relative
    to the data directory)`` of each. All of them, or none."""
    if extension not in _EXTENSIONS or not _PROJECT_ID.fullmatch(project_id):
        raise ValueError("not a place an image can be written")
    (data_dir / "files" / project_id / "images").mkdir(mode=0o700, parents=True, exist_ok=True)
    written: list[tuple[str, str]] = []
    try:
        for png in images:
            image_id = new_id()
            relative = f"files/{project_id}/images/{image_id}.{extension}"
            data = _encode(png, extension)
            with (data_dir / relative).open("xb") as handle:
                written.append((image_id, relative))
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())  # the database will say it is there (I6)
    except BaseException:
        remove(data_dir, [relative for _, relative in written])
        raise
    return written


def path_of(data_dir: Path, file: str) -> Path | None:
    """The image file ``file`` names, or None. Only a regular file of an images
    folder under ``files/``, whatever the database says."""
    if not _IMAGE_FILE.fullmatch(file):
        return None
    try:
        path = (data_dir / file).resolve(strict=True)
        root = (data_dir / "files").resolve(strict=True)
    except OSError:
        return None
    return path if path.is_relative_to(root) and path.is_file() else None


def remove(data_dir: Path, files: Iterable[str]) -> None:
    for file in files:
        path = path_of(data_dir, file)
        if path is not None:
            path.unlink(missing_ok=True)


def remove_project(data_dir: Path, project_id: str) -> None:
    """A deleted project takes its images with it, those of its data too."""
    if not _PROJECT_ID.fullmatch(project_id):
        return
    folder = data_dir / "files" / project_id
    for kind in (GENERATED, IMPORTED):
        shutil.rmtree(folder / kind, ignore_errors=True)
    with contextlib.suppress(OSError):
        folder.rmdir()  # only when nothing else is kept there


# --- names --------------------------------------------------------------------


@dataclass(frozen=True)
class NamedImage:
    cell_id: int
    row_idx: int
    column_id: str
    file: str
    """Where it is, relative to the data directory."""
    name: str
    """What it is called in an export and a zip: ``images/<name>.<ext>``."""
    shown: bool
    """The one the cell holds: an export writes its name as the value."""


def safe_name(value: str, fallback: str) -> str:
    """``value`` as part of a file name: letters, digits, ``_`` and ``-``."""
    return _UNSAFE.sub("_", value).strip("_")[:NAME_LENGTH] or fallback


def _unique(name: str, row_idx: int, used: set[str]) -> str:
    """``name``, or ``name_row<idx>`` when taken. Case does not tell two files
    apart on every computer."""
    found, again = name, 1
    if found.casefold() in used:
        found = f"{name}_row{row_idx}"
        while found.casefold() in used:
            again += 1
            found = f"{name}_row{row_idx}_{again}"
    used.add(found.casefold())
    return found


def _naming_values(
    conn: sqlite3.Connection, run: repo_runs.Run, names: Collection[str]
) -> dict[tuple[str, int], str]:
    """``{(column name, row): value}`` of the data or output columns that name
    images."""
    found: dict[tuple[str, int], str] = {}
    if not names:
        return found
    dataset = repo_datasets.get_dataset(conn, run.dataset_id)
    inputs = set(names) & set(dataset.columns if dataset else ())
    if inputs:
        for idx, data in repo_datasets.get_rows(conn, run.dataset_id):
            found.update({(name, idx): data.get(name, "") for name in inputs})
    outputs = {spec.name: column_id for column_id, _, spec in run.snapshot.columns}
    for name in set(names) - inputs:
        if name in outputs:
            for cell in repo_images.cells_of_columns(conn, run.id, [outputs[name]]):
                found[name, cell.row_idx] = cell.effective_value or ""
    return found


def name_images(conn: sqlite3.Connection, run: repo_runs.Run) -> list[NamedImage]:
    """Every image of a run that leaves with it, by row and column, with its
    name. A cell that shows no image (failed, rejected, not made) has none. The
    names are settled over the whole run, so an export and a zip of part of it
    agree."""
    columns = run.snapshot.columns
    settings = {
        column_id: chosen
        for column_id, _, spec in columns
        if (chosen := image_of(spec)) is not None
    }
    if not settings:
        return []
    position = {column_id: place for place, (column_id, _, _) in enumerate(columns)}
    cells = sorted(
        repo_images.cells_of_columns(conn, run.id, settings),
        key=lambda cell: (cell.row_idx, position[cell.column_id]),
    )
    images = repo_images.of_run(conn, run.id)
    values = _naming_values(conn, run, {s.name_from for s in settings.values() if s.name_from})
    used: set[str] = set()
    found: list[NamedImage] = []
    for cell in cells:
        held = images.get(cell.cell_id, [])
        shown = next((image for image in held if image.file == cell.effective_value), None)
        if shown is None:
            continue
        name_from = settings[cell.column_id].name_from
        value = values.get((name_from, cell.row_idx), "") if name_from else ""
        stem = _unique(safe_name(value, f"row{cell.row_idx}"), cell.row_idx, used)
        others = [  # a picture the check rejected leaves only if it is the one shown
            image
            for image in held
            if image.current and image.id != shown.id and image.verdict != "rejected"
        ]
        for number, image in enumerate([shown, *others], start=1):
            name = stem if number == 1 else _unique(f"{stem}_{number}", cell.row_idx, used)
            extension = image.file.rsplit(".", 1)[-1]
            found.append(
                NamedImage(
                    cell.cell_id,
                    cell.row_idx,
                    cell.column_id,
                    image.file,
                    f"images/{name}.{extension}",
                    number == 1,
                )
            )
    return found


def has_images(run: repo_runs.Run) -> bool:
    return any(is_image(spec) for _, _, spec in run.snapshot.columns)


# --- the zip ------------------------------------------------------------------


@dataclass(frozen=True)
class ZipContents:
    images: int
    missing: int
    """Files the database names that are not on disk."""


def write_zip(
    conn: sqlite3.Connection,
    data_dir: Path,
    out: IO[bytes],
    *,
    run_id: str | None = None,
    project_id: str | None = None,
    cell_ids: Sequence[int] | None = None,
) -> ZipContents:
    """A zip of the images of the cells ``cell_ids``, else of one run, else of
    one project, else of all: each run's CSV with ``images/`` beside it, in a
    folder per run when there are several. :class:`IngestError` when there is
    nothing to put in."""
    from odt.ingest.export import export_run  # the export takes its names from here

    wanted = None if cell_ids is None else set(cell_ids)
    if wanted is not None or run_id is not None:
        if wanted is not None:
            ids = repo_images.run_ids_of_cells(conn, sorted(wanted))
        else:
            ids = [str(run_id)]
        runs = [run for each in ids if (run := repo_runs.get_run(conn, each))]
    else:
        projects = (
            [project_id]
            if project_id is not None
            else [project.id for project in repo_projects.list_projects(conn)]
        )
        runs = [run for each in projects for run in repo_runs.list_runs(conn, each)]
    parts = []
    for run in runs:
        if has_images(run):
            named = [n for n in name_images(conn, run) if wanted is None or n.cell_id in wanted]
            if named:
                parts.append((run, named))
    if not parts:
        raise IngestError("there are no images to put in a zip")

    folders: set[str] = set()
    written = missing = 0
    with zipfile.ZipFile(out, "w") as archive:
        for run, named in parts:
            table = export_run(conn, run.id, fmt="csv")
            folder = ""
            if len(parts) > 1:
                stem, number = table.filename.removesuffix(".csv"), 1
                folder = stem
                while folder.casefold() in folders:
                    number += 1
                    folder = f"{stem}-{number}"
                folders.add(folder.casefold())
                folder += "/"
            archive.writestr(folder + table.filename, table.data, zipfile.ZIP_DEFLATED)
            for image in named:
                path = path_of(data_dir, image.file)
                if path is None:
                    missing += 1
                    continue
                archive.write(path, folder + image.name, zipfile.ZIP_STORED)  # compressed already
                written += 1
    return ZipContents(written, missing)
