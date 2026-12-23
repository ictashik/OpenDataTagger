"""Attempts repository: the provenance of every call a cell received.

An attempt row is written by the engine when a cell write is recorded (DESIGN
§10: "record attempt and cell in one transaction" — the caller wraps both in
one ``connection.write`` block). Attempts are never deleted except by the
foreign-key cascade when their cell goes away.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from odt.contracts import Outcome
from odt.db.connection import write


@dataclass(frozen=True)
class Attempt:
    id: int
    cell_id: int
    host_id: str
    served_by: str | None
    model: str
    started_at: str
    elapsed_ms: int | None
    outcome: str
    error: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    thinking: str | None  # the reasoning, when the call asked for it (§27)
    thinking_chars: int | None  # all the server sent, which may be more


def _row_to_attempt(row: sqlite3.Row) -> Attempt:
    return Attempt(
        id=int(row["id"]),
        cell_id=int(row["cell_id"]),
        host_id=str(row["host_id"]),
        served_by=str(row["served_by"]) if row["served_by"] is not None else None,
        model=str(row["model"]),
        started_at=str(row["started_at"]),
        elapsed_ms=int(row["elapsed_ms"]) if row["elapsed_ms"] is not None else None,
        outcome=str(row["outcome"]),
        error=str(row["error"]) if row["error"] is not None else None,
        prompt_tokens=int(row["prompt_tokens"]) if row["prompt_tokens"] is not None else None,
        completion_tokens=(
            int(row["completion_tokens"]) if row["completion_tokens"] is not None else None
        ),
        thinking=str(row["thinking"]) if row["thinking"] is not None else None,
        thinking_chars=(int(row["thinking_chars"]) if row["thinking_chars"] is not None else None),
    )


_SELECT = (
    "SELECT id, cell_id, host_id, served_by, model, started_at, elapsed_ms,"
    " outcome, error, prompt_tokens, completion_tokens, thinking, thinking_chars FROM attempts"
)


def record_attempt(
    conn: sqlite3.Connection,
    *,
    cell_id: int,
    host_id: str,
    model: str,
    started_at: str,
    outcome: Outcome | str,
    served_by: str | None = None,
    elapsed_ms: int | None = None,
    error: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    thinking: str | None = None,
    thinking_chars: int | None = None,
) -> Attempt:
    """Record one call's outcome.

    An ``outcome`` outside the §8 table raises ``sqlite3.IntegrityError``
    (CHECK constraint); a failed call is never stored as a value anywhere.
    """
    with write(conn):
        cur = conn.execute(
            "INSERT INTO attempts (cell_id, host_id, served_by, model, started_at,"
            " elapsed_ms, outcome, error, prompt_tokens, completion_tokens,"
            " thinking, thinking_chars)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                cell_id,
                host_id,
                served_by,
                model,
                started_at,
                elapsed_ms,
                str(outcome),
                error,
                prompt_tokens,
                completion_tokens,
                thinking,
                thinking_chars,
            ),
        )
        if cur.lastrowid is None:  # pragma: no cover — an INSERT always sets lastrowid
            raise RuntimeError("attempt insert returned no row id")
        return get_attempt(conn, int(cur.lastrowid))


def get_attempt(conn: sqlite3.Connection, attempt_id: int) -> Attempt:
    row = conn.execute(f"{_SELECT} WHERE id = ?", (attempt_id,)).fetchone()
    if row is None:
        raise KeyError(f"no attempt with id {attempt_id}")
    return _row_to_attempt(row)


def list_for_cell(conn: sqlite3.Connection, cell_id: int) -> list[Attempt]:
    rows = conn.execute(f"{_SELECT} WHERE cell_id = ? ORDER BY id", (cell_id,)).fetchall()
    return [_row_to_attempt(row) for row in rows]


def count_outcomes(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    """``{outcome: count}`` over the attempts of a run's cells."""
    rows = conn.execute(
        "SELECT a.outcome, COUNT(*) AS n FROM attempts a JOIN cells c ON c.id = a.cell_id"
        " WHERE c.run_id = ? GROUP BY a.outcome",
        (run_id,),
    ).fetchall()
    return {str(row[0]): int(row[1]) for row in rows}
