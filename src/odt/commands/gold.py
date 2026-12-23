"""``odt gold``: the right answers of a column (§21). What is set here is a
person's."""

from __future__ import annotations

import argparse
import dataclasses
import sqlite3

from odt.commands import CliError, Subparsers, database, find_project, print_json
from odt.db import repo_columns, repo_gold, repo_projects, repo_runs
from odt.ingest import gold

#: The fewest characters of a run id that are accepted for it.
_ID_PREFIX = 6
#: Rejected labels printed one by one.
_LISTED = 20


def find_column(
    conn: sqlite3.Connection, project: repo_projects.Project, name: str
) -> repo_columns.Column:
    known = repo_columns.list_columns(conn, project.id)
    for column in known:
        if column.name == name:
            return column
    listed = ", ".join(c.name for c in known) or "none yet"
    raise CliError(f"{project.name!r} has no column {name!r}; its columns are: {listed}")


def _find_run(conn: sqlite3.Connection, project: repo_projects.Project, ref: str) -> str:
    found = [
        run.id
        for run in repo_runs.list_runs(conn, project.id)
        if run.id == ref or (len(ref) >= _ID_PREFIX and run.id.startswith(ref))
    ]
    if len(found) != 1:
        raise CliError(f"there is no run {ref!r} of {project.name!r}; see odt status")
    return found[0]


def _set(args: argparse.Namespace) -> int:
    with database() as conn:
        project = find_project(conn, args.project)
        column = find_column(conn, project, args.column)
        if args.file is not None:
            changes = gold.labels_from_file(conn, project.id, column.id, args.file)
        elif args.from_column is not None:
            changes = gold.labels_from_column(conn, project.id, column.id, args.from_column)
        else:
            run_id = _find_run(conn, project, args.from_run)
            changes = gold.labels_from_run(conn, project.id, column.id, run_id)
    changes = dataclasses.replace(  # a person reads these: rows count from 1
        changes,
        rejected=tuple(
            dataclasses.replace(item, row=item.row + 1) if isinstance(item.row, int) else item
            for item in changes.rejected
        ),
    )
    if args.json:
        print_json(dataclasses.asdict(changes))
    else:
        print(f"{changes.stored} labels stored for {column.name!r}.")
        if changes.skipped:
            print(f"{changes.skipped} had nothing to take (empty, or a rejected answer).")
        if changes.rejected:
            print(f"{len(changes.rejected)} were not stored:")
            for item in changes.rejected[:_LISTED]:
                print(f"  row {item.row}: {item.value!r}: {item.reason}")
            if len(changes.rejected) > _LISTED:
                print(f"  and {len(changes.rejected) - _LISTED} more (--json lists all)")
    return 1 if changes.rejected else 0


def _show(args: argparse.Namespace) -> int:
    with database() as conn:
        project = find_project(conn, args.project)
        column = find_column(conn, project, args.column)
        dataset = gold.current_dataset(conn, project.id)
        labels = repo_gold.list_labels(conn, column.id, dataset.id)
    if args.json:
        print_json([{"row": x.row_idx + 1, "value": x.value, "source": x.source} for x in labels])
        return 0
    agents = sum(x.source == "agent" for x in labels)
    print(
        f"{len(labels)} of {dataset.row_count} rows of {column.name!r} have a label"
        f" ({len(labels) - agents} by a person, {agents} by an agent)."
    )
    for label in labels:
        print(f"  {label.row_idx + 1}\t{label.source}\t{label.value}")
    return 0


def register(subparsers: Subparsers) -> None:
    parser = subparsers.add_parser("gold", help="set and show the right answers of a column")
    actions = parser.add_subparsers(metavar="ACTION", dest="action", required=True)
    for name, func, said in (
        ("set", _set, "store labels from a file, a data column or a run's reviews"),
        ("show", _show, "list the labels of the current data"),
    ):
        action = actions.add_parser(name, help=said, description=said)
        action.add_argument("project", help="name or id")
        action.add_argument("--column", required=True, help="the output column's name")
        action.add_argument("--json", action="store_true", help="print JSON")
        action.set_defaults(func=func)
        if name == "set":
            source = action.add_mutually_exclusive_group(required=True)
            source.add_argument(
                "--file",
                metavar="LABELS.CSV",
                help="columns row (from 1, as results and plans count) and value",
            )
            source.add_argument("--from-column", metavar="NAME", help="a data column")
            source.add_argument(
                "--from-run", metavar="RUN", help="the accepted and edited answers of a run"
            )
