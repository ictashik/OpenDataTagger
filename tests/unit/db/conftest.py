"""Shared fixtures for the database unit tests. Synthetic data only."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from odt.contracts import ColumnSpec, RunSnapshot
from odt.db import open_db
from odt.db import repo_cells as cells
from odt.db import repo_columns as columns
from odt.db import repo_datasets as datasets
from odt.db import repo_projects as projects
from odt.db import repo_runs as runs


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "odt.sqlite3"


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_db(db_path)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def project_id(conn: sqlite3.Connection) -> str:
    return projects.create(conn, "synthetic project").id


@pytest.fixture
def dataset_id(conn: sqlite3.Connection, project_id: str) -> str:
    dataset = datasets.create_dataset(
        conn, project_id, "synthetic.csv", ["notes", "label"], 3, "0" * 64
    )
    datasets.insert_rows(
        conn,
        dataset.id,
        [
            {"notes": "first note", "label": "alpha"},
            {"notes": "second note", "label": "beta"},
            {"notes": "third note", "label": "gamma"},
        ],
    )
    return dataset.id


def make_spec(name: str, prompt: str = "Answer in one word.") -> ColumnSpec:
    return ColumnSpec(name=name, prompt=prompt)


@pytest.fixture
def column_ids(conn: sqlite3.Connection, project_id: str) -> dict[str, str]:
    """Two output columns, ``a`` at position 0 and ``b`` at position 1."""
    first = columns.create_column(conn, project_id, "a", 0, make_spec("a"))
    second = columns.create_column(conn, project_id, "b", 1, make_spec("b"))
    return {"a": first.column_id, "b": second.column_id}


@pytest.fixture
def run_id(
    conn: sqlite3.Connection, project_id: str, dataset_id: str, column_ids: dict[str, str]
) -> str:
    """A run over the synthetic dataset with the ``a`` output column materialised."""
    version = columns.latest_version(conn, column_ids["a"])
    assert version is not None
    snapshot = RunSnapshot(
        columns=((version.column_id, version.id, version.spec),),
        context_columns=None,
        models=("synthetic",),
        machine_ids=("machine-1",),
    )
    run = runs.create_run(conn, project_id, dataset_id, 1, snapshot)
    cells.materialise(conn, run.id, [(idx, version.column_id, version.id) for idx in range(3)])
    return run.id
