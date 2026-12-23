"""Formula injection in exports (DESIGN §12): a value a model produced that
could run as a spreadsheet formula is prefixed with ``'`` in CSV and XLSX. A
plain number such as ``-3`` is not a formula and stays as it is. Input columns
are the operator's own data and are never changed — that choice is written down
in ``docs/v2/SECURITY.md``."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import sqlite3
from typing import Any

import pytest
from openpyxl import load_workbook

from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_datasets, repo_fleet, repo_projects
from odt.engine import Engine, create_run, probe_host
from odt.ingest import export_run
from odt.testing import FakeServer, LoopbackServer

#: What the fake server answers, by row: the first three could run as a
#: spreadsheet formula, the fourth is a plain number, the fifth is ordinary.
ANSWERS = [
    '=HYPERLINK("http://example.invalid","click")',
    "+1+cmd",
    "@SUM(1+1)",
    "-2",
    "normal value",
]


@pytest.fixture
def run_with_answers(conn: sqlite3.Connection, tmp_path, monkeypatch) -> str:
    """One finished run whose cells hold :data:`ANSWERS`, on a fake server."""
    monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
    server = FakeServer(mode="ollama")

    def script(model: str, body: dict[str, Any]) -> str:
        text = json.dumps(body)
        for row, answer in enumerate(ANSWERS):
            if f"m{row:02d}" in text:
                # The wire format (§7): the answer is a JSON property.
                return json.dumps({"answer": answer, "explanation": ""})
        raise AssertionError("a request carried none of the row markers")

    server.script = script
    rows = [{"note": f"m{row:02d}", "tag": "x"} for row in range(len(ANSWERS))]
    project = repo_projects.create(conn, "synthetic")
    dataset = repo_datasets.create_dataset(
        conn, project.id, "synthetic.csv", ["note", "tag"], len(rows), "0" * 64
    )
    repo_datasets.insert_rows(conn, dataset.id, rows)
    repo_columns.create_column(
        conn, project.id, "answer", 0, ColumnSpec(name="answer", prompt="Say: {note}")
    )
    running = LoopbackServer(server)
    url = running.start()
    try:
        host = repo_fleet.add_host(conn, "local", "ollama", url, {"max_concurrency": 4})
        result = asyncio.run(probe_host(conn, host.id))
        assert result.ok, result.error
        run_id = create_run(conn, project.id, models=["fake-model"]).run_id
        engine = Engine(tmp_path / "data", tick_s=0.02, probe_interval_s=0.3)
        asyncio.run(engine.run_until_idle(run_id=run_id))
        return run_id
    finally:
        running.kill()


def _column(made, name: str) -> list[str]:
    lines = list(csv.reader(io.StringIO(made.data.decode("utf-8"))))
    at = lines[0].index(name)
    return [line[at] for line in lines[1:]]


def test_csv_export_guards_formula_shaped_values(conn, run_with_answers) -> None:
    made = export_run(conn, run_with_answers, fmt="csv")
    values = [value for value in _column(made, "answer") if value]
    guarded = [value for value in values if value.startswith("'")]
    # The three formula-shaped answers are guarded…
    assert sorted(value[1:] for value in guarded) == sorted(ANSWERS[:3])
    # …and the plain number and the ordinary value are not touched.
    assert "-2" in values
    assert "normal value" in values


def test_input_columns_are_the_operators_own_and_stay_unchanged(conn, run_with_answers) -> None:
    # A documented choice: the input columns are written as they arrived.
    made = export_run(conn, run_with_answers, fmt="csv")
    assert _column(made, "note")[0] == "m00"


def test_xlsx_export_stores_values_as_text(conn, run_with_answers) -> None:
    made = export_run(conn, run_with_answers, fmt="xlsx")
    book = load_workbook(io.BytesIO(made.data))
    sheet = book["results"]
    texts = [cell.value for row in sheet.iter_rows() for cell in row if cell.value is not None]
    for row in sheet.iter_rows():
        for cell in row:
            if cell.value is not None:
                assert cell.data_type == "s", "a worksheet cell is a formula"
    guarded = [value for value in texts if isinstance(value, str) and value.startswith("'")]
    assert len(guarded) >= 3


def test_jsonl_export_is_not_a_spreadsheet_so_it_is_not_guarded(conn, run_with_answers) -> None:
    # A documented choice: JSONL holds the value as it is (SECURITY.md).
    made = export_run(conn, run_with_answers, fmt="jsonl")
    assert "HYPERLINK" in made.data.decode("utf-8")
