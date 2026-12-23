"""An uploaded workbook or config file is not trusted (T46). Synthetic data only."""

from __future__ import annotations

import io
import sqlite3
import struct
import time
import zipfile
import zlib
from collections.abc import Callable

import openpyxl
import pytest

from odt.db import repo_projects
from odt.ingest import IngestError, export_run, load_dataset, parse_config, read_table, tables

SHEET = "xl/worksheets/sheet1.xml"


def workbook(rows: list[list[object]]) -> bytes:
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def rewritten(data: bytes, change: Callable[[str], str]) -> bytes:
    """The workbook with its first sheet's XML changed."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as source, zipfile.ZipFile(out, "w") as target:
        for part in source.infolist():
            content = source.read(part)
            if part.filename == SHEET:
                changed = change(content.decode())
                assert changed != content.decode()
                content = changed.encode()
            target.writestr(part.filename, content)
    return out.getvalue()


def test_a_sheet_that_claims_to_be_smaller_than_it_is_is_read_whole() -> None:
    data = rewritten(
        workbook([["a", "b"], [1, 2], [3, 4]]),
        lambda xml: xml.replace('<dimension ref="A1:B3"', '<dimension ref="A1"'),
    )
    assert read_table(data, filename="x.xlsx").rows == [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}]


def test_a_workbook_that_unpacks_to_far_more_than_the_limit_is_refused() -> None:
    data = workbook([["a"], *[[str(i) * 30_000] for i in range(10)]])  # 300 KB of text
    assert len(data) < 10_000
    with pytest.raises(IngestError, match="unpacks to far more"):
        read_table(data, filename="x.xlsx", max_bytes=10_000)


def test_a_part_that_lies_about_its_size_expands_no_further_than_it_says() -> None:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("part.xml", b"a" * 3_000_000)
    data = bytearray(packed.getvalue())
    crc = zlib.crc32(b"a" * 10)
    # the local header and the central directory: crc, then the unpacked size
    for signature, at_crc, at_size in ((b"PK\x03\x04", 14, 22), (b"PK\x01\x02", 16, 24)):
        start = data.index(signature)
        struct.pack_into("<I", data, start + at_crc, crc)
        struct.pack_into("<I", data, start + at_size, 10)
    with zipfile.ZipFile(tables._unpacked(bytes(data), 1_000_000)) as copy:
        assert [(p.file_size, p.compress_type) for p in copy.infolist()] == [(10, 0)]


def test_a_row_number_past_excels_last_is_refused_at_once() -> None:
    data = rewritten(
        workbook([["a"], ["x"]]),
        lambda xml: xml.replace('<row r="2"', '<row r="999999999999"').replace(
            'r="A2"', 'r="A999999999999"'
        ),
    )
    started = time.monotonic()
    with pytest.raises(IngestError, match="more than 1,048,576 rows"):
        read_table(data, filename="x.xlsx")
    assert time.monotonic() - started < 30


@pytest.mark.parametrize(
    "rows",
    [
        # one far cell makes every row as wide
        [["a"], ["x"], [*[None] * 49, "far"], *[["x"]] * 10],
        # empty cells that are only formatted still have to be read
        [["a"], *[[*[None] * 60, ""]] * 3],
    ],
    ids=["padded", "read"],
)
def test_a_sheet_of_too_many_cells_is_refused(
    rows: list[list[object]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tables, "_XLSX_MAX_CELLS", 100)
    with pytest.raises(IngestError, match="more than 100 cells"):
        read_table(workbook(rows), filename="x.xlsx")


def test_one_text_used_in_many_cells_counts_each_time() -> None:
    data = workbook([["a", "b", "c", "d"], *[["y" * 1_000] * 4] * 20])
    with pytest.raises(IngestError, match="far more text"):
        read_table(data, filename="x.xlsx", max_bytes=15_000)


def test_a_config_file_is_read_as_the_v1_import_reads_one() -> None:
    data = (
        b"OutputColumn,PromptTemplate,SendContext,ConditionField,ImageParams\n"
        b"a,Say a.,1.0,x,\n"
        b"a,Say a again.,,,\n"
        b'pic,Draw {x}.,,,"{""model"": ""m""}"\n'
        b"skipped,,,,\n"
    )
    specs, warnings = parse_config(data)
    assert [(s.name, s.prompt, s.explain) for s in specs] == [
        ("a", "Say a again.", True),
        ("pic", "Draw {x}.", False),
    ]
    assert warnings == ["output column 'a' is defined twice; the last one is kept"]


@pytest.mark.parametrize("data", [b"", b"\n", b'""\n', b"a\x00b", b"PK\x03\x04broken"])
def test_a_config_file_that_cannot_be_read_is_an_ingest_error(data: bytes) -> None:
    with pytest.raises(IngestError):
        parse_config(data)


def test_a_formula_from_an_uploaded_workbook_stays_input_and_answers_are_guarded(
    conn: sqlite3.Connection,
) -> None:
    """Export still guards what a model or a person produced."""
    from odt.contracts import ColumnSpec
    from odt.db import repo_columns, repo_reviews
    from odt.engine import create_run

    project = repo_projects.create(conn, "p")
    load_dataset(conn, project.id, workbook([["a"], ["plain"]]), filename="x.xlsx")
    repo_columns.create_column(conn, project.id, "out", 0, ColumnSpec(name="out", prompt="Say."))
    run_id = create_run(conn, project.id, models=["m"]).run_id
    cell_id = conn.execute("SELECT id FROM cells").fetchone()[0]
    repo_reviews.add_review(conn, cell_id, "edit", "=HYPERLINK(1)")
    exported = export_run(conn, run_id).data.decode()
    assert "'=HYPERLINK(1)" in exported
