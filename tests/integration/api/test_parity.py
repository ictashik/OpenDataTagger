"""Counts, config files, work per machine and the job schema (T46, DESIGN §26).
No engine runs: cells are finished by hand. Synthetic data only."""

from __future__ import annotations

import io
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from api_helpers import CSV, Api
from fastapi.testclient import TestClient

from odt.contracts import MachineInfo
from odt.db import open_db, repo_attempts, repo_cells, repo_fleet, repo_reviews

REPOSITORY = Path(__file__).parents[3]

CONFIG = (
    b"OutputColumn,PromptTemplate,ConditionField,ConditionOp,ConditionValue,"
    b"DefaultValue,SendContext,InputColumns\n"
    b'topic,"Name the topic of {text}.",,,,,,\n'
    b"urgent,Is {text} urgent?,kind,==,alpha,N/A,1,\"text,topic\"\n"
    b"plain,Say ok.,,,,,,__NONE__\n"
)


@pytest.fixture
def conn(data_dir: Path, client: TestClient) -> Iterator[Any]:
    connection = open_db(data_dir / "odt.sqlite3")
    try:
        yield connection
    finally:
        connection.close()


def upload_config(client: TestClient, project_id: str, data: bytes, name: str = "config.csv") -> Any:
    return client.post(f"/api/projects/{project_id}/config", files={"file": (name, data)})


def machine(conn: Any, name: str = "desk") -> tuple[repo_fleet.Host, repo_fleet.Machine]:
    host = repo_fleet.add_host(conn, name, "ollama", "http://127.0.0.1:9")
    (found,) = repo_fleet.record_machines(conn, host.id, [MachineInfo(name, True, ("m",), 1, None, None)])
    return host, found


def answer(conn: Any, run_id: str, cell_id: int, by: repo_fleet.Machine, value: str) -> None:
    assert repo_cells.lease(conn, run_id, cell_id, lease_seconds=60) is not None
    repo_cells.complete_cell(
        conn,
        cell_id,
        value=value,
        machine_id=by.id,
        machine_name=by.name,
        served_model="m",
        prompt_tokens=10,
        completion_tokens=2,
        elapsed_ms=5,
    )


def attempt(conn: Any, cell_id: int, host: repo_fleet.Host, outcome: str, **tokens: int) -> None:
    repo_attempts.record_attempt(
        conn,
        cell_id=cell_id,
        host_id=host.id,
        model="m",
        started_at="2026-01-01T00:00:00+00:00",
        outcome=outcome,
        served_by=host.name,
        **tokens,
    )


def run_of_six(api: Api) -> tuple[str, list[str], dict[tuple[int, str], int]]:
    """Six rows and two columns: ``(run id, column ids, cell id by (row, column))``."""
    data = b"text\n" + b"".join(f"note {i}\n".encode() for i in range(6))
    project_id = api.project(data=data)
    ids = [
        api.column(project_id, "tone", type="category", options=["warm", "cold"])["id"],
        api.column(project_id, "topic")["id"],
    ]
    run_id = api.ok("POST", f"/api/projects/{project_id}/runs", json={"models": ["m"]})["id"]
    cells = api.ok("GET", f"/api/runs/{run_id}/cells?row_from=0&row_to=9")
    return run_id, ids, {(c["row_idx"], c["column_id"]): c["id"] for c in cells}


# --- counts per value -------------------------------------------------------------


def test_i1_counts_hold_the_values_and_never_a_failure(api: Api, conn: Any) -> None:
    run_id, (tone, topic), cells = run_of_six(api)
    _, desk = machine(conn)
    for row, value in enumerate(["warm", "warm", "cold", "warm"]):
        answer(conn, run_id, cells[row, tone], desk, value)
    repo_reviews.add_review(conn, cells[0, tone], "edit", "cold")
    repo_reviews.add_review(conn, cells[1, tone], "reject")
    assert repo_cells.lease(conn, run_id, cells[4, tone], lease_seconds=60) is not None
    repo_cells.fail_cell(conn, cells[4, tone], error="no answer: a made-up failure")

    columns = api.ok("GET", f"/api/runs/{run_id}/counts")["columns"]
    assert [c["column_id"] for c in columns] == [tone, topic]
    assert columns[0] == {
        "column_id": tone,
        "name": "tone",
        "answered": 3,
        "distinct_values": 2,
        "values": [{"value": "cold", "count": 2}, {"value": "warm", "count": 1}],
        "failed": 1,
        "blocked": 0,
        "pending": 1,
        "cancelled": 0,
        "rejected": 1,
    }
    # topic sees tone, so the row whose tone failed cannot be asked yet.
    topics = columns[1]
    assert (topics["values"], topics["pending"], topics["blocked"]) == ([], 5, 1)


