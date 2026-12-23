"""Exporting runs (T16, DESIGN §12). Synthetic data only."""

from __future__ import annotations

import io
import json
import sqlite3

import openpyxl
import pytest

from odt.contracts import ColumnSpec, Condition, RunSnapshot
from odt.db import repo_cells, repo_columns, repo_projects, repo_reviews, repo_runs
from odt.ingest import IngestError, export_run, load_dataset, read_table

SOURCE = (
    "code,note\r\n"
    '007,"=SUM(A1:A9)"\r\n'
    '008,"two\nlines, with ""quotes"""\r\n'
    "009,-4\r\n"
    "010,naïve ünïcode\r\n"
).encode()

SPECS = (
    ColumnSpec(name="mood", prompt="Mood of {note}?"),
    ColumnSpec(
        name="score",
        prompt="Score it.",
        explain=False,
        condition=Condition(field="mood", op="!=", value="bad", default="N/A"),
    ),
)


def _run(
    conn: sqlite3.Connection,
    source: bytes = SOURCE,
    specs: tuple[ColumnSpec, ...] = SPECS,
    rows: tuple[int, ...] | None = None,
) -> tuple[str, dict[tuple[int, str], int]]:
    """A run with every cell pending: (run id, {(row, column name): cell id})."""
    project = repo_projects.create(conn, "Synthetic: moods!")
    dataset = load_dataset(conn, project.id, source, filename="data.csv")
    versions = [
        repo_columns.create_column(conn, project.id, spec.name, position, spec)
        for position, spec in enumerate(specs)
    ]
    snapshot = RunSnapshot(
        columns=tuple((v.column_id, v.id, v.spec) for v in versions),
        context_columns=None,
        models=("synthetic",),
        machine_ids=("m1",),
    )
    run = repo_runs.create_run(conn, project.id, dataset.id, 1, snapshot, status="running")
    wanted = range(dataset.row_count) if rows is None else rows
    repo_cells.materialise(
        conn, run.id, [(row, v.column_id, v.id) for row in wanted for v in versions]
    )
    names = {v.column_id: v.spec.name for v in versions}
    ids = {
        (view.row_idx, names[view.column_id]): view.id
        for view in repo_cells.cells_by_row_range(conn, run.id, 0, dataset.row_count)
    }
    return run.id, ids


def _done(
    conn: sqlite3.Connection, run_id: str, cell_id: int, value: str, explanation: str | None = None
) -> None:
    assert repo_cells.lease(conn, run_id, cell_id, lease_seconds=60) is not None
    assert repo_cells.complete_cell(
        conn,
        cell_id,
        value=value,
        explanation=explanation,
        machine_id="m1",
        machine_name="box",
        served_model="synthetic",
        prompt_tokens=5,
        completion_tokens=1,
        elapsed_ms=12,
    )


def _failed(conn: sqlite3.Connection, run_id: str, cell_id: int) -> None:
    assert repo_cells.lease(conn, run_id, cell_id, lease_seconds=60) is not None
    assert repo_cells.fail_cell(conn, cell_id, error="bad reply")


def _fill(conn: sqlite3.Connection) -> str:
    """Row 0: formula-looking answers. Row 1: a failure that blocks its
    dependent. Row 2: a skip and a negative number. Row 3: reviewed."""
    run_id, cells = _run(conn)
    _done(conn, run_id, cells[0, "mood"], "@cmd", "=why")
    _done(conn, run_id, cells[0, "score"], "+1+1")
    _failed(conn, run_id, cells[1, "mood"])
    _done(conn, run_id, cells[2, "mood"], "bad", "-because")
    repo_cells.mark_skipped(conn, cells[2, "score"], value="-3.5")
    _done(conn, run_id, cells[3, "mood"], "good", "fine")
    repo_reviews.add_review(conn, cells[3, "mood"], "edit", "=fixed")
    _done(conn, run_id, cells[3, "score"], "9")
    repo_reviews.add_review(conn, cells[3, "score"], "reject")
    return run_id


def test_round_trip_keeps_input_columns_byte_equal(conn: sqlite3.Connection) -> None:
    export = export_run(conn, _fill(conn))
    original, back = read_table(SOURCE), read_table(export.data)
    assert back.columns[:2] == original.columns
    for before, after in zip(original.rows, back.rows, strict=True):
        for name in original.columns:
            assert after[name].encode() == before[name].encode()


def test_i1_a_failure_is_exported_as_empty_with_its_status(conn: sqlite3.Connection) -> None:
    export = export_run(conn, _fill(conn))
    table = read_table(export.data)
    assert table.columns == (
        "code",
        "note",
        "mood",
        "mood_exp",
        "mood_status",
        "score",
        "score_status",
    )
    failed = table.rows[1]
    assert (failed["mood"], failed["mood_status"]) == ("", "failed")
    assert (failed["score"], failed["score_status"]) == ("", "blocked")
    assert "bad reply" not in export.data.decode()
    assert [row["mood_status"] for row in table.rows] == ["", "failed", "", ""]
    assert export.unfinished == 0
    assert export.rows == 4
    assert export.filename == "Synthetic-moods-run1.csv"


def test_formulas_in_outputs_are_guarded_and_inputs_and_numbers_are_not(
    conn: sqlite3.Connection,
) -> None:
    rows = read_table(export_run(conn, _fill(conn)).data).rows
    assert rows[0]["note"] == "=SUM(A1:A9)"
    assert (rows[0]["mood"], rows[0]["mood_exp"], rows[0]["score"]) == ("'@cmd", "'=why", "'+1+1")
    assert rows[2]["mood_exp"] == "'-because"
    assert rows[2]["score"] == "-3.5", "a plain number is not a formula"
    assert rows[3]["mood"] == "'=fixed", "the effective value is the edit"
    assert rows[3]["score"] == "", "a rejected value is empty"


