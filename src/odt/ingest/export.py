"""A run as a file (DESIGN §12): the input columns in their order, then per
output column its effective value, explanation and, when asked, provenance
(with ``name_flag`` when a cell of the column is flagged), then ``name_sources``
when a cell of it was answered with reference data.

An image column holds the name its image has in the zip, ``images/<name>.png``
(§22), and has no explanation.

The rows are those the run has cells for: every row of the dataset for a full
run, the sampled rows for a sample. A value that could run as a spreadsheet
formula is prefixed with ``'`` in CSV and XLSX when a model (or a reviewer)
produced it; input values are never changed. A plain number such as ``-3`` is
not a formula and stays as it is.
"""

from __future__ import annotations

import io
import json
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, replace

from openpyxl import Workbook
from openpyxl.cell import Cell, WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from odt.db import repo_cells, repo_datasets, repo_projects, repo_runs
from odt.domain.extra import is_image
from odt.ingest.csvio import write_csv
from odt.ingest.errors import IngestError
from odt.ingest.images import name_images

FORMATS = ("csv", "xlsx", "jsonl")

_MEDIA_TYPES = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "jsonl": "application/jsonl; charset=utf-8",
}

_CHUNK_ROWS = 1000
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
_PLAIN_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")

# Excel's own limits.
_XLSX_MAX_ROWS = 1_048_576
_XLSX_MAX_COLUMNS = 16_384
_XLSX_MAX_TEXT = 32_767


@dataclass(frozen=True)
class Export:
    """A finished export. ``filename`` is a suggestion that is safe as one.
    ``unfinished`` counts cells that are empty because the run has not reached
    them (pending, leased or cancelled)."""

    data: bytes
    filename: str
    media_type: str
    rows: int
    unfinished: int
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class _Output:
    value: str = ""
    explanation: str = ""
    machine: str = ""
    model: str = ""
    flag: str = ""
    status: str = ""  # "failed" or "blocked" when no edit gives the cell a value
    sources: str = ""  # the reference passages the model was shown (§23)


@dataclass(frozen=True)
class _Layout:
    header: list[str]
    #: how many leading columns are input columns, written unchanged
    inputs: int
    rows: list[list[str]]
    warnings: list[str]


def _output(cell: repo_cells.CellView) -> tuple[_Output, bool]:
    """One cell as exported, and whether the run has yet to reach it."""
    edited = cell.review is not None and cell.review.action == "edit"
    status = ""
    if not edited:
        if cell.status == "failed":
            status = "failed"
        elif cell.blocked:
            status = "blocked"
    unfinished = (
        not edited and not status and cell.status in ("pending", "leased", "cancelled")
    )
    done = cell.status == "done"
    return (
        _Output(
            value=cell.effective_value or "",
            explanation=(cell.explanation or "") if done else "",
            machine=(cell.machine or "") if done else "",
            model=(cell.model or "") if done else "",
            flag=(cell.flag or "") if done else "",
            status=status,
        ),
        unfinished,
    )


def _guard(text: str) -> str:
    if text.startswith(_FORMULA_STARTS) and not _PLAIN_NUMBER.fullmatch(text):
        return "'" + text
    return text


def _unique(name: str, used: set[str], warnings: list[str]) -> str:
    """``name``, or ``name_2`` … when a column already has it."""
    candidate, number = name, 1
    while candidate in used:
        number += 1
        candidate = f"{name}_{number}"
    if candidate != name:
        warnings.append(f"two columns are called {name!r}; one is written as {candidate!r}")
    used.add(candidate)
    return candidate


