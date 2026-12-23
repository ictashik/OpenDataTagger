"""Votes repository: the answers a cell collects before it is done (DESIGN §19).

A vote is one valid answer with the machine, model, tokens and time of the call
that gave it (I3). A failed call has no answer, so no row (I1). The two writes
of the engine seam are here, each one transaction that only takes a ``leased``
cell: record a vote and return the cell to ``pending``, or finish it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from odt.db import repo_cells
from odt.db._common import now
from odt.db.connection import write


@dataclass(frozen=True)
class Provenance:
    """Who answered, and what it cost."""

    machine_id: str
    machine_name: str
    served_model: str
    prompt_tokens: int
    completion_tokens: int
    elapsed_ms: int


@dataclass(frozen=True)
class Ballot:
    """An answer to keep as a vote. A ``verdict``'s value is ``yes`` or ``no``."""

    role: str
    value: str
    explanation: str | None = None
    sure: bool | None = None


@dataclass(frozen=True)
class Vote:
    id: int
    cell_id: int
    role: str
    value: str
    explanation: str | None
    sure: bool | None
    machine_id: str
    machine_name: str
    served_model: str
    prompt_tokens: int
    completion_tokens: int
    elapsed_ms: int
    created_at: str

    @property
    def provenance(self) -> Provenance:
        return Provenance(
            self.machine_id,
            self.machine_name,
            self.served_model,
            self.prompt_tokens,
            self.completion_tokens,
            self.elapsed_ms,
        )


_SELECT = (
    "SELECT id, cell_id, role, value, explanation, sure, machine_id, machine_name,"
    " served_model, prompt_tokens, completion_tokens, elapsed_ms, created_at FROM votes"
)


def _vote(row: sqlite3.Row) -> Vote:
    return Vote(
        id=int(row["id"]),
        cell_id=int(row["cell_id"]),
        role=str(row["role"]),
        value=str(row["value"]),
        explanation=str(row["explanation"]) if row["explanation"] is not None else None,
        sure=bool(row["sure"]) if row["sure"] is not None else None,
        machine_id=str(row["machine_id"]),
        machine_name=str(row["machine_name"]),
        served_model=str(row["served_model"]),
        prompt_tokens=int(row["prompt_tokens"]),
        completion_tokens=int(row["completion_tokens"]),
        elapsed_ms=int(row["elapsed_ms"]),
        created_at=str(row["created_at"]),
    )


def _insert(conn: sqlite3.Connection, cell_id: int, ballot: Ballot, by: Provenance) -> None:
    conn.execute(
        "INSERT INTO votes (cell_id, role, value, explanation, sure, machine_id, machine_name,"
        " served_model, prompt_tokens, completion_tokens, elapsed_ms, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            cell_id,
            ballot.role,
            ballot.value,
            ballot.explanation,
            None if ballot.sure is None else int(ballot.sure),
            by.machine_id,
            by.machine_name,
            by.served_model,
            by.prompt_tokens,
            by.completion_tokens,
            by.elapsed_ms,
            now(),
        ),
    )


def _is_leased(conn: sqlite3.Connection, cell_id: int) -> bool:
    row = conn.execute("SELECT status FROM cells WHERE id = ?", (cell_id,)).fetchone()
    return row is not None and str(row[0]) == "leased"


def record_and_requeue(
    conn: sqlite3.Connection,
    cell_id: int,
    *,
    ballot: Ballot | None,
    by: Provenance | None,
    escalate: bool = False,
) -> repo_cells.Cell | None:
    """A call that was not the last: keep its answer (none for a call that gave
    none) and return the cell to ``pending`` with ``tries`` 0. None, and nothing
    written, when the cell is not leased."""
    if ballot is not None and by is None:
        raise ValueError("a vote needs the machine that gave it (I3)")
    with write(conn):
        if not _is_leased(conn, cell_id):
            return None
        if ballot is not None and by is not None:
            _insert(conn, cell_id, ballot, by)
        if escalate:
            conn.execute("UPDATE cells SET escalated = 1 WHERE id = ?", (cell_id,))
        return repo_cells.requeue_cell(conn, cell_id, tries=0)


def finish(
    conn: sqlite3.Connection,
    cell_id: int,
    *,
    value: str,
    by: Provenance,
    explanation: str | None = None,
    flag: str | None = None,
    tries: int | None = None,
    ballot: Ballot | None = None,
    ballot_by: Provenance | None = None,
) -> repo_cells.Cell | None:
    """Finish a ``leased`` cell with the answer of one call, ``by`` which it is
    recorded. ``ballot`` also keeps the answer of the call just made (``ballot_by``,
    or ``by``) as a vote. None, and nothing written, when the cell is not leased."""
    with write(conn):
        if not _is_leased(conn, cell_id):
            return None
        if ballot is not None:
            _insert(conn, cell_id, ballot, ballot_by or by)
        conn.execute("UPDATE cells SET flag = ? WHERE id = ?", (flag, cell_id))
        return repo_cells.complete_cell(
            conn,
            cell_id,
            value=value,
            explanation=explanation,
            machine_id=by.machine_id,
            machine_name=by.machine_name,
            served_model=by.served_model,
            prompt_tokens=by.prompt_tokens,
            completion_tokens=by.completion_tokens,
            elapsed_ms=by.elapsed_ms,
            tries=tries,
        )


def list_for_cell(conn: sqlite3.Connection, cell_id: int) -> list[Vote]:
    """The cell's votes, oldest first."""
    rows = conn.execute(f"{_SELECT} WHERE cell_id = ? ORDER BY id", (cell_id,))
    return [_vote(row) for row in rows]


def progress(
    conn: sqlite3.Connection, cell_ids: Sequence[int]
) -> dict[int, tuple[tuple[Vote, ...], bool]]:
    """``{cell_id: (votes oldest first, escalated)}``: what decides a cell's
    next call."""
    found: dict[int, tuple[tuple[Vote, ...], bool]] = {}
    for start in range(0, len(cell_ids), 500):
        part = list(cell_ids[start : start + 500])
        marks = ",".join("?" * len(part))
        votes: dict[int, list[Vote]] = {}
        for row in conn.execute(f"{_SELECT} WHERE cell_id IN ({marks}) ORDER BY id", part):
            votes.setdefault(int(row["cell_id"]), []).append(_vote(row))
        for row in conn.execute(f"SELECT id, escalated FROM cells WHERE id IN ({marks})", part):
            found[int(row[0])] = (tuple(votes.get(int(row[0]), ())), bool(row[1]))
    return found


def clear(conn: sqlite3.Connection, cell_id: int) -> None:
    """Forget a cell's votes and escalation: a person asks it again. (The
    trigger of 0004 does this for done and skipped cells, not for failed ones.)"""
    with write(conn):
        conn.execute("DELETE FROM votes WHERE cell_id = ?", (cell_id,))
        conn.execute("UPDATE cells SET escalated = 0 WHERE id = ?", (cell_id,))
