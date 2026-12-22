"""Runs repository.

A run's snapshot is written once when the run is created and never updated
(invariant I2); this module offers no path that changes ``runs.snapshot``.
``set_status`` only moves the lifecycle fields of DESIGN §6 — which transition
is legal at a given moment is the engine's decision (T15); the CHECK constraint
keeps the status itself inside the documented set.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from odt.contracts import RunSnapshot
from odt.db._common import dumps, new_id, now
from odt.db.connection import write
from odt.db.repo_cells import cancel_open_cells, resume_cancelled_cells, retry_failed_cells
from odt.db.repo_columns import decode_spec, encode_spec


@dataclass(frozen=True)
class Run:
    id: str
    project_id: str
    dataset_id: str
    number: int
    status: str
    wait_reason: str | None
    snapshot: RunSnapshot
    priority: int
    sample_rows: int | None
    created_at: str
    started_at: str | None
    finished_at: str | None


def encode_snapshot(snapshot: RunSnapshot) -> str:
    """A RunSnapshot as the JSON stored in ``runs.snapshot`` (written once, I2)."""
    columns = [
        {
            "column_id": column_id,
            "column_version_id": version_id,
            "spec": json.loads(encode_spec(spec)),
        }
        for column_id, version_id, spec in snapshot.columns
    ]
    payload: dict[str, Any] = {
        "columns": columns,
        "context_columns": (
            list(snapshot.context_columns) if snapshot.context_columns is not None else None
        ),
        "models": list(snapshot.models),
        "machine_ids": list(snapshot.machine_ids),
        "timeout_s": snapshot.timeout_s,
        "max_tries": snapshot.max_tries,
        "prompt_format": snapshot.prompt_format,
    }
    return dumps(payload)


def decode_snapshot(text: str) -> RunSnapshot:
    """The inverse of :func:`encode_snapshot`."""
    payload: dict[str, Any] = json.loads(text)
    columns = tuple(
        (
            str(entry["column_id"]),
            str(entry["column_version_id"]),
            decode_spec(dumps(entry["spec"])),
        )
        for entry in payload["columns"]
    )
    context_columns = payload["context_columns"]
    return RunSnapshot(
        columns=columns,
        context_columns=(
            tuple(str(name) for name in context_columns) if context_columns is not None else None
        ),
        models=tuple(str(model) for model in payload["models"]),
        machine_ids=tuple(str(machine_id) for machine_id in payload["machine_ids"]),
        timeout_s=float(payload["timeout_s"]),
        max_tries=int(payload["max_tries"]),
        prompt_format=int(payload["prompt_format"]),
    )


def _row_to_run(row: sqlite3.Row) -> Run:
    return Run(
        id=str(row["id"]),
        project_id=str(row["project_id"]),
        dataset_id=str(row["dataset_id"]),
        number=int(row["number"]),
        status=str(row["status"]),
        wait_reason=str(row["wait_reason"]) if row["wait_reason"] is not None else None,
        snapshot=decode_snapshot(str(row["snapshot"])),
        priority=int(row["priority"]),
        sample_rows=int(row["sample_rows"]) if row["sample_rows"] is not None else None,
        created_at=str(row["created_at"]),
        started_at=str(row["started_at"]) if row["started_at"] is not None else None,
        finished_at=str(row["finished_at"]) if row["finished_at"] is not None else None,
    )


_SELECT = (
    "SELECT id, project_id, dataset_id, number, status, wait_reason, snapshot,"
    " priority, sample_rows, created_at, started_at, finished_at FROM runs"
)


def create_run(
    conn: sqlite3.Connection,
    project_id: str,
    dataset_id: str,
    number: int,
    snapshot: RunSnapshot,
    *,
    status: str = "draft",
    priority: int = 0,
    sample_rows: int | None = None,
) -> Run:
    """Create a run in ``draft`` (cells are materialised afterwards).

    ``(project_id, number)`` is unique: a duplicate raises
    ``sqlite3.IntegrityError``. The snapshot is written once here and never
    changed (I2).
    """
    run = Run(
        id=new_id(),
        project_id=project_id,
        dataset_id=dataset_id,
        number=number,
        status=status,
        wait_reason=None,
        snapshot=snapshot,
        priority=priority,
        sample_rows=sample_rows,
        created_at=now(),
        started_at=None,
        finished_at=None,
    )
    with write(conn):
        conn.execute(
            "INSERT INTO runs (id, project_id, dataset_id, number, status, wait_reason,"
            " snapshot, priority, sample_rows, created_at, started_at, finished_at)"
            " VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, NULL, NULL)",
            (
                run.id,
                run.project_id,
                run.dataset_id,
                run.number,
                run.status,
                encode_snapshot(run.snapshot),
                run.priority,
                run.sample_rows,
                run.created_at,
            ),
        )
    return run


def get_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    row = conn.execute(f"{_SELECT} WHERE id = ?", (run_id,)).fetchone()
    return _row_to_run(row) if row is not None else None


def list_runs(conn: sqlite3.Connection, project_id: str) -> list[Run]:
    rows = conn.execute(f"{_SELECT} WHERE project_id = ? ORDER BY number", (project_id,)).fetchall()
    return [_row_to_run(row) for row in rows]


def next_run_number(conn: sqlite3.Connection, project_id: str) -> int:
    """One past the highest run number of the project (1 when there is none)."""
    row = conn.execute(
        "SELECT COALESCE(MAX(number), 0) + 1 AS next FROM runs WHERE project_id = ?",
        (project_id,),
    ).fetchone()
    if row is None:  # pragma: no cover — an aggregate always returns a row
        raise RuntimeError("aggregate query returned no row")
    return int(row[0])


def set_status(
    conn: sqlite3.Connection,
    run_id: str,
    status: str,
    *,
    wait_reason: str | None = None,
    started_at: str | None = None,
    finished_at: str | None = None,
) -> Run | None:
    """Move the lifecycle fields; returns the new row, or None when unknown.

    A status outside the CHECK list raises ``sqlite3.IntegrityError`` and the
    transaction rolls back. ``wait_reason`` is set when given and cleared when
    not, so a caller leaving ``waiting`` passes ``wait_reason=None``.
    """
    with write(conn):
        if wait_reason is not None:
            conn.execute(
                "UPDATE runs SET status = ?, wait_reason = ? WHERE id = ?",
                (status, wait_reason, run_id),
            )
        else:
            conn.execute(
                "UPDATE runs SET status = ?, wait_reason = NULL WHERE id = ?", (status, run_id)
            )
        if started_at is not None:
            conn.execute("UPDATE runs SET started_at = ? WHERE id = ?", (started_at, run_id))
        if finished_at is not None:
            conn.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (finished_at, run_id))
    return get_run(conn, run_id)


def stop_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    """Whole-run stop (§6, §12 ``odt stop RUN``): the run becomes ``stopped``
    and its open cells (``pending``, ``leased``) become ``cancelled`` — one
    transaction for the whole run, not one per cell. A late reply is ignored:
    ``repo_cells.complete_cell`` only accepts ``leased`` cells. Returns the
    new run row, or None when the run is unknown. Which transitions are legal
    at a given moment is the engine's decision (T15); this is mechanical."""
    with write(conn):
        if get_run(conn, run_id) is None:
            return None
        cancel_open_cells(conn, run_id)
        conn.execute(
            "UPDATE runs SET status = 'stopped', wait_reason = NULL, finished_at = NULL"
            " WHERE id = ?",
            (run_id,),
        )
    return get_run(conn, run_id)


