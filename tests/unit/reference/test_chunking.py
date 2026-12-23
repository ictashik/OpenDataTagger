"""DESIGN §23: how a reference file becomes passages. The cases are v1's
(``tagger_app/test_retrieval.py``), with synthetic text."""

from __future__ import annotations

import io

import pytest

from odt.contracts import ColumnSpec
from odt.domain.chunking import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    block_reserve,
    lookup_of,
    options_in,
    pending_block,
    query_text,
    reference_block,
    value_in,
    window_chunks,
)
from odt.ingest import IngestError
from odt.ingest.reference import label_of, read_chunks


def minimal_pdf(pages: list[str]) -> bytes:
    """v1's hand-made PDF: enough for pypdf to read each page's text."""
    page_ids = list(range(3, 3 + len(pages)))
    content_ids = list(range(3 + len(pages), 3 + 2 * len(pages)))
    font_id = 3 + 2 * len(pages)
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode(),
        font_id: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for page_id, content_id, text in zip(page_ids, content_ids, pages, strict=True):
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 {font_id} 0 R >> >>"
            f" /MediaBox [0 0 612 792] /Contents {content_id} 0 R >>"
        ).encode()
        stream = f"BT /F1 18 Tf 72 700 Td ({text}) Tj ET".encode()
        head = f"<< /Length {len(stream)} >>\nstream\n".encode()
        objects[content_id] = head + stream + b"\nendstream"

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = {}
    for number in sorted(objects):
        offsets[number] = out.tell()
        out.write(f"{number} 0 obj\n".encode() + objects[number] + b"\nendobj\n")
    xref = out.tell()
    size = max(offsets) + 1
    out.write(f"xref\n0 {size}\n".encode() + b"0000000000 65535 f \n")
    for number in range(1, size):
        out.write(f"{offsets[number]:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return out.getvalue()


def test_a_csv_is_one_passage_per_row() -> None:
    chunks = read_chunks("ref.csv", b"Food,Calories\nApple,52\nBanana,89\n")

    assert [chunk.source for chunk in chunks] == ["ref.csv \u2014 row 0", "ref.csv \u2014 row 1"]
    assert chunks[0].text == "Food: Apple\nCalories: 52"


def test_a_missing_value_is_empty() -> None:
    [chunk] = read_chunks("ref.csv", b"Food,Calories\nApple,\n")

    assert chunk.text == "Food: Apple\nCalories: "


def test_long_prose_is_cut_into_windows_that_overlap() -> None:
    text = " ".join(f"word{i:04d}" for i in range(400))

    chunks = read_chunks("doc.txt", text.encode())

    total = len(chunks)
    assert total > 1
    assert all(len(chunk.text) <= CHUNK_SIZE for chunk in chunks)
    assert [c.source for c in chunks] == [
        f"doc.txt \u2014 chunk {i}/{total}" for i in range(1, total + 1)
    ]
    tail = chunks[0].text[-(CHUNK_OVERLAP // 2) :]
    assert tail in chunks[1].text


def test_short_prose_is_one_passage_under_the_file_name() -> None:
    [chunk] = read_chunks("short.md", b"# Title\n\nA   short\tnote.\n")

    assert (chunk.source, chunk.text) == ("short.md", "# Title A short note.")


def test_nothing_is_no_passage() -> None:
    assert window_chunks("   \n ", "empty.txt") == []
    for name, data in (("empty.txt", b""), ("head.csv", b"a,b\n"), ("blank.pdf", minimal_pdf([""]))):
        with pytest.raises(IngestError, match="no text|header|empty"):
            read_chunks(name, data)


def test_a_pdf_is_read_page_by_page() -> None:
    chunks = read_chunks("guide.pdf", minimal_pdf(["first page", "second page"]))

    assert [(c.source, c.text) for c in chunks] == [
        ("guide.pdf p.1", "first page"),
        ("guide.pdf p.2", "second page"),
    ]


def test_the_suffix_decides_how_a_file_is_read() -> None:
    assert read_chunks("A.CSV", b"a\n1\n")[0].text == "a: 1"
    assert read_chunks("a.md", b"a\n1\n")[0].text == "a 1"
    with pytest.raises(IngestError, match="one of .csv, .pdf, .txt, .md"):
        read_chunks("a.docx", b"a")
    with pytest.raises(IngestError, match="could not be read as a PDF"):
        read_chunks("a.pdf", b"not a pdf")


def test_the_limits_of_a_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("odt.ingest.reference.MAX_CHUNKS", 3)
    assert len(read_chunks("a.csv", b"a\n1\n2\n3\n")) == 3
    with pytest.raises(IngestError, match="more than 3 passages"):
        read_chunks("a.csv", b"a\n1\n2\n3\n4\n")
    monkeypatch.setattr("odt.ingest.reference.MAX_FILE_BYTES", 4)
    with pytest.raises(IngestError, match="larger than"):
        read_chunks("a.txt", b"12345")


def test_a_file_is_known_by_its_last_part() -> None:
    assert label_of("../../folder\\codes\x00.csv") == "codes.csv"
    assert label_of("x" * 300 + ".pdf").endswith(".pdf") and len(label_of("x" * 300 + ".pdf")) == 200
    assert label_of("///") == "reference"


def test_the_block_numbers_the_passages() -> None:
    block = reference_block([("a.csv \u2014 row 0", "Food: Apple"), ("notes.txt", "a note")])

    assert block == "Reference data:\n  [1] (a.csv \u2014 row 0) Food: Apple\n  [2] (notes.txt) a note"
    assert len(block) <= block_reserve([len("a.csv \u2014 row 0Food: Apple"), len("notes.txta note")])
    assert "the closest passage of" in pending_block(1)
    assert "the 3 closest passages of" in pending_block(3)


def test_the_query_is_the_context_of_the_cell() -> None:
    assert query_text({"note": "fracture", "tag": "x"}) == "fracture x"


def test_which_columns_look_things_up() -> None:
    def spec(**extra: object) -> ColumnSpec:
        return ColumnSpec(name="code", prompt="p", extra=extra)

    assert lookup_of(spec()) is None
    assert lookup_of(spec(retrieval={})).top_k == 3  # type: ignore[union-attr]
    old = spec(RetrievalConfig='{"enabled": true, "top_k": 5}')  # as v1 wrote it
    assert lookup_of(old).top_k == 5  # type: ignore[union-attr]
    assert lookup_of(spec(retrieval={"top_k": 2}, image={"model": "m"})) is None


def test_each_line_of_a_row_is_one_column() -> None:
    [chunk] = read_chunks("a.csv", b'term,code\n"two\nlines",S52\n')

    assert chunk.text == "term: two lines\ncode: S52"
    assert value_in(chunk.text, "code") == "S52"
    assert value_in(chunk.text, "lines") is None


def test_options_are_the_values_found_each_once() -> None:
    passages = ["code: S52", "term: x\ncode: E11", "code: S52", "code: ", "other: 1"]

    assert options_in(passages, "code") == ("S52", "E11")
