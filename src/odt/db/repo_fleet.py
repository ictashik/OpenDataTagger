"""Hosts and machines repositories (DESIGN §4 concepts).

A host is something ODT sends requests to (``ollama`` or ``router``); a machine
is where work actually runs. Trust, drain and data rules apply to machines.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from odt.contracts import MachineInfo
from odt.db._common import dumps, new_id, now
from odt.db.connection import write


@dataclass(frozen=True)
class Host:
    id: str
    name: str
    kind: str
    base_url: str
    settings: dict[str, Any]
    enabled: bool
    created_at: str


@dataclass(frozen=True)
class Machine:
    id: str
    host_id: str
    name: str
    trusted: bool
    drained: bool
    healthy: bool
    slots: int
    models: tuple[str, ...]
    context_length: int | None
    version: str | None
    seen_at: str | None
    hours: str | None = None
    """When it may take work (§24): a JSON list of windows, None for any time."""


def _row_to_host(row: sqlite3.Row) -> Host:
    return Host(
        id=str(row["id"]),
        name=str(row["name"]),
        kind=str(row["kind"]),
        base_url=str(row["base_url"]),
        settings=dict(json.loads(row["settings"])),
        enabled=bool(row["enabled"]),
        created_at=str(row["created_at"]),
    )


def _row_to_machine(row: sqlite3.Row) -> Machine:
    return Machine(
        id=str(row["id"]),
        host_id=str(row["host_id"]),
        name=str(row["name"]),
        trusted=bool(row["trusted"]),
        drained=bool(row["drained"]),
        healthy=bool(row["healthy"]),
        slots=int(row["slots"]),
        models=tuple(str(model) for model in json.loads(row["models"])),
        context_length=int(row["context_length"]) if row["context_length"] is not None else None,
        version=str(row["version"]) if row["version"] is not None else None,
        seen_at=str(row["seen_at"]) if row["seen_at"] is not None else None,
        hours=str(row["hours"]) if row["hours"] is not None else None,
    )


_SELECT_HOST = "SELECT id, name, kind, base_url, settings, enabled, created_at FROM hosts"
_SELECT_MACHINE = (
    "SELECT id, host_id, name, trusted, drained, healthy, slots, models,"
    " context_length, version, seen_at, hours FROM machines"
)


def add_host(
    conn: sqlite3.Connection,
    name: str,
    kind: str,
    base_url: str,
    settings: dict[str, Any] | None = None,
) -> Host:
    """Insert a host. A ``kind`` outside ('ollama','router','sd') raises
    ``sqlite3.IntegrityError`` (CHECK constraint)."""
    host = Host(
        id=new_id(),
        name=name,
        kind=kind,
        base_url=base_url,
        settings=settings or {},
        enabled=True,
        created_at=now(),
    )
    with write(conn):
        conn.execute(
            "INSERT INTO hosts (id, name, kind, base_url, settings, enabled, created_at)"
            " VALUES (?, ?, ?, ?, ?, 1, ?)",
            (host.id, host.name, host.kind, host.base_url, dumps(host.settings), host.created_at),
        )
    return host


def get_host(conn: sqlite3.Connection, host_id: str) -> Host | None:
    row = conn.execute(f"{_SELECT_HOST} WHERE id = ?", (host_id,)).fetchone()
    return _row_to_host(row) if row is not None else None


def get_host_by_name(conn: sqlite3.Connection, name: str) -> Host | None:
    row = conn.execute(f"{_SELECT_HOST} WHERE name = ?", (name,)).fetchone()
    return _row_to_host(row) if row is not None else None


def list_hosts(conn: sqlite3.Connection) -> list[Host]:
    return [_row_to_host(row) for row in conn.execute(f"{_SELECT_HOST} ORDER BY name")]


def update_host(
    conn: sqlite3.Connection,
    host_id: str,
    *,
    base_url: str | None = None,
    settings: dict[str, Any] | None = None,
    enabled: bool | None = None,
) -> Host | None:
    assignments: list[str] = []
    params: list[object] = []
    if base_url is not None:
        assignments.append("base_url = ?")
        params.append(base_url)
    if settings is not None:
        assignments.append("settings = ?")
        params.append(dumps(settings))
    if enabled is not None:
        assignments.append("enabled = ?")
        params.append(int(enabled))
    if not assignments:
        return get_host(conn, host_id)
    params.append(host_id)
    with write(conn):
        conn.execute(f"UPDATE hosts SET {', '.join(assignments)} WHERE id = ?", params)
    return get_host(conn, host_id)


def delete_host(conn: sqlite3.Connection, host_id: str) -> None:
    """Delete a host; its machines cascade."""
    with write(conn):
        conn.execute("DELETE FROM hosts WHERE id = ?", (host_id,))


def record_machines(
    conn: sqlite3.Connection, host_id: str, infos: Sequence[MachineInfo], seen_at: str | None = None
) -> list[Machine]:
    """Upsert the machines a probe found, matched on (host_id, name).

    Existing machines keep their id, ``trusted`` and ``drained`` flags: a probe
    updates what is observable (healthy, slots, models, context, version), not
    the operator's trust decisions. Unknown machines are inserted untrusted.

    A machine the probe did not report is unhealthy: the report is the machine's
    whole truth, and a machine that dropped out of it must not keep receiving
    work on the strength of an older probe (review finding). Its ``seen_at``
    stays as it was, so callers can age it out. An empty report marks every
    machine of the host unhealthy, for the same reason.
    """
    seen_at = seen_at or now()
    result: list[Machine] = []
    with write(conn):
        reported: list[str] = []
        for info in infos:
            reported.append(info.name)
            row = conn.execute(
                "SELECT id FROM machines WHERE host_id = ? AND name = ?", (host_id, info.name)
            ).fetchone()
            if row is None:
                machine_id = new_id()
                conn.execute(
                    "INSERT INTO machines (id, host_id, name, trusted, drained, healthy, slots,"
                    " models, context_length, version, seen_at)"
                    " VALUES (?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?)",
                    (
                        machine_id,
                        host_id,
                        info.name,
                        int(info.healthy),
                        info.slots,
                        dumps(list(info.models)),
                        info.context_length,
                        info.version,
                        seen_at,
                    ),
                )
            else:
                machine_id = str(row[0])
                conn.execute(
                    "UPDATE machines SET healthy = ?, slots = ?, models = ?, context_length = ?,"
                    " version = ?, seen_at = ? WHERE id = ?",
                    (
                        int(info.healthy),
                        info.slots,
                        dumps(list(info.models)),
                        info.context_length,
                        info.version,
                        seen_at,
                        machine_id,
                    ),
                )
            machine = get_machine(conn, machine_id)
            if machine is None:  # pragma: no cover — the write above guarantees the row
                raise RuntimeError(f"machine {machine_id!r} vanished mid-transaction")
            result.append(machine)
        # Machines the host had but the probe did not report go unhealthy. The
        # IN list is sized by the probe's own report — machines per host, never
        # by rows or cells.
        if reported:
            placeholders = ", ".join("?" for _ in reported)
            conn.execute(
                f"UPDATE machines SET healthy = 0 WHERE host_id = ?"
                f" AND name NOT IN ({placeholders})",
                (host_id, *reported),
            )
        else:
            conn.execute("UPDATE machines SET healthy = 0 WHERE host_id = ?", (host_id,))
    return result


def get_machine(conn: sqlite3.Connection, machine_id: str) -> Machine | None:
    row = conn.execute(f"{_SELECT_MACHINE} WHERE id = ?", (machine_id,)).fetchone()
    return _row_to_machine(row) if row is not None else None


def list_machines(
    conn: sqlite3.Connection, host_id: str | None = None, trusted: bool | None = None
) -> list[Machine]:
    sql = f"{_SELECT_MACHINE} WHERE 1 = 1"
    params: list[object] = []
    if host_id is not None:
        sql += " AND host_id = ?"
        params.append(host_id)
    if trusted is not None:
        sql += " AND trusted = ?"
        params.append(int(trusted))
    sql += " ORDER BY host_id, name"
    return [_row_to_machine(row) for row in conn.execute(sql, params)]


def set_trusted(conn: sqlite3.Connection, machine_id: str, trusted: bool) -> None:
    with write(conn):
        conn.execute("UPDATE machines SET trusted = ? WHERE id = ?", (int(trusted), machine_id))


def set_drained(conn: sqlite3.Connection, machine_id: str, drained: bool) -> None:
    with write(conn):
        conn.execute("UPDATE machines SET drained = ? WHERE id = ?", (int(drained), machine_id))


def set_hours(conn: sqlite3.Connection, machine_id: str, hours: str | None) -> None:
    """When the machine may take new work (§24), as ``schedule.encode_hours``
    writes it; None for any time. A person's setting: a probe leaves it."""
    with write(conn):
        conn.execute("UPDATE machines SET hours = ? WHERE id = ?", (hours, machine_id))


def set_healthy(conn: sqlite3.Connection, machine_id: str, healthy: bool) -> None:
    """A health probe result; ``seen_at`` is stamped so callers can age out."""
    with write(conn):
        conn.execute(
            "UPDATE machines SET healthy = ?, seen_at = ? WHERE id = ?",
            (int(healthy), now(), machine_id),
        )
