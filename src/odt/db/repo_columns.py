"""Columns and column versions repositories.

Editing an output column creates a new ``column_versions`` row (DESIGN §4:
"editing it creates a new version"); ``columns.name`` is only unique among
*active* columns (the partial unique index in 0001_init.sql), so archiving a
column frees its name for a new one.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from odt.contracts import AnswerType, ColumnSpec, Condition, Think
from odt.db._common import dumps, new_id, now
from odt.db.connection import write


@dataclass(frozen=True)
class Column:
    id: str
    project_id: str
    name: str
    position: int
    archived: bool


@dataclass(frozen=True)
class ColumnVersion:
    id: str
    column_id: str
    version: int
    spec: ColumnSpec
    created_at: str


def encode_spec(spec: ColumnSpec) -> str:
    """A ColumnSpec as the JSON stored in ``column_versions.spec``.

    Lists become JSON arrays; enums become their string values; ``None`` stays
    ``null``. Decoding is :func:`decode_spec`.
    """
    condition: dict[str, Any] | None = None
    if spec.condition is not None:
        condition = {
            "field": spec.condition.field,
            "op": spec.condition.op,
            "value": spec.condition.value,
            "default": spec.condition.default,
            "send_context": spec.condition.send_context,
        }
    payload: dict[str, Any] = {
        "name": spec.name,
        "prompt": spec.prompt,
        "type": str(spec.type),
        "options": list(spec.options),
        "minimum": spec.minimum,
        "maximum": spec.maximum,
        "json_schema": spec.json_schema,
        "context": list(spec.context) if spec.context is not None else None,
        "condition": condition,
        "explain": spec.explain,
        "think": str(spec.think),
        "max_tokens": spec.max_tokens,
        "temperature": spec.temperature,
        "extra": spec.extra,
    }
    return dumps(payload)


def decode_spec(text: str) -> ColumnSpec:
    """The inverse of :func:`encode_spec`."""
    payload: dict[str, Any] = json.loads(text)
    condition = None
    raw_condition = payload["condition"]
    if raw_condition is not None:
        condition = Condition(
            field=str(raw_condition["field"]),
            op=str(raw_condition["op"]),
            value=str(raw_condition["value"]),
            default=str(raw_condition["default"]),
            send_context=bool(raw_condition["send_context"]),
        )
    context = payload["context"]
    return ColumnSpec(
        name=str(payload["name"]),
        prompt=str(payload["prompt"]),
        type=AnswerType(str(payload["type"])),
        options=tuple(str(option) for option in payload["options"]),
        minimum=payload["minimum"],
        maximum=payload["maximum"],
        json_schema=payload["json_schema"],
        context=tuple(str(name) for name in context) if context is not None else None,
        condition=condition,
        explain=bool(payload["explain"]),
        think=Think(str(payload["think"])),
        max_tokens=payload["max_tokens"],
        temperature=float(payload["temperature"]),
        extra=dict(payload["extra"]),
    )


def _row_to_column(row: sqlite3.Row) -> Column:
    return Column(
        id=str(row["id"]),
        project_id=str(row["project_id"]),
        name=str(row["name"]),
        position=int(row["position"]),
        archived=bool(row["archived"]),
    )


def _row_to_version(row: sqlite3.Row) -> ColumnVersion:
    return ColumnVersion(
        id=str(row["id"]),
        column_id=str(row["column_id"]),
        version=int(row["version"]),
        spec=decode_spec(str(row["spec"])),
        created_at=str(row["created_at"]),
    )


_SELECT_COLUMN = "SELECT id, project_id, name, position, archived FROM columns"
_SELECT_VERSION = "SELECT id, column_id, version, spec, created_at FROM column_versions"


def create_column(
    conn: sqlite3.Connection, project_id: str, name: str, position: int, spec: ColumnSpec
) -> ColumnVersion:
    """Create an output column and its first version (version 1).

    Raises ``sqlite3.IntegrityError`` when the project already has an active
    column with this name (the partial unique index).
    """
    column_id = new_id()
    version = ColumnVersion(
        id=new_id(), column_id=column_id, version=1, spec=spec, created_at=now()
    )
    with write(conn):
        conn.execute(
            "INSERT INTO columns (id, project_id, name, position, archived) VALUES (?, ?, ?, ?, 0)",
            (column_id, project_id, name, position),
        )
        _insert_version(conn, version)
    return version


def _insert_version(conn: sqlite3.Connection, version: ColumnVersion) -> None:
    conn.execute(
        "INSERT INTO column_versions (id, column_id, version, spec, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            version.id,
            version.column_id,
            version.version,
            encode_spec(version.spec),
            version.created_at,
        ),
    )


def edit_spec(conn: sqlite3.Connection, column_id: str, spec: ColumnSpec) -> ColumnVersion:
    """Editing a column creates a new version (max + 1).

    When the spec renames the column (``spec.name`` differs from the stored
    name), the ``columns`` row is renamed too — the review finding was that a
    rename left ``columns.name`` stale. A rename onto another *active* column's
    name raises ``sqlite3.IntegrityError`` (the partial unique index), and the
    transaction rolls back, so no half-renamed state survives.

    An unknown ``column_id`` raises ``sqlite3.IntegrityError`` (the foreign key
    on ``column_versions.column_id``), so no version is ever orphaned.
    """
    with write(conn):
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS max_version FROM column_versions WHERE column_id = ?",
            (column_id,),
        ).fetchone()
        if row is None:  # pragma: no cover — an aggregate always returns a row
            raise RuntimeError("aggregate query returned no row")
        conn.execute(
            "UPDATE columns SET name = ? WHERE id = ? AND name != ?",
            (spec.name, column_id, spec.name),
        )
        version = ColumnVersion(
            id=new_id(),
            column_id=column_id,
            version=int(row[0]) + 1,
            spec=spec,
            created_at=now(),
        )
        _insert_version(conn, version)
    return version


def get_column(conn: sqlite3.Connection, column_id: str) -> Column | None:
    row = conn.execute(f"{_SELECT_COLUMN} WHERE id = ?", (column_id,)).fetchone()
    return _row_to_column(row) if row is not None else None


def list_columns(
    conn: sqlite3.Connection, project_id: str, include_archived: bool = False
) -> list[Column]:
    sql = f"{_SELECT_COLUMN} WHERE project_id = ?"
    if not include_archived:
        sql += " AND archived = 0"
    sql += " ORDER BY position, id"
    return [_row_to_column(row) for row in conn.execute(sql, (project_id,))]


def set_archived(conn: sqlite3.Connection, column_id: str, archived: bool) -> None:
    """Archive (or restore) a column; archiving frees its name in the project."""
    with write(conn):
        conn.execute("UPDATE columns SET archived = ? WHERE id = ?", (int(archived), column_id))


def set_position(conn: sqlite3.Connection, column_id: str, position: int) -> None:
    """Move a column: the order of output columns decides what may depend on what."""
    with write(conn):
        conn.execute("UPDATE columns SET position = ? WHERE id = ?", (position, column_id))


def latest_version(conn: sqlite3.Connection, column_id: str) -> ColumnVersion | None:
    row = conn.execute(
        f"{_SELECT_VERSION} WHERE column_id = ? ORDER BY version DESC LIMIT 1", (column_id,)
    ).fetchone()
    return _row_to_version(row) if row is not None else None


def get_version(conn: sqlite3.Connection, version_id: str) -> ColumnVersion | None:
    row = conn.execute(f"{_SELECT_VERSION} WHERE id = ?", (version_id,)).fetchone()
    return _row_to_version(row) if row is not None else None


def list_versions(conn: sqlite3.Connection, column_id: str) -> list[ColumnVersion]:
    rows = conn.execute(
        f"{_SELECT_VERSION} WHERE column_id = ? ORDER BY version", (column_id,)
    ).fetchall()
    return [_row_to_version(row) for row in rows]
