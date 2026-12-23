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
from datetime import datetime
from urllib.parse import urlsplit

from odt.db import repo_fleet
from odt.domain.chunking import lookup_of
from odt.domain.extra import ExtraError, image_of
from odt.domain.schedule import machine_closed
from odt.engine.runs import CHAT, HOST_KINDS, IMAGE, kinds_of, local_now
from odt.planspec.compiler import THIS_COMPUTER, Compiled
from odt.planspec.problems import Problem, pointer

#: The vectors of a lookup (§23): a kind of request only ollama machines take.
VECTORS = "vectors"
_HOSTS = {**HOST_KINDS, VECTORS: ("ollama",)}
_SERVERS = {
    CHAT: "a model server (an ollama or router host)",
    IMAGE: "an image server (an sd host)",
    VECTORS: "an ollama machine to make vectors",
}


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

    ``this_computer`` is the machines of ``ollama`` and ``sd`` hosts on a
    loopback address. A router on this computer passes work to other machines,
    so its machines never count.
    """
    if requested is None:
        return None, []
    inventory = _inventory(conn)
    if requested == THIS_COMPUTER:
        ids = frozenset(
            m.id
            for host, m in inventory
            if host.kind in ("ollama", "sd") and is_loopback(host.base_url)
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


def kinds_needed(compiled: Compiled) -> dict[str, list[str]]:
    """``kind of request -> the columns that make it``, as a run of the plan
    would."""
    found: dict[str, list[str]] = {}
    for spec in compiled.columns:
        for kind in kinds_of(spec):
            found.setdefault(kind, []).append(spec.name)
        try:
            looks_up = lookup_of(spec) is not None
        except ExtraError:  # reported with the column's settings
            looks_up = False
        if looks_up:
            found.setdefault(VECTORS, []).append(spec.name)
    return found


def wanted_models(
    compiled: Compiled, vector_model: str | None
) -> dict[str, tuple[str, ...]]:
    """What :func:`machine_choices` is to look for when the plan runs, as its
    keyword arguments. ``run.models`` are for the columns that write text; an
    image column names its own model, and those that check its pictures."""
    run_models = compiled.run.models if compiled.run else ()
    chat: list[str] = []
    pictures: list[str] = []
    for spec in compiled.columns:
        image = image_of(spec)
        if image is None:
            chat.extend(run_models)
            continue
        pictures.append(image.model)
        if image.check is not None:
            chat.extend(image.check.models)
    return {
        "models": tuple(dict.fromkeys(chat)),
        "image_models": tuple(dict.fromkeys(pictures)),
        "vector_models": () if vector_model is None else (vector_model,),
    }


def unserved(
    conn: sqlite3.Connection,
    compiled: Compiled,
    requested: frozenset[str] | None,
    allowed: Collection[str] | None,
) -> list[Problem]:
    """A kind of request the plan makes that none of the machines it narrows
    to could ever take: its run would wait for good, because only a person can
    widen a project's machines. Nothing when the plan narrows nothing."""
    remaining = narrow(allowed, requested) if requested else None
    if requested is None or not remaining or compiled.run is None:
        return []  # nothing narrowed, or said already
    here = compiled.run.machines == THIS_COMPUTER
    inventory = _inventory(conn)
    problems = []
    for kind, columns in kinds_needed(compiled).items():
        hosts = {m.id for host, m in inventory if host.kind in _HOSTS[kind]}
        if hosts & remaining:
            continue
        needs = f"column {', '.join(map(repr, columns))} needs one"
        if hosts & requested:
            message = f"the project allows none of these machines that is {_SERVERS[kind]}"
            fix = "only a person can widen what a project allows"
        elif here:
            message = f"ODT does not know of {_SERVERS[kind]} on this computer"
            kind_name = "sd" if kind == IMAGE else "ollama"
            fix = (
                "a person adds one on a loopback address: odt host add NAME"
                f" http://127.0.0.1:PORT --kind {kind_name}"
            )
        else:
            message = f"none of the machines named is {_SERVERS[kind]}"
            fix = "add one to run.machines"
        problems.append(Problem(pointer("run", "machines"), f"{message}, and {needs}", fix))
    return problems


def judging_moment(start_after: str | None) -> datetime | None:
    """When a run with this ``start_after`` would be judged: the start time
    when it is still to come, else None (now). A machine's hours decide
    whether it takes the work then (DESIGN §24)."""
    if start_after is None:
        return None
    moment = datetime.fromisoformat(start_after)
    return moment if moment > local_now() else None


def machine_choices(
    conn: sqlite3.Connection,
    *,
    models: Sequence[str],
    allowed: Collection[str] | None,
    requested: frozenset[str] | None,
    image_models: Sequence[str] = (),
    vector_models: Sequence[str] = (),
    moment: datetime | None = None,
) -> list[MachineChoice]:
    """Every known machine, with whether this run would use it and why not.
    ``models`` are the chat models; an ``sd`` machine is judged by
    ``image_models``, an ``ollama`` one by ``vector_models`` too. ``moment``
    is when the work would be sent, for a machine's hours; None: now."""
    wanted = {
        "ollama": {*models, *vector_models},
        "router": set(models),
        "sd": set(image_models),
    }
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
        elif (closed := machine_closed(machine.hours, moment or local_now())) is not None:
            reason = closed
        elif not wanted[host.kind]:
            reason = "no column asks anything of it"
        elif not wanted[host.kind] & set(machine.models):  # exact tags, as the engine matches
            has = ", ".join(machine.models) or "no model"
            reason = f"it does not have the model (it has {has})"
        name = f"{host.name}/{machine.name}"
        choices.append(MachineChoice(name, machine.id, not reason, reason))
    return sorted(choices, key=lambda choice: choice.name)
