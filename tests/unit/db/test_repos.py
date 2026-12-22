"""Repository CRUD: projects, datasets and rows, columns and versions, hosts
and machines, runs, counters."""

from __future__ import annotations

import sqlite3

import pytest

from odt.contracts import (
    AnswerType,
    ColumnSpec,
    Condition,
    MachineInfo,
    RunSnapshot,
    Think,
)
from odt.db import repo_columns as columns
from odt.db import repo_counters as counters
from odt.db import repo_datasets as datasets
from odt.db import repo_fleet as fleet
from odt.db import repo_projects as projects
from odt.db import repo_runs as runs


def test_projects_create_get_list_update_delete(conn: sqlite3.Connection):
    project = projects.create(
        conn, "synthetic", context_columns=["notes"], allowed_machines=["machine-1"]
    )
    assert project.id
    assert project.name == "synthetic"
    assert project.mode == "text"
    assert project.context_columns == ("notes",)
    assert project.allowed_machines == ("machine-1",)
    assert project.created_at == project.updated_at

    assert projects.get(conn, project.id) == project
    assert projects.list_projects(conn) == [project]

    updated = projects.update(conn, project.id, name="renamed", mode="image")
    assert updated is not None
    assert updated.name == "renamed"
    assert updated.mode == "image"
    assert updated.context_columns == ("notes",)  # untouched
    assert updated.updated_at >= project.updated_at

    projects.delete(conn, project.id)
    assert projects.get(conn, project.id) is None
    assert projects.list_projects(conn) == []


def test_project_bad_mode_raises(conn: sqlite3.Connection):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        projects.create(conn, "synthetic", mode="video")


def test_project_clear_json_columns(conn: sqlite3.Connection):
    project = projects.create(conn, "synthetic", context_columns=["a"], allowed_machines=["m"])
    cleared = projects.update(
        conn,
        project.id,
        context_columns=None,
        clear_context_columns=True,
        clear_allowed_machines=True,
    )
    assert cleared is not None
    assert cleared.context_columns is None
    assert cleared.allowed_machines is None


def test_datasets_and_rows_round_trip(conn: sqlite3.Connection, project_id: str):
    dataset = datasets.create_dataset(
        conn, project_id, "synthetic.csv", ["notes", "label"], 2, "ab" * 32
    )
    assert datasets.get_dataset(conn, dataset.id) == dataset
    assert datasets.current_dataset(conn, project_id) == dataset

    count = datasets.insert_rows(
        conn, dataset.id, [{"notes": "one", "label": "alpha"}, {"notes": "two", "label": "beta"}]
    )
    assert count == 2
    assert datasets.count_rows(conn, dataset.id) == 2
    rows = datasets.get_rows(conn, dataset.id)
    assert rows == [(0, {"notes": "one", "label": "alpha"}), (1, {"notes": "two", "label": "beta"})]
    assert datasets.get_rows(conn, dataset.id, offset=1, limit=1) == [
        (1, {"notes": "two", "label": "beta"})
    ]


def test_current_dataset_is_the_newest(conn: sqlite3.Connection, project_id: str):
    first = datasets.create_dataset(conn, project_id, "old.csv", ["a"], 0, "0" * 64)
    second = datasets.create_dataset(conn, project_id, "new.csv", ["b"], 0, "1" * 64)
    assert datasets.current_dataset(conn, project_id) == second
    assert datasets.list_datasets(conn, project_id) == [first, second]
    datasets.delete_dataset(conn, second.id)
    assert datasets.current_dataset(conn, project_id) == first


