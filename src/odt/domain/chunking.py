"""Reference files as passages, and the block a call shows them in (DESIGN §23).

The chunking is v1's (``chunk_structured_csv``, ``_window_chunks``,
``extract_pdf_chunks``): a CSV is one passage per row, ``name: value`` lines;
prose is cut into windows of :data:`CHUNK_SIZE` characters that overlap by
:data:`CHUNK_OVERLAP`, a PDF page by page. Each passage keeps the label v1 gave
it, which is what the model, the inspector and the export name it by.

Pure: text goes in, passages come out. ``odt.ingest.reference`` reads files.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from odt.contracts import ColumnSpec
from odt.domain.extra import ExtraError, Retrieval, is_image, retrieval_of

CHUNK_SIZE = 800
CHUNK_OVERLAP = 100
#: The most passages of one project (§23).
MAX_CHUNKS = 20_000
#: The largest reference file (§23).
MAX_FILE_BYTES = 50 * 1024 * 1024
SUFFIXES = (".csv", ".pdf", ".txt", ".md")


@dataclass(frozen=True)
class Chunk:
    source: str
    """Where it is from, for a person: ``codes.csv — row 4``."""
    text: str


def _clean(text: str) -> str:
    """What the database and a request can hold: no NUL, no half characters."""
    return text.encode("utf-8", "replace").decode("utf-8").replace("\x00", "")


def _one_line(text: str) -> str:
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ")


def row_chunks(
    label: str, columns: Sequence[str], rows: Sequence[Mapping[str, str]]
) -> list[Chunk]:
    """One passage per CSV row; rows count from 0, as v1 labelled them. A line
    break inside a value becomes a space, so that each line is one column."""
    return [
        Chunk(
            f"{label} — row {number}",
            _clean(
                "\n".join(f"{_one_line(name)}: {_one_line(row.get(name, ''))}" for name in columns)
            ),
        )
        for number, row in enumerate(rows)
    ]


def value_in(passage: str, column: str) -> str | None:
    """The value of ``column`` in a CSV passage, None when it has no such
    column."""
    start = f"{_one_line(column)}: "
    for line in passage.split("\n"):
        if line.startswith(start):
            return line[len(start) :].strip()
    return None


def options_in(passages: Iterable[str], column: str) -> tuple[str, ...]:
    """The answers a column with ``options_from`` may give after these passages:
    the values of that column, each once, in the order found (§23)."""
    values = (value_in(passage, column) for passage in passages)
    return tuple(dict.fromkeys(value for value in values if value))


def window_chunks(text: str, label: str, *, page_suffix: str = "") -> list[Chunk]:
    """Overlapping windows of a text whose runs of white space are one space."""
    text = re.sub(r"\s+", " ", _clean(text)).strip()
    pieces: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        piece = text[start:end].strip()
        if piece:
            pieces.append(piece)
        if end == len(text):
            break
        start = end - CHUNK_OVERLAP
    base = f"{label}{page_suffix}"
    if len(pieces) == 1:
        return [Chunk(base, pieces[0])]
    return [
        Chunk(f"{base} — chunk {number}/{len(pieces)}", piece)
        for number, piece in enumerate(pieces, start=1)
    ]


def page_chunks(label: str, pages: Iterable[str], *, limit: int = MAX_CHUNKS) -> list[Chunk]:
    """The windows of each page of a PDF, pages counting from 1. Stops reading
    pages once there are more than ``limit`` passages: the file is refused."""
    chunks: list[Chunk] = []
    for number, text in enumerate(pages, start=1):
        chunks += window_chunks(text, label, page_suffix=f" p.{number}")
        if len(chunks) > limit:
            break
    return chunks


# --- the lookup of a column ---------------------------------------------------


def lookup_of(spec: ColumnSpec) -> Retrieval | None:
    """What a column looks up, None for one that looks nothing up. An image
    column never does (v1 did not). Raises
    :class:`~odt.domain.extra.ExtraError`."""
    return None if is_image(spec) else retrieval_of(spec)


def options_source(spec: ColumnSpec) -> str | None:
    """The reference column a column takes its options from (§23)."""
    try:
        wanted = lookup_of(spec)
    except ExtraError:
        return None
    return None if wanted is None else wanted.options_from


def query_text(context: Mapping[str, str]) -> str:
    """The values of the cell's context joined by spaces (§23)."""
    return " ".join(context.values())


def reference_block(passages: Sequence[tuple[str, str]]) -> str:
    """The block just before ``Task:``, from ``(source, text)`` pairs."""
    lines = [f"  [{number}] ({source}) {text}" for number, (source, text) in enumerate(passages, 1)]
    return "\n".join(["Reference data:", *lines])


def pending_block(top_k: int) -> str:
    """Stands for the block where a prompt is shown before anything was looked up."""
    what = "closest passage" if top_k == 1 else f"{top_k} closest passages"
    verb = "goes" if top_k == 1 else "go"
    return (
        f"Reference data:\n  (the {what} of the reference files {verb} here when the cell is sent)"
    )


def block_reserve(lengths: Sequence[int]) -> int:
    """The most characters a block of passages this long can take."""
    return len(reference_block([])) + sum(length + len("\n  [100] () ") for length in lengths)
