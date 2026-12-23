"""Command groups of ``odt``, one module each.

The CLI calls ``register(subparsers)`` of every ``odt.commands.*`` module, so a
new command is a new file. A command's parser sets ``func``, which takes the
parsed arguments and returns the exit code. It raises :class:`CliError` (or a
``RunError`` or ``IngestError``) with a message for a person.

What more than one command needs is here.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import json
import pkgutil
import sqlite3
from collections.abc import Iterator
from typing import Any, TypeAlias

from odt.db import repo_projects
from odt.engine import open_database

Subparsers: TypeAlias = "argparse._SubParsersAction[argparse.ArgumentParser]"


class CliError(Exception):
    """A command that cannot be carried out. The message is for a person."""


@contextlib.contextmanager
def database() -> Iterator[sqlite3.Connection]:
    """The database of ``$ODT_DATA_DIR``, closed afterwards."""
    conn = open_database()
    try:
        yield conn
    finally:
        conn.close()


def print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def find_project(conn: sqlite3.Connection, ref: str) -> repo_projects.Project:
    """A project by id or by name."""
    found = repo_projects.get(conn, ref)
    if found is not None:
        return found
    named = [p for p in repo_projects.list_projects(conn) if p.name == ref]
    if len(named) == 1:
        return named[0]
    if named:
        ids = ", ".join(p.id for p in named)
        raise CliError(f"{len(named)} projects are called {ref!r}; use an id: {ids}")
    raise CliError(f"there is no project {ref!r}; see odt project list")


def register_all(subparsers: Subparsers) -> None:
    """Add every command module's parsers, by module name."""
    for name in sorted(info.name for info in pkgutil.iter_modules(__path__)):
        importlib.import_module(f"{__name__}.{name}").register(subparsers)