def test_columns_versions_and_editing(conn: sqlite3.Connection, project_id: str):
    spec = ColumnSpec(
        name="a",
        prompt="Answer.",
        type=AnswerType.CATEGORY,
        options=("yes", "no"),
        condition=Condition(field="notes", op="is_empty"),
        think=Think.LOW,
        context=("notes",),
    )
    version = columns.create_column(conn, project_id, "a", 0, spec)
    assert version.version == 1
    assert version.spec == spec  # decode_spec round-trips the whole spec
    assert columns.get_version(conn, version.id) == version
    assert columns.latest_version(conn, version.column_id) == version

    column = columns.get_column(conn, version.column_id)
    assert column is not None
    assert column == columns.Column(
        id=version.column_id, project_id=project_id, name="a", position=0, archived=False
    )

    edited = columns.edit_spec(
        conn, version.column_id, ColumnSpec(name="a", prompt="Answer again.")
    )
    assert edited.version == 2
    assert columns.latest_version(conn, version.column_id) == edited
    assert [v.version for v in columns.list_versions(conn, version.column_id)] == [1, 2]

    # Renaming through edit_spec renames the column too (see
    # test_edit_spec_rename_updates_the_column_name); archiving frees the name
    # for a new active column (the partial unique index).
    columns.set_archived(conn, version.column_id, True)
    fresh = columns.create_column(conn, project_id, "a", 0, ColumnSpec(name="a", prompt="New."))
    assert fresh.column_id != version.column_id
    assert [c.archived for c in columns.list_columns(conn, project_id)] == [False]
    assert {c.archived for c in columns.list_columns(conn, project_id, include_archived=True)} == {
        False,
        True,
    }


def test_duplicate_active_column_name_raises(conn: sqlite3.Connection, project_id: str):
    columns.create_column(conn, project_id, "a", 0, ColumnSpec(name="a", prompt="p"))
    with pytest.raises(sqlite3.IntegrityError):
        columns.create_column(conn, project_id, "a", 1, ColumnSpec(name="a", prompt="p"))


def test_edit_spec_rename_updates_the_column_name(conn: sqlite3.Connection, project_id: str):
    """Review finding: renaming through edit_spec left columns.name unchanged."""
    version = columns.create_column(
        conn, project_id, "old-name", 0, ColumnSpec(name="old-name", prompt="p")
    )
    renamed = columns.edit_spec(conn, version.column_id, ColumnSpec(name="new-name", prompt="p"))
    assert renamed.version == 2
    column = columns.get_column(conn, version.column_id)
    assert column is not None
    assert column.name == "new-name"
    assert [c.name for c in columns.list_columns(conn, project_id)] == ["new-name"]

    # Renaming onto another active column's name raises, and rolls back.
    columns.create_column(conn, project_id, "another", 1, ColumnSpec(name="another", prompt="p"))
    with pytest.raises(sqlite3.IntegrityError):
        columns.edit_spec(conn, version.column_id, ColumnSpec(name="another", prompt="p"))
    column = columns.get_column(conn, version.column_id)
    assert column is not None
    assert column.name == "new-name"


def test_hosts_and_machines(conn: sqlite3.Connection):
    host = fleet.add_host(
        conn, "synthetic-host", "ollama", "http://127.0.0.1:11434", {"max_concurrency": 2}
    )
    assert host.enabled is True
    assert host.settings == {"max_concurrency": 2}
    assert fleet.get_host_by_name(conn, "synthetic-host") == host
    assert fleet.get_host(conn, host.id) == host
    assert fleet.list_hosts(conn) == [host]

    updated = fleet.update_host(conn, host.id, enabled=False, settings={"max_concurrency": 4})
    assert updated is not None
    assert updated.enabled is False
    assert updated.settings == {"max_concurrency": 4}

    infos = [
        MachineInfo(
            name="synthetic-1",
            healthy=True,
            models=("synthetic",),
            slots=2,
            context_length=8192,
            version="0.40.21",
        ),
        MachineInfo(
            name="synthetic-2", healthy=False, models=(), slots=1, context_length=None, version=None
        ),
    ]
    machines = fleet.record_machines(conn, host.id, infos, "2026-01-01T00:00:00")
    assert [machine.name for machine in machines] == ["synthetic-1", "synthetic-2"]
    assert machines[0].trusted is False  # a probe never trusts on its own

    # A second probe updates in place: same ids, no duplicates.
    again = fleet.record_machines(
        conn,
        host.id,
        [
            MachineInfo(
                name="synthetic-1",
                healthy=False,
                models=("other",),
                slots=1,
                context_length=None,
                version="1.0",
            )
        ],
        "2026-01-02T00:00:00",
    )
    assert again[0].id == machines[0].id
    assert again[0].healthy is False
    assert len(fleet.list_machines(conn, host_id=host.id)) == 2

    # Review finding: synthetic-2 went missing from the second probe, and stayed
    # healthy. A probe result is the machine's whole truth: machines the probe
    # did not report are unhealthy (their trusted/drained flags stay — a probe
    # never touches the operator's decisions).
    by_name = {machine.name: machine for machine in fleet.list_machines(conn, host_id=host.id)}
    assert by_name["synthetic-2"].healthy is False
    assert by_name["synthetic-1"].seen_at == "2026-01-02T00:00:00"

    machine_id = machines[0].id
    fleet.set_trusted(conn, machine_id, True)
    fleet.set_drained(conn, machine_id, True)
    fleet.set_healthy(conn, machine_id, True)
    trusted = fleet.list_machines(conn, trusted=True)
    assert [machine.id for machine in trusted] == [machine_id]
    assert trusted[0].trusted is True
    assert trusted[0].drained is True

    fleet.delete_host(conn, host.id)
    assert fleet.list_hosts(conn) == []
    assert fleet.list_machines(conn) == []  # machines cascaded


