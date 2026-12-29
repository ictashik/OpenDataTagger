"""Counts over a run's cells, for the summary of PLANSPEC §6. Read only.

A cell's value here is its effective value (DESIGN §5): the edit when a person
edited it, nothing when a person rejected it, else the model's answer.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

_LATEST = (
    " FROM cells c LEFT JOIN reviews r ON r.id = (SELECT MAX(id) FROM reviews WHERE cell_id = c.id)"
)
_VALUE = "CASE r.action WHEN 'edit' THEN r.value WHEN 'reject' THEN NULL ELSE c.value END"


@dataclass(frozen=True)
class ValueGroup:
    """``count`` cells of one column with the same status and value."""

    column_id: str
    status: str
    edited: bool
    value: str | None
    count: int


def value_groups(conn: sqlite3.Connection, run_id: str) -> list[ValueGroup]:
    rows = conn.execute(
        f"SELECT c.column_id, c.status, COALESCE(r.action = 'edit', 0) AS edited,"
        f" {_VALUE} AS answer, COUNT(*){_LATEST}"
        " WHERE c.run_id = ? GROUP BY c.column_id, c.status, edited, answer",
        (run_id,),
    )
    return [
        ValueGroup(
            str(row[0]),
            str(row[1]),
            bool(row[2]),
            None if row[3] is None else str(row[3]),
            int(row[4]),
        )
        for row in rows
    ]


def pending_cells(conn: sqlite3.Connection, run_id: str) -> list[tuple[int, str]]:
    """``(cell id, column id)`` of the pending cells, to tell which are blocked."""
    rows = conn.execute(
        "SELECT id, column_id FROM cells WHERE run_id = ? AND status = 'pending'", (run_id,)
    )
    return [(int(row[0]), str(row[1])) for row in rows]


def rows_answering(
    conn: sqlite3.Connection,
    run_id: str,
    answer: str,
    *,
    single: Sequence[str],
    listed: Sequence[str],
    offset: int,
    limit: int,
) -> tuple[int, list[int]]:
    """``(total, row_idx[])`` of the rows where a column of ``single`` is
    ``answer``, or a column of ``listed`` (a JSON list) holds it."""
    tests: list[str] = []
    params: list[object] = [run_id]
    for columns, test, wanted in (
        (single, f"{_VALUE} = ?", answer),
        (listed, f"instr({_VALUE}, ?) > 0", f'"{answer}"'),
    ):
        if columns:
            marks = ", ".join("?" for _ in columns)
            tests.append(f"(c.column_id IN ({marks}) AND {test})")
            params += [*columns, wanted]
    if not tests:
        return 0, []
    sql = f"SELECT DISTINCT c.row_idx{_LATEST} WHERE c.run_id = ? AND ({' OR '.join(tests)})"
    total = conn.execute(f"SELECT COUNT(*) FROM ({sql})", params).fetchone()[0]
    page = conn.execute(f"{sql} ORDER BY c.row_idx LIMIT ? OFFSET ?", (*params, limit, offset))
    return int(total), [int(row[0]) for row in page]


def reviewed_failures(conn: sqlite3.Connection, run_id: str) -> int:
    """Failed cells a person has reviewed."""
    row = conn.execute(
        "SELECT COUNT(*) FROM cells c WHERE c.run_id = ? AND c.status = 'failed'"
        " AND EXISTS (SELECT 1 FROM reviews r WHERE r.cell_id = c.id)",
        (run_id,),
    ).fetchone()
    return int(row[0])


def column_totals(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    """``{column_id: cells}`` of a run."""
    rows = conn.execute(
        "SELECT column_id, COUNT(*) FROM cells WHERE run_id = ? GROUP BY column_id", (run_id,)
    )
    return {str(row[0]): int(row[1]) for row in rows}


@dataclass(frozen=True)
class MachineUsage:
    """What one machine has done for the projects still here."""

    machine_id: str
    cells: int
    prompt_tokens: int
    completion_tokens: int


def machine_usage(conn: sqlite3.Connection) -> list[MachineUsage]:
    """Per machine, over every run: the cells whose answer it gave, and the
    tokens of every reply it sent, those thrown away included (the ``attempts``
    ledger, which knows a machine by host and name). A machine that has done
    nothing is left out."""
    cells = {
        str(row[0]): int(row[1])
        for row in conn.execute(
            "SELECT m.id, COUNT(*) FROM cells c JOIN machines m ON m.id = c.machine_id"
            " WHERE c.status = 'done' GROUP BY m.id"
        )
    }
    tokens = {
        str(row[0]): (int(row[1]), int(row[2]))
        for row in conn.execute(
            "SELECT m.id, COALESCE(SUM(a.prompt_tokens), 0),"
            " COALESCE(SUM(a.completion_tokens), 0)"
            " FROM attempts a JOIN machines m ON m.host_id = a.host_id AND m.name = a.served_by"
            " GROUP BY m.id"
        )
    }
    return [
        MachineUsage(machine_id, cells.get(machine_id, 0), *tokens.get(machine_id, (0, 0)))
        for machine_id in sorted(cells.keys() | tokens.keys())
    ]


def run_tokens(conn: sqlite3.Connection, run_id: str) -> tuple[int | None, int | None]:
    """Tokens in and out of every call the run's cells received, retries and
    replies thrown away included. None where no call reported a count."""
    # CROSS JOIN keeps the cells outside: the other way round reads every
    # attempt of every run.
    row = conn.execute(
        "SELECT SUM(a.prompt_tokens), SUM(a.completion_tokens)"
        " FROM cells c CROSS JOIN attempts a ON a.cell_id = c.id WHERE c.run_id = ?",
        (run_id,),
    ).fetchone()
    return (
        int(row[0]) if row[0] is not None else None,
        int(row[1]) if row[1] is not None else None,
    )
