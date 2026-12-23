"""Files to datasets: CSV, TSV, JSONL and XLSX become columns and rows of strings.

The file is read once, into the database, and not kept (DESIGN §5). A dataset's
``sha256`` is that of its *content* (columns and rows), not of the file's bytes,
so the same data arriving with another encoding, line end or format is
recognised as the same.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import shutil
import sqlite3
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import openpyxl

from odt.db import repo_datasets, repo_projects
from odt.db.connection import write
from odt.ingest.csvio import decode_text, header_names, parse_delimited
from odt.ingest.errors import IngestError

#: The upload limit of DESIGN §15.
MAX_BYTES = 50 * 1024 * 1024

#: A workbook is a zip, and an upload is not trusted. It may unpack to this many
#: times the size limit, hold this many times the limit of text (one stored text
#: can fill any number of cells), Excel's number of rows, and this many cells.
_XLSX_EXPANSION = 10
_XLSX_TEXT = 4
_XLSX_MAX_ROWS = 1_048_576
_XLSX_MAX_CELLS = 10_000_000

_ZIP_MAGIC = b"PK\x03\x04"
_XLS_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


@dataclass(frozen=True)
class Table:
    """Data as the database holds it: named columns and rows of strings."""

    columns: tuple[str, ...]
    rows: list[dict[str, str]]

    def sha256(self) -> str:
        """Hash of the content. Raises :class:`IngestError` for text the
        database cannot store."""
        digest = hashlib.sha256()
        try:
            digest.update(_line(list(self.columns)))
            for row in self.rows:
                digest.update(_line([row.get(name, "") for name in self.columns]))
        except UnicodeEncodeError as error:
            raise IngestError("the data holds half a surrogate pair; it is not text") from error
        return digest.hexdigest()


def _line(values: list[str]) -> bytes:
    # json never writes a raw newline, so the lines cannot run into each other.
    return (json.dumps(values, ensure_ascii=False) + "\n").encode("utf-8")


def _megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):.0f} MB" if size >= 1024 * 1024 else f"{size} bytes"


def _read_bytes(path: Path, max_bytes: int) -> bytes:
    try:
        if not path.is_file():
            raise IngestError(f"there is no file at {path}")
        with path.open("rb") as handle:
            data = handle.read(max_bytes + 1)
    except OSError as error:
        raise IngestError(f"cannot read {path}: {error.strerror or error}") from error
    return data


def read_table(
    source: str | os.PathLike[str] | bytes,
    *,
    filename: str | None = None,
    max_bytes: int = MAX_BYTES,
) -> Table:
    """Read a path, or the bytes of an upload, into a :class:`Table`.

    The format follows the name (``filename``, else the path): ``.tsv``,
    ``.jsonl`` and ``.xlsx``, anything else is CSV. A workbook uploaded under a
    ``.csv`` name is read as a workbook, as v1 did.
    """
    if isinstance(source, bytes):
        data, name = source, filename or ""
    else:
        path = Path(source)
        data, name = _read_bytes(path, max_bytes), filename or path.name
    if len(data) > max_bytes:
        raise IngestError(f"the file is larger than {_megabytes(max_bytes)}")
    suffix = Path(name).suffix.lower()
    if data.startswith(_XLS_MAGIC):
        raise IngestError("old .xls workbooks cannot be read; save it as .xlsx or CSV")
    if suffix == ".xlsx" or data.startswith(_ZIP_MAGIC):
        table = _read_xlsx(data, max_bytes)
    elif suffix in (".jsonl", ".ndjson"):
        table = _read_jsonl(decode_text(data))
    else:
        columns, rows = parse_delimited(decode_text(data), "\t" if suffix == ".tsv" else ",")
        table = Table(columns, rows)
    return table


def json_text(value: Any) -> str:
    """A JSON value as the string a cell holds: ``null`` is empty, text stays as
    it is, anything else is written as compact JSON."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def table_from_objects(objects: Sequence[dict[str, Any]]) -> Table:
    """A table from JSON objects: the columns are their keys, in first-seen
    order, and a key an object lacks is an empty value."""
    names: dict[str, None] = {}
    for item in objects:
        for key in item:
            names.setdefault(key, None)
    if "" in names:
        raise IngestError("a column name is empty")
    columns = tuple(names)
    rows = [{name: json_text(item.get(name)) for name in columns} for item in objects]
    return Table(columns, rows)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _read_jsonl(text: str) -> Table:
    objects: list[dict[str, Any]] = []
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line, parse_constant=_reject_constant)
        except (ValueError, RecursionError) as error:
            raise IngestError(f"line {number}: not valid JSON ({error})") from error
        if not isinstance(item, dict):
            raise IngestError(f"line {number}: each line must be a JSON object")
        objects.append(item)
    if not objects:
        raise IngestError("the file is empty: there are no records")
    return table_from_objects(objects)