def test_a_probe_that_reports_nothing_marks_every_machine_unhealthy(
    conn: sqlite3.Connection,
):
    """The empty probe is the same rule taken literally: every machine the host
    had is absent from the report, so none is healthy now."""
    host = fleet.add_host(conn, "synthetic-host", "ollama", "http://127.0.0.1:11434")
    fleet.record_machines(
        conn,
        host.id,
        [
            MachineInfo(
                name="synthetic-1",
                healthy=True,
                models=("synthetic",),
                slots=2,
                context_length=8192,
                version="0.40.21",
            )
        ],
        "2026-01-01T00:00:00",
    )
    assert fleet.record_machines(conn, host.id, [], "2026-01-02T00:00:00") == []
    machines = fleet.list_machines(conn, host_id=host.id)
    assert [machine.healthy for machine in machines] == [False]
    # The machine row itself survives: only its health changed.
    assert [machine.name for machine in machines] == ["synthetic-1"]


def test_bad_host_kind_raises(conn: sqlite3.Connection):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        fleet.add_host(conn, "synthetic-host", "carrier-pigeon", "http://127.0.0.1:1")


def test_runs_snapshot_round_trip_and_unique_number(
    conn: sqlite3.Connection, project_id: str, dataset_id: str
):
    spec = ColumnSpec(
        name="a",
        prompt="Answer.",
        type=AnswerType.NUMBER,
        minimum=0.0,
        maximum=10.0,
        condition=Condition(field="notes", op="==", value="x"),
        context=None,
        json_schema={"type": "object"},
        extra={"node_x": 1},
    )
    snapshot = RunSnapshot(
        columns=(("col-1", "ver-1", spec),),
        context_columns=("notes",),
        models=("synthetic",),
        machine_ids=("machine-1",),
        timeout_s=42.0,
        max_tries=5,
    )
    run = runs.create_run(conn, project_id, dataset_id, 1, snapshot)
    assert runs.get_run(conn, run.id) == run
    assert run.snapshot == snapshot  # decode_snapshot round-trips
    assert runs.next_run_number(conn, project_id) == 2

    with pytest.raises(sqlite3.IntegrityError):
        runs.create_run(conn, project_id, dataset_id, 1, snapshot)

    running = runs.set_status(conn, run.id, "running", started_at="2026-01-01T00:00:00")
    assert running is not None
    assert running.status == "running"
    assert running.started_at == "2026-01-01T00:00:00"
    waiting = runs.set_status(conn, run.id, "waiting", wait_reason="no trusted machine")
    assert waiting is not None
    assert waiting.wait_reason == "no trusted machine"
    resumed = runs.set_status(conn, run.id, "running")
    assert resumed is not None
    assert resumed.wait_reason is None
    assert runs.list_runs(conn, project_id)[0].id == run.id


def test_counters_increment_within_and_across_transactions(conn: sqlite3.Connection):
    assert counters.current_value(conn, "cell_seq") == 0
    assert counters.next_value(conn, "cell_seq") == 1
    assert counters.next_value(conn, "cell_seq", 5) == 6
    assert counters.current_value(conn, "cell_seq") == 6
    assert counters.next_value(conn, "other", 10) == 10
