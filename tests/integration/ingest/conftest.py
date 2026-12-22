"""Fixtures for the ingest tests. Synthetic data only."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from odt.db import open_db

V1_FIXTURE = Path(__file__).parents[2] / "fixtures" / "v1" / "AthensMT"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = open_db(tmp_path / "odt.sqlite3")
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture
def v1_fixture() -> Path:
    return V1_FIXTURE