def resume_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    """Whole-run resume (§6: stopped → running; cancelled ──resume──▶ pending;
    §12 ``odt resume RUN``): the run becomes ``running`` and its ``cancelled``
    cells return to ``pending`` — one transaction for the whole run, not one
    per cell. Returns the new run row, or None when the run is unknown."""
    with write(conn):
        if get_run(conn, run_id) is None:
            return None
        resume_cancelled_cells(conn, run_id)
        conn.execute(
            "UPDATE runs SET status = 'running', wait_reason = NULL, finished_at = NULL"
            " WHERE id = ?",
            (run_id,),
        )
    return get_run(conn, run_id)


def retry_failed_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    """Whole-run retry-failed (§6: finished|finished_with_errors → running;
    failed ──manual retry──▶ pending; §12 ``odt retry-failed RUN``): the run
    becomes ``running`` and its ``failed`` cells return to ``pending`` (tries
    reset, reviews deleted, attempts kept) — one transaction for the whole run,
    not one per cell. Returns the new run row, or None when the run is
    unknown."""
    with write(conn):
        if get_run(conn, run_id) is None:
            return None
        retry_failed_cells(conn, run_id)
        conn.execute(
            "UPDATE runs SET status = 'running', wait_reason = NULL, finished_at = NULL"
            " WHERE id = ?",
            (run_id,),
        )
    return get_run(conn, run_id)
