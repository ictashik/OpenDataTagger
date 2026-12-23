"""Hosts and machines (§11). Only a signed-in person sets an address (§15)."""

from __future__ import annotations

import asyncio
import sqlite3
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Response

from odt.api import models
from odt.api.deps import State
from odt.api.views import host_out, machine_out
from odt.db import repo_fleet, write
from odt.domain import schedule
from odt.engine import probe_host
from odt.engine.health import is_loopback_url

router = APIRouter(tags=["hosts"])


def _base_url(value: str) -> str:
    url = value.strip().rstrip("/")
    try:
        parts = urlsplit(url)
        parts.port  # raises for a port that is not a number
    except ValueError as error:
        raise HTTPException(422, "that is not a URL") from error
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise HTTPException(422, "the address must start with http:// or https:// and name a host")
    if parts.username is not None or parts.password is not None:
        raise HTTPException(422, "do not put a user name or password in the address")
    if parts.query or parts.fragment or any(ch.isspace() for ch in url):
        raise HTTPException(422, "the address cannot have a query, a fragment or spaces")
    return url


def _host_or_404(conn: sqlite3.Connection, host_id: str) -> repo_fleet.Host:
    host = repo_fleet.get_host(conn, host_id)
    if host is None:
        raise HTTPException(404, "no such host")
    return host


def _hours(windows: list[models.WindowIn] | None) -> str | None:
    if windows is None:
        return None
    try:
        return schedule.encode_hours(
            schedule.windows_of([w.model_dump(by_alias=True) for w in windows])
        )
    except schedule.ScheduleError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/hosts")
def list_hosts(state: State) -> list[models.HostOut]:
    with state.db(readonly=True) as conn:
        return [host_out(conn, host) for host in repo_fleet.list_hosts(conn)]


@router.post("/hosts", status_code=201)
def add_host(body: models.HostIn, state: State) -> models.HostOut:
    """Adds the host without contacting it; probe it to find its machines."""
    name = body.name.strip()
    if not name or "/" in name:
        raise HTTPException(422, "a host needs a name without “/”")
    url = _base_url(body.base_url)
    with state.db() as conn, write(conn):
        if repo_fleet.get_host_by_name(conn, name) is not None:
            raise HTTPException(409, f"there is already a host called {name!r}")
        host = repo_fleet.add_host(
            conn, name, body.kind, url, {"max_concurrency": body.max_concurrency}
        )
        return host_out(conn, host)


@router.patch("/hosts/{host_id}")
def patch_host(host_id: str, body: models.HostPatch, state: State) -> models.HostOut:
    """A new address that is not on this computer loses the machines' trust:
    trust was given to what answered at the old one (I4)."""
    url = None if body.base_url is None else _base_url(body.base_url)
    with state.db() as conn, write(conn):
        host = _host_or_404(conn, host_id)
        if (
            url is not None
            and url != host.base_url
            and not (host.kind in ("ollama", "sd") and is_loopback_url(url))
        ):
            for machine in repo_fleet.list_machines(conn, host_id):
                repo_fleet.set_trusted(conn, machine.id, False)
        settings = None
        if body.max_concurrency is not None:
            settings = {**host.settings, "max_concurrency": body.max_concurrency}
        repo_fleet.update_host(conn, host_id, base_url=url, settings=settings, enabled=body.enabled)
        return host_out(conn, _host_or_404(conn, host_id))


@router.delete("/hosts/{host_id}", status_code=204, response_class=Response)
def delete_host(host_id: str, state: State) -> None:
    with state.db() as conn, write(conn):
        _host_or_404(conn, host_id)
        repo_fleet.delete_host(conn, host_id)


@router.post("/hosts/{host_id}/probe")
def probe(host_id: str, state: State) -> models.ProbeOut:
    """Ask the host what it has and record its machines."""
    with state.db() as conn:
        # On this worker thread, with a loop of its own: the connection belongs
        # to the thread, and the database must not stall the server's loop.
        result = asyncio.run(probe_host(conn, host_id))
        host = host_out(conn, _host_or_404(conn, host_id))
    return models.ProbeOut(ok=result.ok, error=result.error, host=host)


@router.patch("/machines/{machine_id}")
def patch_machine(machine_id: str, body: models.MachinePatch, state: State) -> models.MachineOut:
    with state.db() as conn, write(conn):
        if repo_fleet.get_machine(conn, machine_id) is None:
            raise HTTPException(404, "no such machine")
        if body.trusted is not None:
            repo_fleet.set_trusted(conn, machine_id, body.trusted)
        if body.drained is not None:
            repo_fleet.set_drained(conn, machine_id, body.drained)
        if "hours" in body.model_fields_set:  # a person's alone to set (§24)
            repo_fleet.set_hours(conn, machine_id, _hours(body.hours))
        machine = repo_fleet.get_machine(conn, machine_id)
        assert machine is not None
        return machine_out(machine)
