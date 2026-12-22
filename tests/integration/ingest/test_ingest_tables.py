"""Reading files into datasets (T16). Synthetic data only."""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import openpyxl
import pytest

from odt.db import repo_datasets, repo_projects
from odt.ingest import IngestError, load_dataset, read_table


def test_values_are_strings_and_nothing_is_converted() -> None:
    table = read_table(b"id,a,b,c,d\n007,NA,nan,1.50,\n")
    assert table.columns == ("id", "a", "b", "c", "d")
    assert table.rows == [{"id": "007", "a": "NA", "b": "nan", "c": "1.50", "d": ""}]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ("﻿name\ncafé\n".encode(), "café"),
        ("name\ncafé €\n".encode("cp1252"), "café €"),
        (b"name\nx\x81y\n", "x\x81y"),  # undefined in cp1252: latin-1 reads it
    ],
    ids=["utf-8 with a BOM", "windows-1252", "latin-1"],
)
def test_the_encodings_of_v1_are_read(data: bytes, expected: str) -> None:
    table = read_table(data)
    assert table.columns == ("name",)
    assert table.rows == [{"name": expected}]


def test_line_breaks_inside_quotes_survive_and_blank_lines_do_not_count() -> None:
    table = read_table(b'a,b\r\n\r\n"one\r\ntwo","say ""hi"""\r\n\r\n')
    assert table.rows == [{"a": "one\r\ntwo", "b": 'say "hi"'}]


def test_empty_headers_are_named_and_short_and_trailing_lines_are_fitted() -> None:
    table = read_table(b"a,,c\n1\n1,2,3,,\n")
    assert table.columns == ("a", "Unnamed: 1", "c")
    assert table.rows == [
        {"a": "1", "Unnamed: 1": "", "c": ""},
        {"a": "1", "Unnamed: 1": "2", "c": "3"},
    ]


@pytest.mark.parametrize(
    ("data", "words"),
    [
        (b"a,b,a\n1,2,3\n", "more than once: 'a'"),
        (b"", "empty"),
        (b"\n\n", "empty"),
        (b'a,b\n1,"never closed\n', "check the quotes"),
        (b"a,b\n1,2,3\n", "line 2: 3 values"),
        (b"a\x00b\n", "NUL"),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", ".xls"),
        (b"PK\x03\x04not really a workbook", "workbook cannot be read"),
    ],
)
def test_unreadable_files_say_why(data: bytes, words: str) -> None:
    with pytest.raises(IngestError) as caught:
        read_table(data, filename="data.csv")
    assert words in str(caught.value)


def test_the_size_limit_and_a_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "big.csv"
    path.write_bytes(b"a\n" + b"x\n" * 100)
    with pytest.raises(IngestError, match="larger than 50 bytes"):
        read_table(path, max_bytes=50)
    with pytest.raises(IngestError, match="larger than"):
        read_table(path.read_bytes(), max_bytes=50)
    with pytest.raises(IngestError, match="no file"):
        read_table(tmp_path / "absent.csv")


def test_a_long_document_fits_in_one_value() -> None:
    assert len(read_table(b"a\n" + b"x" * 500_000 + b"\n").rows[0]["a"]) == 500_000


def test_tsv() -> None:
    table = read_table(b"a\tb\n1,5\ttwo words\n", filename="x.tsv")
    assert table.rows == [{"a": "1,5", "b": "two words"}]


def test_jsonl_values_become_strings_and_missing_keys_are_empty() -> None:
    data = b'{"a": 1, "b": null}\n\n{"a": true, "c": [1, {"d": "e"}], "b": 2.5}\n'
    table = read_table(data, filename="x.jsonl")
    assert table.columns == ("a", "b", "c")
    assert table.rows == [
        {"a": "1", "b": "", "c": ""},
        {"a": "true", "b": "2.5", "c": '[1,{"d":"e"}]'},
    ]


@pytest.mark.parametrize(
    ("data", "words"),
    [
        (b'{"a": 1}\n[1]\n', "line 2: each line must be a JSON object"),
        (b'{"a": NaN}\n', "line 1: not valid JSON"),
        (b"\n", "no records"),
        (b'{"a": "\\ud800"}\n', "surrogate"),
    ],
)
def test_bad_jsonl(data: bytes, words: str, conn: sqlite3.Connection) -> None:
    project = repo_projects.create(conn, "p")
    with pytest.raises(IngestError) as caught:
        load_dataset(conn, project.id, data, filename="x.jsonl")
    assert words in str(caught.value)


def _workbook(rows: list[list[object]]) -> bytes:
    book = openpyxl.Workbook()
    sheet = book.active
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


@pytest.mark.parametrize("name", ["x.xlsx", "x.csv"], ids=["xlsx", "xlsx named csv, as v1"])
def test_the_first_worksheet_is_read_as_strings(name: str) -> None:
    data = _workbook([["a", "b"], [1, 2.0], [None, None], ["x", None, "extra"]])
    table = read_table(data, filename=name)
    assert table.columns == ("a", "b", "Unnamed: 2")
    assert table.rows == [
        {"a": "1", "b": "2", "Unnamed: 2": ""},
        {"a": "x", "b": "", "Unnamed: 2": "extra"},
    ]


def test_load_dataset_stores_the_rows_under_a_label_without_folders(
    conn: sqlite3.Connection, tmp_path: Path
) -> None:
    project = repo_projects.create(conn, "p")
    path = tmp_path / "folder" / "data.csv"
    path.parent.mkdir()
    path.write_bytes(b"a,b\n1,2\n3,4\n")
    dataset = load_dataset(conn, project.id, path)
    assert (dataset.filename, dataset.columns, dataset.row_count) == ("data.csv", ("a", "b"), 2)
    assert repo_datasets.get_rows(conn, dataset.id) == [
        (0, {"a": "1", "b": "2"}),
        (1, {"a": "3", "b": "4"}),
    ]
    upload = load_dataset(conn, project.id, b"a,b\r\n1,2\r\n3,4\r\n", filename="../../up.csv")
    assert upload.filename == "up.csv"
    assert upload.sha256 == dataset.sha256, "the hash is of the content, not of the bytes"
    assert read_table(b"a,b\n1,2\n3,5\n").sha256() != dataset.sha256
    newest = repo_datasets.current_dataset(conn, project.id)
    assert newest is not None and newest.id == upload.id


def test_a_dataset_needs_its_project(conn: sqlite3.Connection) -> None:
    with pytest.raises(IngestError, match="no project"):
        load_dataset(conn, "nobody", b"a\n1\n")
