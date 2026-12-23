"""Fixtures for the engine tests: real loopback fake servers, synthetic data."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from engine_helpers import Fleet

from odt.engine import open_database


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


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
