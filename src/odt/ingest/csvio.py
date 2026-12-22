"""Text files: decoding, and CSV or TSV to and from rows of strings.

Values are read as strings and never converted (DESIGN §7: empty stays empty,
never ``nan``). The encodings tried are those of v1 ``read_csv_safe``: UTF-8
(with or without a byte-order mark), then Windows-1252, then Latin-1. Blank
lines are skipped and an empty header becomes ``Unnamed: <n>``, as v1 did with
pandas.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence

from odt.ingest.errors import IngestError

_ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")

# Python's default field limit (128 KiB) is smaller than one long document.
csv.field_size_limit(2**31 - 1)


def decode_text(data: bytes) -> str:
    """The text of an uploaded file, in the first encoding that reads it."""
    if b"\x00" in data:
        raise IngestError(
            "this is not a text file (it holds NUL bytes); save it as CSV in UTF-8"
        )
    for encoding in _ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise IngestError("the text encoding was not recognised; save the file as UTF-8")


def header_names(cells: Sequence[str]) -> tuple[str, ...]:
    """Column names from a header row; duplicates are an error."""
    names = tuple(cell if cell != "" else f"Unnamed: {i}" for i, cell in enumerate(cells))
    seen: set[str] = set()
    twice: list[str] = []
    for name in names:
        if name in seen and name not in twice:
            twice.append(name)
        seen.add(name)
    if twice:
        listed = ", ".join(repr(name) for name in twice)
        raise IngestError(f"the header names these columns more than once: {listed}")
    return names


def parse_delimited(
    text: str, delimiter: str = ","
) -> tuple[tuple[str, ...], list[dict[str, str]]]:
    """``(columns, rows)`` of a CSV (or, with a tab, TSV) text.

    A short line is padded with empty values. A long line is an error unless
    what is left over is empty (spreadsheets add trailing commas).
    """
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    columns: tuple[str, ...] = ()
    rows: list[dict[str, str]] = []
    try:
        for cells in reader:
            if not cells:  # a blank line
                continue
            if not columns:
                columns = header_names(cells)
                continue
            width = len(columns)
            if len(cells) > width and any(cells[width:]):
                raise IngestError(
                    f"line {reader.line_num}: {len(cells)} values, but the header has {width}"
                )
            values = cells[:width] + [""] * (width - len(cells))
            rows.append(dict(zip(columns, values, strict=True)))
    except csv.Error as error:
        raise IngestError(f"line {reader.line_num}: {error} (check the quotes)") from error
    if not columns:
        raise IngestError("the file is empty: there is no header line")
    return columns, rows


def write_csv(header: Sequence[str], rows: Iterable[Sequence[str]]) -> bytes:
    """A CSV file as UTF-8 bytes (RFC 4180 line ends, so that a value holding a
    line break of either kind is always quoted)."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")
