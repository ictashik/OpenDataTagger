"""``odt images``: take a run's images out as a zip (DESIGN §22)."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from odt.commands import CliError, Subparsers, database, print_json
from odt.db import repo_projects, repo_runs
from odt.engine import default_data_dir
from odt.ingest.images import write_zip

#: The fewest characters of a run id that are accepted for it.
_ID_PREFIX = 6


def _find_run(conn: sqlite3.Connection, ref: str) -> repo_runs.Run:
    found = repo_runs.get_run(conn, ref)
    if found is not None:
        return found
    if len(ref) >= _ID_PREFIX:
        matches = [
            run
            for project in repo_projects.list_projects(conn)
            for run in repo_runs.list_runs(conn, project.id)
            if run.id.startswith(ref)
        ]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise CliError(f"{len(matches)} runs start with {ref!r}; give more of the id")
    raise CliError(f"there is no run {ref!r}; see odt status")


def _zip(args: argparse.Namespace) -> int:
    out = Path(args.out).expanduser()
    with database() as conn:
        run = _find_run(conn, args.run)
        try:
            handle = out.open("xb")
        except FileExistsError:
            raise CliError(f"{out} already exists; name another file or remove it") from None
        except OSError as error:
            raise CliError(f"cannot write {out}: {error.strerror}") from None
        try:
            with handle:
                found = write_zip(conn, default_data_dir(), handle, run_id=run.id)
        except BaseException:
            out.unlink(missing_ok=True)  # ours: "xb" made it
            raise
    if found.missing:
        print(
            f"odt: warning: {found.missing} image files are missing and were left out",
            file=sys.stderr,
        )
    if args.json:
        print_json({"file": str(out), "images": found.images, "missing": found.missing})
    else:
        print(f"Wrote {found.images} images to {out}.")
    return 0


def register(subparsers: Subparsers) -> None:
    parser = subparsers.add_parser("images", help="take generated images out")
    actions = parser.add_subparsers(metavar="ACTION", dest="action", required=True)
    said = "write a run's images and its CSV into one zip"
    action = actions.add_parser("zip", help=said, description=said)
    action.add_argument("run", help="run id, or its first characters")
    action.add_argument("--out", required=True, metavar="IMAGES.ZIP")
    action.add_argument("--json", action="store_true", help="print JSON")
    action.set_defaults(func=_zip)
