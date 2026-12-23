"""``odt arena``: compare models on the same rows, and score them (§21)."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import sys

from odt.commands import CliError, Subparsers, database, find_project, print_json
from odt.commands.gold import find_column
from odt.engine import arena, engine_is_running, probe_hosts, run_summary

_DESCRIPTION = (
    "compare models on a column: odt arena PROJECT --column NAME --model A --model B;"
    " later, odt arena report ID"
)


def _number(value: float | None, pattern: str = "{:.2f}") -> str:
    return "-" if value is None else pattern.format(value)


def _duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    minutes = round(seconds / 60)
    if minutes >= 60:
        return f"{minutes // 60} h {minutes % 60} min"
    return f"{minutes} min" if minutes >= 1 else f"{round(seconds)} s"


def _print_table(headers: list[str], lines: list[list[str]]) -> None:
    widths = [max(len(line[i]) for line in [headers, *lines]) for i in range(len(headers))]
    for line in [headers, *lines]:
        padded = (value.ljust(width) for value, width in zip(line, widths, strict=True))
        print("  ".join(padded).rstrip())


def _print_report(report: arena.Report) -> None:
    what = "a comparison, without gold" if report.comparison else "scored against gold"
    print(f"Arena {report.id}: column {report.column!r}, {report.rows} rows, {what}.")
    cost = [
        [
            c.label,
            c.status,
            f"{c.done}/{c.total}",
            str(c.failed),
            str(c.flagged),
            _number(c.seconds_per_cell),
            _duration(c.projected_seconds),
        ]
        for c in report.contenders
    ]
    _print_table(
        ["CONTENDER", "STATUS", "DONE", "FAILED", "FLAGGED", "S/CELL", "ALL ROWS"], cost
    )
    for source, count, title in (
        ("human", report.human_gold, "Accuracy against {} labels by people"),
        ("agent", report.agent_gold, "Agreement with {} labels by an agent (not accuracy)"),
    ):
        if not count:
            continue
        print(f"\n{title.format(count)}:")
        lines = []
        for contender in report.contenders:
            score = getattr(contender, source)
            low, high = score.interval
            lines.append(
                [
                    contender.label,
                    f"{score.accuracy:.1%}",
                    f"{low:.1%} to {high:.1%}",
                    _number(score.kappa),
                    f"{score.correct}/{score.n}",
                ]
                + ([_number(score.mae, "{:.3g}")] if report.type == "number" else [])
            )
        headers = ["CONTENDER", "ACCURACY", "95% INTERVAL", "KAPPA", "CORRECT"]
        _print_table(headers + (["MAE"] if report.type == "number" else []), lines)
    waiting = [c for c in report.contenders if c.wait_reason]
    for contender in waiting:
        print(f"{contender.label} is waiting: {contender.wait_reason}")


def _wait(args: argparse.Namespace, run_ids: list[str]) -> None:
    from odt import cli  # it registers this module, so not at import time

    with database() as conn:
        for run_id in run_ids:
            asyncio.run(cli._wait(conn, run_id))
            if run_summary(conn, run_id).status in ("running", "waiting"):
                return  # stopped by a person: do not wait for the rest


def _arena(args: argparse.Namespace) -> int:
    said = sys.stderr if args.json else sys.stdout
    if args.project == "report":
        if args.arena is None:
            raise CliError("which arena? odt arena report ID")
        with database() as conn:
            report = arena.report(conn, args.arena)
    else:
        if args.arena is not None:
            raise CliError(f"unexpected argument {args.arena!r}")
        if not args.column or not args.model:
            raise CliError("give --column, and --model once per model")
        with database() as conn:
            project = find_project(conn, args.project)
            column = find_column(conn, project, args.column)
            if not engine_is_running():
                asyncio.run(probe_hosts(conn))
            made = arena.create_arena(
                conn,
                project.id,
                column.id,
                [arena.Contender((model,)) for model in args.model],
                rows=args.rows,
            )
            print(
                f"Arena {made.arena.id}: {len(made.runs)} contenders on"
                f" {len(made.arena.rows)} rows.",
                file=said,
                flush=True,
            )
        if args.wait:
            _wait(args, [run.run_id for run in made.runs])
        with database() as conn:
            report = arena.report(conn, made.arena.id)
    if args.json:
        print_json(dataclasses.asdict(report))
    else:
        _print_report(report)
    if not report.finished and not engine_is_running():
        print(
            "No engine is running, so nothing will be worked on until you start one:"
            " odt engine (or odt serve).",
            file=said,
        )
    return 0


def register(subparsers: Subparsers) -> None:
    parser = subparsers.add_parser("arena", help=_DESCRIPTION, description=_DESCRIPTION)
    parser.add_argument("project", help="name or id, or the word report")
    parser.add_argument("arena", nargs="?", help="after report: the arena's id")
    parser.add_argument("--column", help="the output column to compare on")
    parser.add_argument("--model", action="append", help="a contender; may be given again")
    parser.add_argument("--rows", type=int, help="how many rows (required without gold)")
    parser.add_argument("--wait", action="store_true", help="wait until every contender ends")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.set_defaults(func=_arena)