def test_xlsx_stores_text_and_guards_outputs(conn: sqlite3.Connection) -> None:
    export = export_run(conn, _fill(conn), fmt="xlsx")
    sheet = openpyxl.load_workbook(io.BytesIO(export.data))["results"]
    header = [cell.value for cell in sheet[1]]
    first = dict(zip(header, sheet[2], strict=True))
    assert first["note"].value == "=SUM(A1:A9)"
    assert first["note"].data_type == "s", "an input that looks like a formula stays text"
    assert first["code"].value == "007"
    assert first["mood"].value == "'@cmd"
    assert all(cell.data_type != "f" for row in sheet.iter_rows() for cell in row)
    assert export.warnings == ()


def test_xlsx_says_what_it_could_not_keep(conn: sqlite3.Connection) -> None:
    run_id, cells = _run(conn, specs=SPECS[:1], rows=(0,))
    _done(conn, run_id, cells[0, "mood"], "a\x07" + "b" * 40_000)
    export = export_run(conn, run_id, fmt="xlsx")
    assert len(export.warnings) == 2
    sheet = openpyxl.load_workbook(io.BytesIO(export.data))["results"]
    assert len(sheet["C2"].value) == 32_767


def test_jsonl_is_one_object_per_row_and_not_guarded(conn: sqlite3.Connection) -> None:
    export = export_run(conn, _fill(conn), fmt="jsonl", provenance=True)
    lines = [json.loads(line) for line in export.data.decode().splitlines()]
    assert len(lines) == 4
    assert lines[0]["mood"] == "@cmd"
    assert lines[0]["mood_machine"] == "box"
    assert lines[0]["score_model"] == "synthetic"
    assert lines[1]["mood_machine"] == ""


def test_provenance_columns_follow_each_output(conn: sqlite3.Connection) -> None:
    table = read_table(export_run(conn, _fill(conn), provenance=True).data)
    assert table.columns[2:] == (
        "mood",
        "mood_exp",
        "mood_machine",
        "mood_model",
        "mood_status",
        "score",
        "score_machine",
        "score_model",
        "score_status",
    )


def test_no_status_column_and_unfinished_cells_are_counted(conn: sqlite3.Connection) -> None:
    run_id, cells = _run(conn)
    _done(conn, run_id, cells[0, "mood"], "good")
    repo_runs.stop_run(conn, run_id)
    export = export_run(conn, run_id)
    table = read_table(export.data)
    assert table.columns == ("code", "note", "mood", "mood_exp", "score")
    assert export.unfinished == 7


def test_a_sample_run_exports_the_rows_it_has(conn: sqlite3.Connection) -> None:
    run_id, _cells = _run(conn, rows=(1, 3))
    table = read_table(export_run(conn, run_id).data)
    assert [row["code"] for row in table.rows] == ["008", "010"]


def test_long_runs_are_read_in_pieces(conn: sqlite3.Connection) -> None:
    source = b"n\n" + b"".join(b"%d\n" % n for n in range(2500))
    run_id, cells = _run(conn, source, SPECS[:1])
    _done(conn, run_id, cells[2499, "mood"], "last")
    export = export_run(conn, run_id)
    rows = read_table(export.data).rows
    assert len(rows) == 2500 and rows[-1] == {"n": "2499", "mood": "last", "mood_exp": ""}


def test_columns_with_the_same_name_do_not_hide_each_other(conn: sqlite3.Connection) -> None:
    run_id, cells = _run(conn, b"mood\nold\n", SPECS[:1])
    _done(conn, run_id, cells[0, "mood"], "new")
    export = export_run(conn, run_id, fmt="jsonl")
    assert json.loads(export.data) == {"mood": "old", "mood_2": "new", "mood_exp": ""}
    assert "mood_2" in export.warnings[0]


def test_an_unknown_run_or_format_is_refused(conn: sqlite3.Connection) -> None:
    with pytest.raises(IngestError, match="no run"):
        export_run(conn, "nothing")
    with pytest.raises(IngestError, match="csv, xlsx, jsonl"):
        export_run(conn, "nothing", fmt="parquet")


def test_the_sources_a_model_saw_are_exported(conn: sqlite3.Connection) -> None:
    """§12, §23: ``name_sources`` for a column whose cells used reference data."""
    run_id, cells = _run(conn)
    _done(conn, run_id, cells[0, "mood"], "good")
    repo_cells.set_sources(conn, cells[0, "mood"], ["codes.csv row 2", "=manual.pdf p. 4"])
    _done(conn, run_id, cells[1, "mood"], "bad")
    _done(conn, run_id, cells[0, "score"], "1")

    table = read_table(export_run(conn, run_id).data)

    assert table.columns[2:5] == ("mood", "mood_exp", "mood_sources")
    assert "score_sources" not in table.columns
    assert [row["mood_sources"] for row in table.rows][:2] == [
        "codes.csv row 2; =manual.pdf p. 4",
        "",
    ]
    assert repo_cells.rerun_cell(conn, cells[0, "mood"]) is not None  # the passages go with it
    assert "mood_sources" not in read_table(export_run(conn, run_id).data).columns


def test_a_source_that_looks_like_a_formula_is_guarded(conn: sqlite3.Connection) -> None:
    run_id, cells = _run(conn)
    _done(conn, run_id, cells[0, "mood"], "good")
    repo_cells.set_sources(conn, cells[0, "mood"], ["=cmd.csv row 1"])
    table = read_table(export_run(conn, run_id).data)
    assert table.rows[0]["mood_sources"] == "'=cmd.csv row 1"
