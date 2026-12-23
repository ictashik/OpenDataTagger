"""Fixtures for the retrieval tests: the engine tests' fake fleet, synthetic data."""

from __future__ import annotations

import sqlite3
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

# The engine tests' helpers, which this folder shares rather than copies.
sys.path.append(str(Path(__file__).parent.parent / "engine"))

from engine_helpers import Fleet  # noqa: E402

from odt.engine import open_database  # noqa: E402


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "data"
    monkeypatch.setenv("ODT_DATA_DIR", str(directory))
    return directory


@pytest.fixture
def conn(data_dir: Path) -> Iterator[sqlite3.Connection]:
    connection = open_database(data_dir)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def fleet(conn: sqlite3.Connection) -> Iterator[Fleet]:
    with Fleet(conn) as servers:
        yield servers


@pytest.fixture(autouse=True)
def short_rests(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed lookup rests the run; the tests do not wait that out."""
    monkeypatch.setattr("odt.engine.dispatcher.no_capacity_backoff_s", lambda _n: 0.02)
    monkeypatch.setattr("odt.engine.retrieval.Lookups.retry_base_s", 0.02)
