"""``odt mcp`` and ``odt plan``."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from odt import planspec
from odt.engine import RunError
from odt.ingest import IngestError
from odt.mcp_server import jobs


def _mcp(args: argparse.Namespace) -> int:
    # imported here: no other command needs the SDK
    from odt.mcp_server.server import build_server

    build_server().run()
    return 0


def _problem_lines(problems: list[dict[str, str]]) -> str:
    return "\n".join(
        f"  {p['pointer'] or '/'}: {p['message']}\n    fix: {p['fix']}" for p in problems
    )


def _print_machines(machines: dict[str, Any]) -> None:
    for name in machines["used"]:
        print(f"  {name}: will be used")
    for excluded in machines["excluded"]:
        print(f"  {excluded['name']}: excluded: {excluded['reason']}")


def _names(columns: list[str]) -> str:
    return ", ".join(map(repr, columns))


def _print_skipped(skipped: list[dict[str, str]]) -> None:
    for item in skipped:
        print(f"  skipped {item['path']}: {item['reason']}")


def _print_preview(preview: dict[str, Any]) -> None:
    print(f"{preview['rows']} rows, at most {preview['calls']} model calls.")
    print(f"Input columns: {', '.join(preview['input_columns'])}")
    for column in preview["columns"]:
        spec = column["spec"]
        kind = "image" if "image" in spec["extra"] else spec["type"]
        print(f"\n== {column['name']} ({kind})")
        if column["note"]:
            print(f"({column['note']})")
        for message in column["messages"] or []:
            print(f"--- {message['role']}\n{message['content']}")
    if preview["machines"]["used"] or preview["machines"]["excluded"]:
        print("\nMachines:")
        _print_machines(preview["machines"])
    if preview["needs"]:
        print("\nModels each column needs:")
        for need in preview["needs"]:
            said = ", ".join(need["machines"]) or "no machine has it; the run will wait"
            models = " or ".join(need["models"])
            print(f"  {need['column']}, {need['role']}: {models}: {said}")
    _print_skipped(preview["skipped_files"])
    if preview["will_archive"]:
        names = _names(preview["will_archive"])
        print(f"\nNot in the plan: {names}. submit archives them only with --archive-unlisted.")


def _print_submitted(result: dict[str, Any]) -> None:
    run = result["run"]
    print(f"Project {result['project']['name']} ({result['project']['id']}).")
    if result["archived"]:
        print(f"Archived, as the plan does not list them: {_names(result['archived'])}.")
    for gold in result["gold"]:
        line = f"Gold of {gold['column']!r}: {gold['stored']} labels stored as {gold['source']}"
        if gold["kept_human"]:
            line += f", {gold['kept_human']} left as a person set them"
        if gold["rejected"]:
            line += f", {gold['rejected']} values do not fit the column"
        print(f"{line}.")
    for reference in result["references"]:
        how = "added" if reference["added"] else "attached already"
        print(
            f"Reference file {reference['filename']!r}: {how}, {reference['passages']} passages,"
            f" {reference['status']}."
        )
    if result["image_files"]:
        print(f"{result['image_files']} image files of the data are kept in the project.")
    if run is None:
        for warning in result["warnings"]:
            print(f"warning: {warning}")
        print("The plan has no run, so nothing was started.")
        return
    again = " (already there)" if result["existing"] else ""
    print(f"Run {run['number']} (id {run['id']}): {run['status']}, {result['cells']} cells{again}.")
    if run["wait_reason"]:
        print(f"Waiting: {run['wait_reason']}")
    _print_machines(result["machines"])
    _print_skipped(result["skipped_files"])
    for warning in result["warnings"]:
        print(f"warning: {warning}")
    print(f"Engine: {result['engine']}")


def _plan(args: argparse.Namespace) -> int:
    try:
        file = Path(args.file).expanduser().resolve()
        plan = jobs.read_plan(file)
        if args.action == "validate":
            result = jobs.validate(plan, file.parent, None)
        else:
            result = jobs.submit(plan, file.parent, None, archive_unlisted=args.archive_unlisted)
    except planspec.PlanError as error:
        result = {"ok": False, "problems": [vars(problem) for problem in error.problems]}
    except (jobs.JobError, RunError, IngestError, sqlite3.Error) as error:
        print(f"odt: {error}", file=sys.stderr)
        return 1
    ok = result.get("ok", True)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    elif not ok:
        print(
            f"odt: the plan cannot be used:\n{_problem_lines(result['problems'])}", file=sys.stderr
        )
    elif args.action == "validate":
        _print_preview(result["preview"])
    else:
        _print_submitted(result)
    return 0 if ok else 1


def add_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    mcp = subparsers.add_parser(
        "mcp", help="serve a coding agent on this computer (MCP over stdio)"
    )
    mcp.set_defaults(func=_mcp)
    plan = subparsers.add_parser("plan", help="validate or submit a PlanSpec file")
    actions = plan.add_subparsers(metavar="ACTION", dest="action", required=True)
    for name, said in (
        ("validate", "report what is wrong with a plan, or what it would do"),
        ("submit", "create the plan's project and start its run"),
    ):
        action = actions.add_parser(name, help=said, description=said)
        action.add_argument("file", help="a PlanSpec .json file")
        action.add_argument("--json", action="store_true", help="print JSON")
        if name == "submit":
            action.add_argument(
                "--archive-unlisted",
                action="store_true",
                help="archive the project's columns that the plan does not list",
            )
        action.set_defaults(func=_plan)
