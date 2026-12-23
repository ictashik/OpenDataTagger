"""Health probes of hosts (DESIGN §8 discovery, §10 back to health, §15 trust).

The engine probes every enabled host on a timer; ``odt host add`` and
``odt host probe`` call :func:`probe_host` directly. A probe records what the
host reports. A host that does not answer marks its machines unhealthy.
"""

from __future__ import annotations

import asyncio
import ipaddress
import sqlite3
from dataclasses import dataclass
from urllib.parse import urlsplit

from odt.contracts import MachineInfo, Provider, ProviderError
from odt.db import repo_fleet as fleet
from odt.db import write
from odt.engine.runs import NotFoundError
from odt.providers import make_provider

PROBE_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class ProbeResult:
    """What one probe found."""

    host_id: str
    host_name: str
    ok: bool
    """The host answered. A router that answers may still report machines down."""
    machines: tuple[fleet.Machine, ...]
    """Every machine of the host as now recorded."""
    error: str | None


def make_host_provider(host: fleet.Host) -> Provider:
    """The provider for a host row."""
    slots = host.settings.get("max_concurrency", 1)
    return make_provider(
        host.kind,
        host.base_url,
        name=host.name,
        max_concurrency=slots if isinstance(slots, int) and slots > 0 else 1,
    )


def is_loopback_url(url: str) -> bool:
    """Whether a URL points at this computer. Names are not looked up."""
    try:
        hostname = urlsplit(url).hostname
        if hostname is None:
            return False
        return hostname == "localhost" or ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


async def discover(
    provider: Provider, *, timeout_s: float = PROBE_TIMEOUT_S
) -> tuple[list[MachineInfo], str | None]:
    """Ask a host what it has: ``(machines, None)`` or ``([], why not)``."""
    try:
        return await asyncio.wait_for(provider.probe(), timeout_s), None
    except ProviderError as error:
        return [], str(error)
    except TimeoutError:
        return [], f"timeout: no reply within {timeout_s:g} s"
    except Exception as error:  # a reply no provider expected must not stop the engine
        return [], f"probe failed: {type(error).__name__}"


def record_probe(
    conn: sqlite3.Connection, host_id: str, infos: list[MachineInfo], error: str | None
) -> ProbeResult | None:
    """Store a probe's findings. None when the host is gone.

    A new machine is untrusted, except the machine of an ``ollama`` host on a
    loopback address (§15). That is decided once, when it first appears: a
    person's later choice stands.
    """
    with write(conn):
        host = fleet.get_host(conn, host_id)
        if host is None:
            return None
        known = {machine.name for machine in fleet.list_machines(conn, host_id)}
        recorded = fleet.record_machines(conn, host_id, infos)
        if host.kind in ("ollama", "sd") and is_loopback_url(host.base_url):
            for machine in recorded:
                if machine.name not in known:
                    fleet.set_trusted(conn, machine.id, True)
        machines = tuple(fleet.list_machines(conn, host_id))
    return ProbeResult(host.id, host.name, error is None, machines, error)


async def probe_host(
    conn: sqlite3.Connection, host_id: str, *, timeout_s: float = PROBE_TIMEOUT_S
) -> ProbeResult:
    """Probe one host now and record it."""
    host = fleet.get_host(conn, host_id)
    if host is None:
        raise NotFoundError(f"no host with id {host_id}")
    infos, error = await discover(make_host_provider(host), timeout_s=timeout_s)
    result = record_probe(conn, host_id, infos, error)
    if result is None:
        raise NotFoundError(f"no host with id {host_id}")
    return result


async def probe_hosts(
    conn: sqlite3.Connection, *, timeout_s: float = PROBE_TIMEOUT_S
) -> list[ProbeResult]:
    """Probe every enabled host at once, so a preview without a running engine
    is not judging by old health."""
    hosts = [host for host in fleet.list_hosts(conn) if host.enabled]
    found = await asyncio.gather(
        *(discover(make_host_provider(host), timeout_s=timeout_s) for host in hosts)
    )
    results = [
        record_probe(conn, host.id, infos, error)
        for host, (infos, error) in zip(hosts, found, strict=True)
    ]
    return [result for result in results if result is not None]
