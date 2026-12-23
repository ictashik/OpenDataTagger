"""Projects repository.

A project names a dataset plus its output columns. ``mode`` and the JSON list
columns are constrained by 0001_init.sql; a bad ``mode`` raises
``sqlite3.IntegrityError`` from the CHECK constraint (invariant I1 family).
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass

from odt.db._common import dumps, new_id, now, tuple_or_none
from odt.db.connection import write


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    mode: str
    context_columns: tuple[str, ...] | None
    allowed_machines: tuple[str, ...] | None
    created_at: str
    updated_at: str


def _row_to_project(row: sqlite3.Row) -> Project:
    return Project(
        id=str(row["id"]),
        name=str(row["name"]),
        mode=str(row["mode"]),
        context_columns=tuple_or_none(row["context_columns"]),
        allowed_machines=tuple_or_none(row["allowed_machines"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


_SELECT = """
SELECT id, name, mode, context_columns, allowed_machines, created_at, updated_at
FROM projects
"""


def create(
    conn: sqlite3.Connection,
    name: str,
    mode: str = "text",
    context_columns: Sequence[str] | None = None,
    allowed_machines: Sequence[str] | None = None,
    *,
    project_id: str | None = None,
) -> Project:
    """Insert a project and return its typed row.

    ``project_id`` is for a caller that derives the id from the source, so that
    bringing the same source twice finds the project (the v1 import); without
    it the id is new.
    """
    stamp = now()
    project = Project(
        id=project_id or new_id(),
        name=name,
        mode=mode,
        context_columns=tuple(context_columns) if context_columns is not None else None,
        allowed_machines=tuple(allowed_machines) if allowed_machines is not None else None,
        created_at=stamp,
        updated_at=stamp,
    )
    with write(conn):
        conn.execute(
            "INSERT INTO projects (id, name, mode, context_columns, allowed_machines,"
            " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                project.id,
                project.name,
                project.mode,
                dumps(list(project.context_columns))
                if project.context_columns is not None
                else None,
                dumps(list(project.allowed_machines))
                if project.allowed_machines is not None
                else None,
                project.created_at,
                project.updated_at,
            ),
        )
    return project


def get(conn: sqlite3.Connection, project_id: str) -> Project | None:
    row = conn.execute(f"{_SELECT} WHERE id = ?", (project_id,)).fetchone()
    return _row_to_project(row) if row is not None else None


def list_projects(conn: sqlite3.Connection) -> list[Project]:
    rows = conn.execute(f"{_SELECT} ORDER BY created_at, id").fetchall()
    return [_row_to_project(row) for row in rows]


def update(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    name: str | None = None,
    mode: str | None = None,
    context_columns: Sequence[str] | None = None,
    allowed_machines: Sequence[str] | None = None,
    clear_context_columns: bool = False,
    clear_allowed_machines: bool = False,
) -> Project | None:
    """Patch the named fields; bumps ``updated_at``. Returns the new row, or
    None when no project has that id.

    ``clear_*`` set a JSON list column back to SQL NULL (the "every column" /
    "every trusted machine" meaning).
    """
    assignments: list[str] = ["updated_at = ?"]
    params: list[object] = [now()]
    if name is not None:
        assignments.append("name = ?")
        params.append(name)
    if mode is not None:
        assignments.append("mode = ?")
        params.append(mode)
    if clear_context_columns:
        assignments.append("context_columns = NULL")
    elif context_columns is not None:
        assignments.append("context_columns = ?")
        params.append(dumps(list(context_columns)))
    if clear_allowed_machines:
        assignments.append("allowed_machines = NULL")
    elif allowed_machines is not None:
        assignments.append("allowed_machines = ?")
        params.append(dumps(list(allowed_machines)))
    params.append(project_id)
    with write(conn):
        cur = conn.execute(f"UPDATE projects SET {', '.join(assignments)} WHERE id = ?", params)
        if cur.rowcount == 0:
            return None
    return get(conn, project_id)


def delete(conn: sqlite3.Connection, project_id: str) -> None:
    """Delete a project; datasets, rows, columns and runs cascade (ON DELETE CASCADE)."""
    with write(conn):
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