def test_counts_are_for_one_column_when_asked_and_follow_the_run(api: Api, conn: Any) -> None:
    run_id, (tone, _), cells = run_of_six(api)
    _, desk = machine(conn)
    path = f"/api/runs/{run_id}/counts?column_id={tone}"
    assert api.ok("GET", path)["columns"][0]["answered"] == 0
    answer(conn, run_id, cells[0, tone], desk, "warm")
    (column,) = api.ok("GET", path)["columns"]
    assert (column["name"], column["values"]) == ("tone", [{"value": "warm", "count": 1}])


def test_counts_need_a_run_and_one_of_its_columns(api: Api, client: TestClient) -> None:
    run_id, _, _ = run_of_six(api)
    assert client.get("/api/runs/nothing/counts").status_code == 404
    assert client.get(f"/api/runs/{run_id}/counts?column_id=nothing").status_code == 404


# --- cells and tokens per machine -------------------------------------------------


def test_each_machine_is_credited_with_its_cells_and_every_token_it_used(
    api: Api, conn: Any
) -> None:
    run_id, (tone, topic), cells = run_of_six(api)
    desk_host, desk = machine(conn, "desk")
    loft_host, loft = machine(conn, "loft")
    machine(conn, "idle")
    answer(conn, run_id, cells[0, tone], desk, "warm")
    attempt(conn, cells[0, tone], desk_host, "ok", prompt_tokens=10, completion_tokens=2)
    # A reply that was thrown away used tokens too; one that never came used none.
    attempt(conn, cells[1, tone], desk_host, "invalid", prompt_tokens=7, completion_tokens=3)
    attempt(conn, cells[1, tone], desk_host, "unreachable")
    answer(conn, run_id, cells[2, topic], loft, "fruit")
    attempt(conn, cells[2, topic], loft_host, "ok", prompt_tokens=100, completion_tokens=50)

    usage = {u.pop("machine_id"): u for u in api.ok("GET", "/api/machines/usage")}
    assert usage == {
        desk.id: {"cells": 1, "prompt_tokens": 17, "completion_tokens": 5},
        loft.id: {"cells": 1, "prompt_tokens": 100, "completion_tokens": 50},
    }


# --- tokens per project -----------------------------------------------------------


def test_a_project_is_credited_with_every_token_of_all_its_runs(api: Api, conn: Any) -> None:
    run_id, (tone, _), cells = run_of_six(api)
    project_id = api.ok("GET", f"/api/runs/{run_id}")["project_id"]
    api.project(name="never run")
    host, desk = machine(conn)
    assert api.ok("GET", "/api/projects/usage") == []

    attempt(conn, cells[1, tone], host, "invalid", prompt_tokens=7, completion_tokens=3)
    attempt(conn, cells[1, tone], host, "unreachable")
    answer(conn, run_id, cells[0, tone], desk, "warm")
    attempt(conn, cells[0, tone], host, "ok", prompt_tokens=10, completion_tokens=2)
    second = api.ok("POST", f"/api/projects/{project_id}/runs", json={"models": ["m"]})["id"]
    again = api.ok("GET", f"/api/runs/{second}/cells?row_from=0&row_to=0")[0]["id"]
    answer(conn, second, again, desk, "cold")
    attempt(conn, again, host, "ok", prompt_tokens=100, completion_tokens=50)

    def usage() -> Any:
        return api.ok("GET", "/api/projects/usage")

    total = {"project_id": project_id, "prompt_tokens": 117, "completion_tokens": 55}
    assert usage() == [total]
    # The totals are kept: a run that changes is summed again.
    answer(conn, run_id, cells[2, tone], desk, "warm")
    attempt(conn, cells[2, tone], host, "ok", prompt_tokens=3, completion_tokens=1)
    assert usage() == [{**total, "prompt_tokens": 120, "completion_tokens": 56}]


# --- uploading data and a config file ----------------------------------------------


def test_an_xlsx_file_becomes_data_with_every_value_a_string(api: Api) -> None:
    book = openpyxl.Workbook()
    book.active.append(["text", "count", "flag"])
    book.active.append(["synthetic note", 3.0, True])
    book.active.append(["=1+1", None, False])
    book.create_sheet("second").append(["not", "read"])
    buffer = io.BytesIO()
    book.save(buffer)

    project_id = api.project(data=None)
    api.upload(project_id, buffer.getvalue(), "notes.xlsx")
    page = api.ok("GET", f"/api/projects/{project_id}/rows")
    assert page["columns"] == ["text", "count", "flag"]
    assert [row["data"] for row in page["rows"]] == [
        {"text": "synthetic note", "count": "3", "flag": "True"},
        # a formula nobody has calculated has no value
        {"text": "", "count": "", "flag": "False"},
    ]


