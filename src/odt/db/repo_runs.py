"""Runs repository.

A run's snapshot is written once when the run is created and never updated
(invariant I2); this module offers no path that changes ``runs.snapshot``.
The CLI and the server both write (§5), so a status read earlier may be stale by
the time it is acted on. The person's actions (``pause_run``, ``stop_run``,
``resume_run``, ``retry_failed_run``) check the §6 transition inside their own
transaction; the engine does the same through ``set_status(expected=...)``. The
CHECK constraint keeps the status itself inside the documented set.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection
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
    sample_seed: int | None
    """The seed a random sample was drawn with (§5 Sampling); None for full
    runs and first-N samples."""
    created_at: str
    started_at: str | None
    finished_at: str | None
    arena_id: str | None = None
    """Set on a contender of an arena (§21): left out of run lists."""
    arena_label: str | None = None
    seeds_from: str | None = None
    """The run whose image seeds this one reuses (§22)."""
    start_after: str | None = None
    """Nothing is leased before this time (§24)."""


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
        sample_seed=int(row["sample_seed"]) if row["sample_seed"] is not None else None,
        created_at=str(row["created_at"]),
        started_at=str(row["started_at"]) if row["started_at"] is not None else None,
        finished_at=str(row["finished_at"]) if row["finished_at"] is not None else None,
        arena_id=str(row["arena_id"]) if row["arena_id"] is not None else None,
        arena_label=str(row["arena_label"]) if row["arena_label"] is not None else None,
        seeds_from=str(row["seeds_from"]) if row["seeds_from"] is not None else None,
        start_after=str(row["start_after"]) if row["start_after"] is not None else None,
    )


_SELECT = (
    "SELECT id, project_id, dataset_id, number, status, wait_reason, snapshot,"
    " priority, sample_rows, sample_seed, created_at, started_at, finished_at,"
    " arena_id, arena_label, seeds_from, start_after FROM runs"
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
    sample_seed: int | None = None,
    arena_id: str | None = None,
    arena_label: str | None = None,
    start_after: str | None = None,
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
        sample_seed=sample_seed,
        created_at=now(),
        started_at=None,
        finished_at=None,
        arena_id=arena_id,
        arena_label=arena_label,
        start_after=start_after,
    )
    with write(conn):
        conn.execute(
            "INSERT INTO runs (id, project_id, dataset_id, number, status, wait_reason,"
            " snapshot, priority, sample_rows, sample_seed, created_at, started_at, finished_at,"
            " arena_id, arena_label, start_after)"
            " VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?)",
            (
                run.id,
                run.project_id,
                run.dataset_id,
                run.number,
                run.status,
                encode_snapshot(run.snapshot),
                run.priority,
                run.sample_rows,
                run.sample_seed,
                run.created_at,
                run.arena_id,
                run.arena_label,
                run.start_after,
            ),
        )
    return run


def get_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    row = conn.execute(f"{_SELECT} WHERE id = ?", (run_id,)).fetchone()
    return _row_to_run(row) if row is not None else None


def list_runs(conn: sqlite3.Connection, project_id: str, *, arenas: bool = False) -> list[Run]:
    """The project's runs by number; an arena's contenders only with ``arenas``."""
    hidden = "" if arenas else " AND arena_id IS NULL"
    rows = conn.execute(
        f"{_SELECT} WHERE project_id = ?{hidden} ORDER BY number", (project_id,)
    ).fetchall()
    return [_row_to_run(row) for row in rows]


def list_arena_runs(conn: sqlite3.Connection, arena_id: str) -> list[Run]:
    """The contenders of one arena, in the order they were made."""
    rows = conn.execute(f"{_SELECT} WHERE arena_id = ? ORDER BY number", (arena_id,)).fetchall()
    return [_row_to_run(row) for row in rows]


def list_runs_by_status(
    conn: sqlite3.Connection, statuses: Collection[str], *, arenas: bool = False
) -> list[Run]:
    """Runs of every project in one of ``statuses``, highest priority first,
    then oldest. The engine's tick asks for ``arenas`` too; lists such as
    ``GET /api/status`` leave their contenders out."""
    if not statuses:
        return []
    marks = ",".join("?" * len(statuses))
    hidden = "" if arenas else " AND arena_id IS NULL"
    rows = conn.execute(
        f"{_SELECT} WHERE status IN ({marks}){hidden} ORDER BY priority DESC, created_at, id",
        tuple(statuses),
    ).fetchall()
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
    expected: Collection[str] | None = None,
) -> Run | None:
    """Move the lifecycle fields; returns the new row, or None when unknown.

    With ``expected``, move only from one of those statuses, else return None
    and change nothing: the engine passes the status it based its decision on,
    so that a pause or stop from another process is never overwritten.

    A status outside the CHECK list raises ``sqlite3.IntegrityError`` and the
    transaction rolls back. ``wait_reason`` is set when given and cleared when
    not, so a caller leaving ``waiting`` passes ``wait_reason=None``.
    """
    with write(conn):
        if not _is_in(conn, run_id, expected):
            return None
        conn.execute(
            "UPDATE runs SET status = ?, wait_reason = ?,"
            " started_at = COALESCE(?, started_at), finished_at = COALESCE(?, finished_at)"
            " WHERE id = ?",
            (status, wait_reason, started_at, finished_at, run_id),
        )
        return get_run(conn, run_id)


def _is_in(conn: sqlite3.Connection, run_id: str, expected: Collection[str] | None) -> bool:
    """True when the run exists and, if ``expected`` is given, has one of them."""
    row = conn.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()
    return row is not None and (expected is None or str(row[0]) in expected)


def pause_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    """§6 ``running ⇄ paused`` (a ``waiting`` run can be paused too). Cells
    already leased finish; ``repo_cells.lease`` refuses new ones. None when the
    run is unknown or not in a state that can pause."""
    return set_status(conn, run_id, "paused", expected=("running", "waiting"))


def stop_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    """Whole-run stop (§6, §12 ``odt stop RUN``): the run becomes ``stopped``
    and its open cells (``pending``, ``leased``) become ``cancelled`` — one
    transaction for the whole run, not one per cell. A late reply is ignored:
    ``repo_cells.complete_cell`` only accepts ``leased`` cells. Returns the
    new run row, or None when the run is unknown or already over."""
    with write(conn):
        if not _is_in(conn, run_id, ("draft", "running", "paused", "waiting")):
            return None
        cancel_open_cells(conn, run_id)
        return set_status(conn, run_id, "stopped")


def resume_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    """Whole-run resume (§6: paused|waiting|stopped → running;
    cancelled ──resume──▶ pending; §12 ``odt resume RUN``) — one transaction for
    the whole run, not one per cell. Returns the new run row, or None when the
    run is unknown or has nothing to resume."""
    with write(conn):
        if not _is_in(conn, run_id, ("paused", "waiting", "stopped")):
            return None
        resume_cancelled_cells(conn, run_id)
        return _reopen(conn, run_id)


def retry_failed_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    """Whole-run retry-failed (§6; §12 ``odt retry-failed RUN``): the ``failed``
    cells return to ``pending`` (see ``repo_cells.retry_failed_cells``) in one
    transaction. A finished run goes back to ``running``; a running, paused,
    waiting or stopped run keeps its status, so a stopped run still needs a
    resume. Returns the run row, or None when the run is unknown or a draft."""
    with write(conn):
        run = get_run(conn, run_id)
        if run is None or run.status == "draft":
            return None
        retry_failed_cells(conn, run_id)
        if run.status in ("finished", "finished_with_errors"):
            return _reopen(conn, run_id)
        return run


def reopen_finished_run(conn: sqlite3.Connection, run_id: str) -> Run | None:
    """``finished|finished_with_errors → running``, clearing ``finished_at``:
    something made cells ready again (an ``edit`` review on a failed cell).
    None when the run is unknown or not finished."""
    with write(conn):
        if not _is_in(conn, run_id, ("finished", "finished_with_errors")):
            return None
        return _reopen(conn, run_id)


def _reopen(conn: sqlite3.Connection, run_id: str) -> Run | None:
    conn.execute(
        "UPDATE runs SET status = 'running', wait_reason = NULL, finished_at = NULL"
        " WHERE id = ?",
        (run_id,),
    )
    return get_run(conn, run_id)