def _excel_text(value: Any) -> str:
    """A worksheet value as v1 wrote it when it converted a workbook."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, dt.datetime):
        if value.time() == dt.time():
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    return str(value)


def _unpacked(data: bytes, limit: int) -> io.BytesIO:
    """The workbook's zip again, unpacked and stored, at most ``limit`` bytes.

    The sizes a zip declares do not bound what reading a part in one go expands
    to. Here every part is read in chunks and cut at its declared size, and
    openpyxl is given only that.
    """
    copy = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source:
        parts = {part.filename: part for part in source.infolist()}
        if sum(part.file_size for part in parts.values()) > limit:
            raise IngestError("the workbook unpacks to far more than the size limit")
        with zipfile.ZipFile(copy, "w") as target:
            for name, part in parts.items():
                with source.open(part) as read, target.open(name, "w") as written:
                    shutil.copyfileobj(read, written, 1 << 20)
    return copy


def _sheet_rows(sheet: Any, max_bytes: int) -> list[list[str]]:
    """The non-empty rows of a worksheet, as strings, without trailing empties."""
    # The sheet's own claim about its size may be wrong: it would cut data off.
    sheet.reset_dimensions()
    found: list[list[str]] = []
    width = seen = text = 0
    for number, values in enumerate(sheet.iter_rows(values_only=True), start=1):
        if number > _XLSX_MAX_ROWS:
            raise IngestError(f"the worksheet has more than {_XLSX_MAX_ROWS:,} rows")
        seen += len(values)
        if seen > _XLSX_MAX_CELLS:
            raise IngestError(f"the worksheet has more than {_XLSX_MAX_CELLS:,} cells")
        cells = [_excel_text(value) for value in values]
        while cells and cells[-1] == "":
            cells.pop()
        if not cells:
            continue
        text += sum(map(len, cells))
        if text > max_bytes * _XLSX_TEXT:
            raise IngestError("the worksheet holds far more text than the size limit")
        found.append(cells)
        width = max(width, len(cells))
        if width * len(found) > _XLSX_MAX_CELLS:  # short rows are padded to the widest
            raise IngestError(f"the worksheet has more than {_XLSX_MAX_CELLS:,} cells")
    return found


def _read_xlsx(data: bytes, max_bytes: int) -> Table:
    """The first worksheet, with the header in its first non-empty row."""
    try:
        book = openpyxl.load_workbook(
            _unpacked(data, max_bytes * _XLSX_EXPANSION),
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        try:
            found = _sheet_rows(book.worksheets[0], max_bytes)
        finally:
            book.close()
    except IngestError:
        raise
    except Exception as error:  # openpyxl raises many types for a damaged file
        raise IngestError(f"the workbook cannot be read ({type(error).__name__})") from error
    if not found:
        raise IngestError("the first worksheet is empty")
    width = max(len(cells) for cells in found)
    padded = [cells + [""] * (width - len(cells)) for cells in found]
    columns = header_names(padded[0])
    return Table(columns, [dict(zip(columns, cells, strict=True)) for cells in padded[1:]])


def store_table(
    conn: sqlite3.Connection, project_id: str, table: Table, filename: str
) -> repo_datasets.Dataset:
    """Make ``table`` the project's newest dataset, in one transaction.

    ``filename`` is a label only; any folder part is dropped (DESIGN §15).
    """
    sha256 = table.sha256()
    with write(conn):
        if repo_projects.get(conn, project_id) is None:
            raise IngestError(f"there is no project with id {project_id}")
        dataset = repo_datasets.create_dataset(
            conn,
            project_id,
            Path(filename).name or "data",
            table.columns,
            len(table.rows),
            sha256,
        )
        repo_datasets.insert_rows(conn, dataset.id, table.rows)
    return dataset


def load_dataset(
    conn: sqlite3.Connection,
    project_id: str,
    source: str | os.PathLike[str] | bytes,
    *,
    filename: str | None = None,
    max_bytes: int = MAX_BYTES,
) -> repo_datasets.Dataset:
    """Read a file and make it the project's newest dataset."""
    if filename is None and not isinstance(source, bytes):
        filename = Path(source).name
    table = read_table(source, filename=filename, max_bytes=max_bytes)
    return store_table(conn, project_id, table, filename or "data.csv")
