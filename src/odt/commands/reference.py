"""``odt ref``: the files a column looks things up in (§23)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from odt.commands import CliError, Subparsers, database, find_project, print_json
from odt.db import repo_reference
from odt.domain.chunking import MAX_FILE_BYTES
from odt.engine import default_data_dir, engine_is_running
from odt.ingest.reference import add_reference, remove_reference

_NO_ENGINE = (
    "No engine is running, so the file is not indexed until you start one:"
    " odt engine (or odt serve)."
)


def _as_json(found: repo_reference.ReferenceFile) -> dict[str, object]:
    return {
        "id": found.id,
        "filename": found.filename,
        "size_bytes": found.size_bytes,
        "embedding_model": found.embedding_model,
        "status": found.status,
        "error": found.error,
        "passages": found.chunk_count,
        "indexed": found.embedded,
        "added_at": found.added_at,
    }


def _read(path: str) -> bytes:
    try:
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    except OSError as error:
        raise CliError(f"{path} cannot be read: {error.strerror}") from error
    return data


def _add(args: argparse.Namespace) -> int:
    data = _read(args.file)
    data_dir = default_data_dir()
    with database() as conn:
        project = find_project(conn, args.project)
        added = add_reference(
            conn, data_dir, project.id, Path(args.file).name, data, args.embedding_model
        )
    found = added.file
    if args.json:
        print_json(_as_json(found) | {"created": added.created})
    elif added.created:
        print(f"Added {found.filename!r} to {project.name!r}: {found.chunk_count} passages.")
    else:
        print(f"{found.filename!r} is attached already ({found.status}).")
    if found.status == "pending" and not engine_is_running(data_dir):
        print(_NO_ENGINE, file=sys.stderr)
    return 0


def _list(args: argparse.Namespace) -> int:
    with database() as conn:
        project = find_project(conn, args.project)
        files = repo_reference.list_files(conn, project.id)
    if args.json:
        print_json([_as_json(found) for found in files])
        return 0
    if not files:
        print(f"{project.name!r} has no reference files.")
        return 0
    for found in files:
        said = f"{found.status}, {found.embedded} of {found.chunk_count} passages indexed"
        error = f": {found.error}" if found.error else ""
        print(f"{found.id}  {found.filename}  {found.embedding_model}  {said}{error}")
    return 0


def _remove(args: argparse.Namespace) -> int:
    with database() as conn:
        project = find_project(conn, args.project)
        files = repo_reference.list_files(conn, project.id)
        found = next((f for f in files if args.file in (f.id, f.filename)), None)
        if found is None:
            listed = ", ".join(f.filename for f in files) or "none"
            raise CliError(
                f"{project.name!r} has no reference file {args.file!r}; its files are: {listed}"
            )
        remove_reference(conn, default_data_dir(), found.id)
    print(f"Removed {found.filename!r}: later runs of {project.name!r} do not use it.")
    return 0


def register(subparsers: Subparsers) -> None:
    parser = subparsers.add_parser("ref", help="the reference files a column looks things up in")
    actions = parser.add_subparsers(metavar="ACTION", dest="action", required=True)
    for name, func, said in (
        ("add", _add, "attach a .csv, .pdf, .txt or .md file to a project"),
        ("list", _list, "list a project's reference files and how far their index is"),
        ("remove", _remove, "detach a file, so that later runs do not use it"),
    ):
        action = actions.add_parser(name, help=said, description=said)
        action.add_argument("project", help="name or id")
        action.set_defaults(func=func)
        if name == "add":
            action.add_argument("file", help="the file to attach")
            action.add_argument(
                "--embedding-model",
                required=True,
                metavar="TAG",
                help="an embedding model an allowed ollama machine serves, one per project",
            )
        if name == "remove":
            action.add_argument("file", help="its name or id")
        if name != "remove":
            action.add_argument("--json", action="store_true", help="print JSON")