def test_a_config_file_adds_its_columns_after_the_projects_own(
    api: Api, client: TestClient
) -> None:
    project_id = api.project()
    api.column(project_id, "mine")
    response = upload_config(client, project_id, CONFIG)
    assert response.status_code == 201, response.text
    assert response.json()["warnings"] == []
    columns = api.ok("GET", f"/api/projects/{project_id}/columns")
    assert [c["name"] for c in columns] == ["mine", "topic", "urgent", "plain"]
    assert columns[1:] == response.json()["columns"]
    urgent = columns[2]["spec"]
    assert urgent["context"] == ["text", "topic"] and columns[3]["spec"]["context"] == []
    assert urgent["condition"] == {
        "field": "kind",
        "op": "==",
        "value": "alpha",
        "default": "N/A",
        "send_context": True,
    }


def test_a_config_file_may_come_before_the_data_and_as_xlsx(api: Api, client: TestClient) -> None:
    book = openpyxl.Workbook()
    book.active.append(["OutputColumn", "PromptTemplate"])
    book.active.append(["topic", "Name the topic of {text}."])
    buffer = io.BytesIO()
    book.save(buffer)
    project_id = api.project(data=None)
    response = upload_config(client, project_id, buffer.getvalue(), "config.xlsx")
    assert response.status_code == 201, response.text
    assert [c["name"] for c in response.json()["columns"]] == ["topic"]


def test_a_config_column_named_like_a_data_column_is_warned_about(
    api: Api, client: TestClient
) -> None:
    project_id = api.project()
    response = upload_config(client, project_id, b"OutputColumn,PromptTemplate\nkind,Say kind.\n")
    assert response.status_code == 201, response.text
    assert "'kind_2'" in response.json()["warnings"][0]


@pytest.mark.parametrize(
    ("data", "status", "words"),
    [
        (b"a,b\n1,2\n", 422, "OutputColumn and PromptTemplate"),
        (b"OutputColumn,PromptTemplate\n,\n", 422, "no output columns"),
        (b"OutputColumn,PromptTemplate\nnew,Say.\nmine,Say.\n", 409, "'mine'"),
        (b"OutputColumn,PromptTemplate\n" + b"n" * 201 + b",Say.\n", 422, "name"),
        (
            b"OutputColumn,PromptTemplate,ConditionField,ConditionOp\nnew,Say.,text,~\n",
            422,
            "op",
        ),
        (
            b"OutputColumn,PromptTemplate,ConditionField\nfine,Say.,\nnew,Say.,nowhere\n",
            422,
            "'nowhere'",
        ),
        (b"OutputColumn,PromptTemplate\n" + b"x" * 1_100_000, 413, "1 MB"),
        (
            b"OutputColumn,PromptTemplate\n"
            + b"".join(f"c{i},Say.\n".encode() for i in range(101)),
            422,
            "more than 100",
        ),
    ],
    ids=["no headers", "no columns", "name taken", "name", "operator", "field", "size", "columns"],
)
def test_a_config_file_that_cannot_be_used_changes_nothing(
    api: Api, client: TestClient, data: bytes, status: int, words: str
) -> None:
    project_id = api.project(data=CSV)
    api.column(project_id, "mine")
    before = api.ok("GET", f"/api/projects/{project_id}/columns")
    response = upload_config(client, project_id, data)
    assert response.status_code == status, response.text
    assert words in response.json()["detail"]
    assert api.ok("GET", f"/api/projects/{project_id}/columns") == before


def test_a_config_file_needs_a_project_and_a_sign_in(
    client: TestClient, anon: TestClient
) -> None:
    assert upload_config(client, "nothing", CONFIG).status_code == 404
    assert upload_config(anon, "nothing", CONFIG).status_code == 401


# --- the job schema ----------------------------------------------------------------


def test_the_job_schema_downloads_as_the_document_has_it(
    client: TestClient, anon: TestClient
) -> None:
    response = client.get("/api/planspec/schema")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/schema+json"
    assert 'filename="planspec.schema.json"' in response.headers["content-disposition"]
    documented = REPOSITORY / "docs" / "v2" / "planspec" / "planspec.schema.json"
    assert response.json() == json.loads(documented.read_text(encoding="utf-8"))
    assert anon.get("/api/planspec/schema").status_code == 401


def test_i5_looking_at_counts_and_usage_changes_nothing(api: Api, conn: Any) -> None:
    run_id, _, _ = run_of_six(api)
    before = conn.total_changes, conn.execute("PRAGMA data_version").fetchone()[0]
    for path in (
        f"/api/runs/{run_id}/counts",
        "/api/machines/usage",
        "/api/projects/usage",
        "/api/planspec/schema",
    ):
        api.ok("GET", path)
    assert (conn.total_changes, conn.execute("PRAGMA data_version").fetchone()[0]) == before