def _collect(
    conn: sqlite3.Connection, run: repo_runs.Run, provenance: bool, guard: bool
) -> tuple[_Layout, int]:
    dataset = repo_datasets.get_dataset(conn, run.dataset_id)
    if dataset is None:  # pragma: no cover — a foreign key holds it
        raise IngestError("the run's data is gone")
    columns = run.snapshot.columns
    pictured = {column_id for column_id, _, spec in columns if is_image(spec)}
    pictures = {  # the path a cell holds is written as the name its file gets
        (image.row_idx, image.column_id): image.name
        for image in name_images(conn, run)
        if image.shown
    }
    found: list[tuple[list[str], dict[str, _Output]]] = []
    unfinished = 0
    offset = 0
    while True:
        rows = repo_datasets.get_rows(conn, dataset.id, offset, _CHUNK_ROWS)
        if not rows:
            break
        by_row: dict[int, dict[str, _Output]] = {}
        sources = repo_cells.sources_by_row_range(conn, run.id, rows[0][0], rows[-1][0])
        for view in repo_cells.cells_by_row_range(conn, run.id, rows[0][0], rows[-1][0]):
            output, waiting = _output(view)
            name = pictures.get((view.row_idx, view.column_id))
            if name is not None:
                output = replace(output, value=name)
            found_in = sources.get((view.row_idx, view.column_id))
            if found_in and view.status == "done":
                output = replace(output, sources="; ".join(found_in))
            unfinished += waiting
            by_row.setdefault(view.row_idx, {})[view.column_id] = output
        for idx, data in rows:
            if idx in by_row:
                found.append(([data.get(name, "") for name in dataset.columns], by_row[idx]))
        offset = rows[-1][0] + 1

    warnings: list[str] = []
    used = set(dataset.columns)
    header = list(dataset.columns)
    fields: list[tuple[str, str]] = []  # (column_id, _Output attribute)
    empty = _Output()
    for column_id, _version_id, spec in columns:
        wanted = [(spec.name, "value")]
        if spec.explain and column_id not in pictured:
            wanted.append((f"{spec.name}_exp", "explanation"))
        if provenance:
            wanted.append((f"{spec.name}_machine", "machine"))
            wanted.append((f"{spec.name}_model", "model"))
            if any(cells.get(column_id, empty).flag for _inputs, cells in found):
                wanted.append((f"{spec.name}_flag", "flag"))
        if any(cells.get(column_id, empty).sources for _inputs, cells in found):
            wanted.append((f"{spec.name}_sources", "sources"))
        if any(cells.get(column_id, empty).status for _inputs, cells in found):
            wanted.append((f"{spec.name}_status", "status"))
        for name, attribute in wanted:
            title = _unique(name, used, warnings)
            header.append(_guard(title) if guard else title)
            fields.append((column_id, attribute))

    table: list[list[str]] = []
    for inputs, cells in found:
        values = [getattr(cells.get(column_id, empty), attribute) for column_id, attribute in fields]
        if guard:
            values = [_guard(value) for value in values]
        table.append(inputs + values)
    return _Layout(header, len(dataset.columns), table, warnings), unfinished


def _xlsx(layout: _Layout) -> tuple[bytes, list[str]]:
    if len(layout.rows) + 1 > _XLSX_MAX_ROWS or len(layout.header) > _XLSX_MAX_COLUMNS:
        raise IngestError("the run is too big for a worksheet; export it as CSV or JSONL")
    book = Workbook(write_only=True)
    sheet = book.create_sheet("results")
    cut = cleaned = 0

    def cell(text: str) -> Cell | None:
        nonlocal cut, cleaned
        if not text:
            return None
        plain = ILLEGAL_CHARACTERS_RE.sub("", text)
        cleaned += plain != text
        cut += len(plain) > _XLSX_MAX_TEXT
        out = WriteOnlyCell(sheet, value=plain[:_XLSX_MAX_TEXT])
        out.data_type = "s"  # always text: openpyxl reads "=…" as a formula
        return out

    lines: Sequence[list[str]] = [layout.header, *layout.rows]
    for line in lines:
        sheet.append([cell(text) for text in line])
    buffer = io.BytesIO()
    book.save(buffer)
    warnings = []
    if cut:
        warnings.append(
            f"{cut} values were longer than a worksheet cell holds and were cut; CSV keeps them"
        )
    if cleaned:
        warnings.append(f"control characters a worksheet cannot hold were dropped from {cleaned}")
    return buffer.getvalue(), warnings


def export_run(
    conn: sqlite3.Connection, run_id: str, *, fmt: str = "csv", provenance: bool = False
) -> Export:
    """Render run ``run_id`` as ``fmt`` (one of :data:`FORMATS`).

    Reads only. The caller writes ``Export.data`` where it wants it.
    """
    if fmt not in FORMATS:
        raise IngestError(f"unknown export format {fmt!r}; use one of {', '.join(FORMATS)}")
    run = repo_runs.get_run(conn, run_id)
    if run is None:
        raise IngestError(f"there is no run with id {run_id}")
    project = repo_projects.get(conn, run.project_id)
    layout, unfinished = _collect(conn, run, provenance, guard=fmt != "jsonl")
    warnings = list(layout.warnings)
    if fmt == "csv":
        data = write_csv(layout.header, layout.rows)
    elif fmt == "jsonl":
        data = "".join(
            json.dumps(dict(zip(layout.header, line, strict=True)), ensure_ascii=False) + "\n"
            for line in layout.rows
        ).encode("utf-8")
    else:
        data, more = _xlsx(layout)
        warnings += more
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", project.name if project else "").strip("-.")
    return Export(
        data=data,
        filename=f"{stem[:80] or 'run'}-run{run.number}.{fmt}",
        media_type=_MEDIA_TYPES[fmt],
        rows=len(layout.rows),
        unfinished=unfinished,
        warnings=tuple(warnings),
    )
