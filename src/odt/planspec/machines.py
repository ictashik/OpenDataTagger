"""Which machines a plan's run could use (PLANSPEC §5, DESIGN I4).

A plan only narrows: what it asks for is intersected with what the project
already allows, and trust is never granted here. Machine data comes from the
database; nothing is probed and no name is resolved.
"""

from __future__ import annotations

import ipaddress
import sqlite3
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from odt.db import repo_fleet
from odt.planspec.compiler import THIS_COMPUTER
from odt.planspec.problems import Problem, pointer


@dataclass(frozen=True)
class MachineChoice:
    """``eligible``: it would take the run's work now. ``reason`` says why not."""

    name: str  # host/machine
    machine_id: str
    eligible: bool
    reason: str = ""


def is_loopback(url: str) -> bool:
    host = urlsplit(url).hostname
    if host is None:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _inventory(conn: sqlite3.Connection) -> list[tuple[repo_fleet.Host, repo_fleet.Machine]]:
    hosts = {host.id: host for host in repo_fleet.list_hosts(conn)}
    return [(hosts[m.host_id], m) for m in repo_fleet.list_machines(conn)]


def requested_ids(
    conn: sqlite3.Connection, requested: str | Sequence[str] | None
) -> tuple[frozenset[str] | None, list[Problem]]:
    """The machine ids ``run.machines`` names; None when it names none.

    ``this_computer`` is the machines of ``ollama`` hosts on a loopback
    address. A router on this computer passes work to other machines, so its
    machines never count.
    """
    if requested is None:
        return None, []
    inventory = _inventory(conn)
    if requested == THIS_COMPUTER:
        ids = frozenset(
            m.id for host, m in inventory if host.kind == "ollama" and is_loopback(host.base_url)
        )
        if ids:
            return ids, []
        return ids, [
            Problem(
                pointer("run", "machines"),
                "ODT knows no machine on this computer",
                "a person adds one: odt host add local http://127.0.0.1:11434 --kind ollama",
            )
        ]
    by_name = {f"{host.name}/{machine.name}": machine.id for host, machine in inventory}
    found: set[str] = set()
    problems = []
    for place, name in enumerate(requested):
        if name in by_name:
            found.add(by_name[name])
        else:
            known = ", ".join(sorted(by_name)) or "none yet"
            problems.append(
                Problem(
                    pointer("run", "machines", place),
                    f"there is no machine {name!r}",
                    f"the machines are: {known}",
                )
            )
    return frozenset(found), problems


def narrow(
    allowed: Collection[str] | None, requested: frozenset[str] | None
) -> frozenset[str] | None:
    """The machines a project allows after a plan asked for ``requested``;
    None means every trusted machine."""
    if requested is None:
        return None if allowed is None else frozenset(allowed)
    return requested if allowed is None else requested & frozenset(allowed)


def machine_choices(
    conn: sqlite3.Connection,
    *,
    models: Sequence[str],
    allowed: Collection[str] | None,
    requested: frozenset[str] | None,
) -> list[MachineChoice]:
    """Every known machine, with whether this run would use it and why not."""
    choices = []
    for host, machine in _inventory(conn):
        reason = ""
        if requested is not None and machine.id not in requested:
            reason = "the plan's run.machines leaves it out"
        elif allowed is not None and machine.id not in allowed:
            reason = "the project does not allow it"
        elif not host.enabled:
            reason = "its host is disabled"
        elif not machine.trusted:
            reason = "not trusted: a person runs odt machine trust"
        elif machine.drained:
            reason = "drained"
        elif not machine.healthy:
            reason = "not responding at the last probe"
        elif not set(models) & set(machine.models):  # exact tags, as the engine matches
            has = ", ".join(machine.models) or "no model"
            reason = f"it does not have the model (it has {has})"
        name = f"{host.name}/{machine.name}"
        choices.append(MachineChoice(name, machine.id, not reason, reason))
    return sorted(choices, key=lambda choice: choice.name)
