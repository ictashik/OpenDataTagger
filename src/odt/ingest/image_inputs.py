"""Image files that go with a call (DESIGN §22, image inputs).

Images in data are copied in once, when the data comes in, under the path rules
of PLANSPEC §5: :func:`import_images` writes each into
``files/<project_id>/inputs/`` and puts the copy's name where the path was.

At run time a value is never followed as a path. :func:`stored_file` accepts
only the exact shape of a name ODT gave a file of this project, and builds the
path from its own parts; anything else a row holds names no file.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from odt.db._common import new_id
from odt.ingest.errors import IngestError
from odt.ingest.tables import Table

#: One imported image, at most.
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
#: All the images one import copies, at most.
MAX_TOTAL_BYTES = 2 * 1024**3
#: The two folders a call's images come from: generated, and imported with data.
GENERATED = "images"
IMPORTED = "inputs"

_SUFFIXES = (".png", ".jpg", ".jpeg")
_EXTENSIONS = {"PNG": "png", "JPEG": "jpg"}
_MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg"}
_PROJECT_ID = re.compile(r"[A-Za-z0-9_-]+")
#: A name ODT made: 32 hexadecimal digits, so nothing in it can lead elsewhere.
_NAME = re.compile(r"[0-9a-f]{32}\.(png|jpg)")


# --- at run time --------------------------------------------------------------


def is_stored_name(value: str, project_id: str, folder: str) -> bool:
    """Whether ``value`` is, to the letter, the name of a file ODT keeps in this
    folder of this project. Looks at the text only."""
    if not _PROJECT_ID.fullmatch(project_id):
        return False
    before, slash, name = value.rpartition("/")
    return bool(slash) and before == f"files/{project_id}/{folder}" and bool(_NAME.fullmatch(name))


def stored_file(data_dir: Path, project_id: str, value: str, folder: str) -> Path | None:
    """The file ``value`` names, or None. Only a regular file that is really in
    that folder of that project: no link out of it."""
    if not is_stored_name(value, project_id, folder):
        return None
    name = value.rpartition("/")[2]
    try:
        within = (data_dir / "files").resolve(strict=True) / project_id / folder
        path = (data_dir / "files" / project_id / folder / name).resolve(strict=True)
    except OSError:
        return None
    return path if path.parent == within and path.is_file() else None


def data_uri(path: Path) -> str:
    """A stored image as ``CompletionRequest.images`` holds it."""
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{_MEDIA_TYPES[path.suffix]};base64,{encoded}"


# --- import -------------------------------------------------------------------


@dataclass(frozen=True)
class Imported:
    table: Table
    """The data with each image path replaced by the copy's name."""
    created: tuple[str, ...]
    """The files this call wrote, relative to the data directory: for
    :func:`discard` when the data is not stored after all."""


def import_images(
    data_dir: Path,
    project_id: str,
    table: Table,
    columns: Sequence[str],
    *,
    base_dir: str | os.PathLike[str],
    roots: Sequence[Path] | None = None,
) -> Imported:
    """Copy the image files that ``columns`` of ``table`` name into the project.

    Paths are relative to ``base_dir``, and are read only under ``roots`` (by
    default :func:`~odt.planspec.data.plan_roots`): the rules of PLANSPEC §5.
    An empty value stays empty. A copy is named after its content, so the same
    data gives the same rows when it is imported again. All of it or nothing:
    :class:`IngestError` names the row (from 1) and column that cannot be read.
    """
    # planspec reads data through this package
    from odt.planspec.data import checked_file, plan_roots
    from odt.planspec.problems import PlanError

    if not _PROJECT_ID.fullmatch(project_id):
        raise IngestError("not a place an image can be written")
    missing = [name for name in columns if name not in table.columns]
    if missing:
        raise IngestError(f"there is no column {missing[0]!r} in the data")
    allowed = plan_roots(base_dir) if roots is None else tuple(roots)
    rows = [dict(row) for row in table.rows]
    copied: dict[str, str] = {}  # the path as written -> the copy's name
    created: list[str] = []
    total = 0
    try:
        for number, row in enumerate(rows, start=1):
            for column in dict.fromkeys(columns):
                given = row.get(column, "").strip()
                if not given:
                    row[column] = ""
                    continue
                if given not in copied:
                    where = f"row {number}, column {column!r}"
                    try:
                        if Path(given).suffix.lower() not in _SUFFIXES:
                            raise IngestError("is not a PNG or JPEG file")
                        path = checked_file(given, base_dir, allowed)
                        data, extension = _read_image(path)
                    except PlanError as error:
                        raise IngestError(f"{where}: {error.problems[0].message}") from error
                    except IngestError as error:
                        raise IngestError(f"{where}: {given[:100]!r} {error}") from error
                    total += len(data)
                    if total > MAX_TOTAL_BYTES:
                        raise IngestError("the images are larger than 2 GB together")
                    copied[given], new = _keep(data_dir, project_id, data, extension)
                    if new:
                        created.append(copied[given])
                row[column] = copied[given]
    except BaseException:
        discard(data_dir, created)
        raise
    return Imported(Table(table.columns, rows), tuple(created))


def discard(data_dir: Path, files: Sequence[str]) -> None:
    """Take away copies an import made."""
    for file in files:
        (data_dir / file).unlink(missing_ok=True)


def _read_image(path: Path) -> tuple[bytes, str]:
    """The bytes of a PNG or JPEG that can be read whole, and its extension."""
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_IMAGE_BYTES + 1)
    except OSError as error:
        raise IngestError("cannot be read") from error
    if len(data) > MAX_IMAGE_BYTES:
        raise IngestError("is larger than 10 MB")
    try:
        with Image.open(io.BytesIO(data), formats=tuple(_EXTENSIONS)) as picture:
            width, height = picture.size
            if width * height > MAX_IMAGE_PIXELS:
                raise IngestError("has more than 40 million pixels")
            picture.load()
            extension = _EXTENSIONS[picture.format or ""]
    except IngestError:
        raise
    except Exception as error:  # Pillow raises many kinds for a broken file
        raise IngestError("is not a PNG or JPEG image") from error
    return data, extension


def _keep(data_dir: Path, project_id: str, data: bytes, extension: str) -> tuple[str, bool]:
    """Write one copy: its name, and whether this wrote it."""
    name = f"{hashlib.sha256(data).hexdigest()[:32]}.{extension}"
    relative = f"files/{project_id}/{IMPORTED}/{name}"
    target = data_dir / relative
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.is_file() and target.read_bytes() == data:
        return relative, False
    part = target.parent / f".{new_id()}.part"  # never half a file under its name
    try:
        with part.open("xb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())  # the rows will say it is there (I6)
        os.replace(part, target)
    finally:
        with contextlib.suppress(OSError):
            part.unlink()
    return relative, True
