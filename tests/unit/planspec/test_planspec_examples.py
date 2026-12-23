"""Every example in docs/v2/planspec/examples/ validates, compiles and loads."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from planspec_helpers import EXAMPLES, FIXTURES, Runs

from odt.contracts import AnswerType
from odt.db import repo_datasets, repo_runs
from odt.domain import build_schema
from odt.planspec import apply, compile, load_data, preview, validate

ROWS = {
    "abstract-screening": 2,
    "answer-judge": 2,
    "code-audit": 2,
    "conversation-acts": 4,
    "invoice-extraction": 2,
    "log-lines": 3,
    "record-matching": 2,
    "synthetic-questions": 100,
    "ticket-triage": 2,
}


def test_there_is_a_row_count_for_every_example() -> None:
    assert [path.stem for path in EXAMPLES] == sorted(ROWS)


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda path: path.stem)
def test_an_example_validates_compiles_loads_and_applies(
    path: Path, conn: sqlite3.Connection, fleet: dict[str, str], runs: Runs
) -> None:
    plan = json.loads(path.read_text(encoding="utf-8"))
    assert validate(plan, FIXTURES) == []
    compiled = compile(plan)
    assert [spec.name for spec in compiled.columns] == [c["name"] for c in plan["columns"]]
    for spec in compiled.columns:
        assert build_schema(spec)["required"][0] == "answer"
    assert len(load_data(plan, FIXTURES).table.rows) == ROWS[path.stem]

    shown = preview(plan, FIXTURES, conn)
    assert shown.problems == ()
    assert shown.calls == shown.rows * len(compiled.columns)
    assert shown.columns[0].messages is not None
    assert any(machine.eligible for machine in shown.machines)

    applied = apply(plan, conn, FIXTURES, create_run=runs)
    assert applied.run_id is not None and not applied.existing
    run = repo_runs.get_run(conn, applied.run_id)
    assert run is not None
    assert repo_datasets.count_rows(conn, run.dataset_id) == ROWS[path.stem]

    again = apply(plan, conn, FIXTURES, create_run=runs)
    assert (again.run_id, again.existing) == (applied.run_id, True), "nothing new the second time"
    assert len(repo_datasets.list_datasets(conn, applied.project_id)) == 1
    versions = conn.execute("SELECT COUNT(*) FROM column_versions").fetchone()[0]
    assert versions == len(compiled.columns)


def test_the_window_holds_the_earlier_turns_of_the_same_conversation() -> None:
    plan = json.loads((EXAMPLES[0].parent / "conversation-acts.json").read_text())
    table = load_data(plan, FIXTURES).table
    earlier = {row["utterance"]: row["earlier"] for row in table.rows}
    assert earlier["When does it open?"] == ""
    assert earlier["At nine."] == "[-1] When does it open?"
    # turns are ordered as numbers: 10 comes after 2
    assert earlier["Thanks."] == "[-2] When does it open?\n[-1] At nine."
    assert earlier["Please send the list."] == ""


def test_the_invoice_items_are_a_list_of_nullable_fields() -> None:
    plan = json.loads((EXAMPLES[0].parent / "invoice-extraction.json").read_text())
    header, items = compile(plan).columns
    assert header.type is AnswerType.JSON
    assert header.json_schema is not None and items.json_schema is not None
    assert header.json_schema["properties"]["currency"] == {
        "type": ["string", "null"],
        "enum": ["EUR", "GBP", "USD", None],
    }
    assert header.json_schema["required"] == ["number", "date", "total", "currency"]
    assert header.json_schema["additionalProperties"] is False
    assert items.json_schema["type"] == "array"
    assert items.json_schema["items"]["properties"]["quantity"] == {"type": ["integer", "null"]}
