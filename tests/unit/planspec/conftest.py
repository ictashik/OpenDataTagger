"""Fixtures of the PlanSpec tests. Synthetic data only."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from planspec_helpers import Runs, add_machine

from odt.db import open_db


@pytest.fixture(autouse=True)
def private_data_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch):
    """No test looks at the real data directory or the real plan roots."""
    folder = tmp_path_factory.mktemp("odt-data")
    monkeypatch.setenv("ODT_DATA_DIR", str(folder))
    monkeypatch.delenv("ODT_PLAN_ROOTS", raising=False)
    return folder


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_db(tmp_path / "odt.sqlite3")
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def fleet(conn: sqlite3.Connection) -> dict[str, str]:
    """A trusted machine here, a trusted one elsewhere and one not trusted."""
    return {
        "local": add_machine(conn, "local", "http://127.0.0.1:11434"),
        "other": add_machine(conn, "other", "http://gpu.invalid:11434"),
        "stranger": add_machine(conn, "stranger", "http://new.invalid:11434", trusted=False),
    }


@pytest.fixture
def runs() -> Runs:
    return Runs()
