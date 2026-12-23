"""Arenas repository (DESIGN §21): a column, rows, and the gold copied when the
arena was made. Its contenders are runs that carry its id."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from odt.db._common import dumps, new_id, now
from odt.db.connection import write


@dataclass(frozen=True)
class GoldEntry:
    value: str
    source: str


@dataclass(frozen=True)
class Arena:
    id: str
    project_id: str
    column_id: str
    dataset_id: str
    rows: tuple[int, ...]
    gold: dict[int, GoldEntry]
    """Empty: the arena is a comparison."""
    created_at: str


_SELECT = "SELECT id, project_id, column_id, dataset_id, rows, gold, created_at FROM arenas"


def _arena(row: sqlite3.Row) -> Arena:
    gold = json.loads(row["gold"])
    return Arena(
        id=str(row["id"]),
        project_id=str(row["project_id"]),
        column_id=str(row["column_id"]),
        dataset_id=str(row["dataset_id"]),
        rows=tuple(int(idx) for idx in json.loads(row["rows"])),
        gold={
            int(idx): GoldEntry(str(entry["value"]), str(entry["source"]))
            for idx, entry in gold.items()
        },
        created_at=str(row["created_at"]),
    )


def create(
    conn: sqlite3.Connection,
    project_id: str,
    column_id: str,
    dataset_id: str,
    rows: Sequence[int],
    gold: Mapping[int, GoldEntry],
) -> Arena:
    arena = Arena(new_id(), project_id, column_id, dataset_id, tuple(rows), dict(gold), now())
    stored = {str(idx): {"value": e.value, "source": e.source} for idx, e in arena.gold.items()}
    with write(conn):
        conn.execute(
            "INSERT INTO arenas (id, project_id, column_id, dataset_id, rows, gold, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                arena.id,
                project_id,
                column_id,
                dataset_id,
                dumps(list(arena.rows)),
                dumps(stored),
                arena.created_at,
            ),
        )
    return arena


def get(conn: sqlite3.Connection, arena_id: str) -> Arena | None:
    row = conn.execute(f"{_SELECT} WHERE id = ?", (arena_id,)).fetchone()
    return _arena(row) if row is not None else None


def list_for_project(conn: sqlite3.Connection, project_id: str) -> list[Arena]:
    """Newest first."""
    rows = conn.execute(
        f"{_SELECT} WHERE project_id = ? ORDER BY created_at DESC, rowid DESC", (project_id,)
    )
    return [_arena(row) for row in rows]


def attempt_totals(conn: sqlite3.Connection, run_id: str, column_id: str) -> dict[int, tuple[int, int]]:
    """``{cell_id: (milliseconds, tokens)}``: what every attempt on each cell of
    one column of a run cost together. Cells never asked are left out."""
    rows = conn.execute(
        "SELECT c.id, COALESCE(SUM(a.elapsed_ms), 0),"
        " COALESCE(SUM(COALESCE(a.prompt_tokens, 0) + COALESCE(a.completion_tokens, 0)), 0)"
        " FROM cells c JOIN attempts a ON a.cell_id = c.id"
        " WHERE c.run_id = ? AND c.column_id = ? GROUP BY c.id",
        (run_id, column_id),
    )
    return {int(row[0]): (int(row[1]), int(row[2])) for row in rows}
