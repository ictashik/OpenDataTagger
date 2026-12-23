"""The ``odt`` command line (DESIGN §12).

Commands only read or change the database; the engine does the work. ``host
add``, ``host probe``, ``bench`` and ``run`` (when no engine is running) also
probe hosts, ``bench`` sends made-up cells of its own, and ``engine`` and
``run --wait`` run the engine itself. ``serve`` belongs to ``odt.api.serve``.

The exit code is 0 only on success, 1 on a failure and 2 on a usage error.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import importlib
import logging
import signal
import sqlite3
import sys
from collections.abc import Callable, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import urlsplit

from odt.commands import CliError, Subparsers, register_all
from odt.commands import database as _database
from odt.commands import find_project as _find_project
from odt.commands import print_json as _print_json
from odt.commands.gold import find_column
from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_datasets, repo_fleet, repo_projects, repo_runs, write
from odt.domain import schedule
from odt.engine import (
    Engine,
    EngineBusy,
    ProbeResult,
    RunError,
    RunPreview,
    RunSummary,
    create_run,
    default_data_dir,
    engine_is_running,
    pause_run,
    preview_run,
    probe_host,
    probe_hosts,
    resume_run,
    retry_failed,
    run_summary,
    stop_run,
)
from odt.engine import runs as engine_runs
from odt.engine.bench import DEFAULT_CELLS, MachineBench, as_json, run_bench
from odt.ingest import (
    FORMATS,
    IngestError,
    export_run,
    import_v1,
    read_config,
    read_table,
    store_table,
)
from odt.mcp_server.commands import add_parsers as add_agent_parsers

_DESCRIPTION = (
    "OpenDataTagger v2: fill columns of a CSV using language models on your own machines."
)

#: How often ``run --wait`` looks at the run.
FOLLOW_S = 1.0
#: The fewest characters of a run id that are accepted for it.
_ID_PREFIX = 6
_ACTIVE = ("running", "waiting")
_NO_ENGINE = (
    "No engine is running, so nothing will be worked on until you start one:"
    " odt engine (or odt serve)."
)


# --- small things -------------------------------------------------------------


def _table(headers: Sequence[str], rows: Sequence[Sequence[object]], out: TextIO) -> None:
    cells = [[str(value) for value in row] for row in rows]
    widths = [max(len(line[i]) for line in [list(headers), *cells]) for i in range(len(headers))]
    for line in [list(headers), *cells]:
        padded = (value.ljust(width) for value, width in zip(line, widths, strict=True))
        print("  ".join(padded).rstrip(), file=out)


def _yes(flag: bool) -> str:
    return "yes" if flag else "no"


def _positive(text: str) -> int:
    try:
        number = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


# --- finding what a person named ----------------------------------------------


def _find_host(conn: sqlite3.Connection, name: str) -> repo_fleet.Host:
    host = repo_fleet.get_host_by_name(conn, name)
    if host is None:
        raise CliError(f"there is no host called {name!r}; see odt host list")
    return host


def _find_machine(conn: sqlite3.Connection, label: str) -> repo_fleet.Machine:
    hosts = {host.id: host.name for host in repo_fleet.list_hosts(conn)}
    known = {f"{hosts[m.host_id]}/{m.name}": m for m in repo_fleet.list_machines(conn)}
    if label not in known:
        listed = ", ".join(sorted(known)) or "none yet"
        raise CliError(f"there is no machine {label!r} (HOST/MACHINE); the machines are: {listed}")
    return known[label]


def _all_runs(conn: sqlite3.Connection) -> list[repo_runs.Run]:
    return [
        run
        for project in repo_projects.list_projects(conn)
        for run in repo_runs.list_runs(conn, project.id)
    ]


def _find_run(conn: sqlite3.Connection, ref: str) -> repo_runs.Run:
    found = repo_runs.get_run(conn, ref)
    if found is not None:
        return found
    if len(ref) >= _ID_PREFIX:
        matches = [run for run in _all_runs(conn) if run.id.startswith(ref)]
        if len(matches) == 1:
            return matches[0]
        if matches:
            raise CliError(f"{len(matches)} runs start with {ref!r}; give more of the id")
    raise CliError(f"there is no run {ref!r}; see odt status")


# --- hosts and machines -------------------------------------------------------


def _machine_json(machine: repo_fleet.Machine) -> dict[str, Any]:
    value = dataclasses.asdict(machine)
    del value["id"], value["host_id"]
    with contextlib.suppress(schedule.ScheduleError):  # as JSON, not as text in it
        windows = schedule.decode_hours(machine.hours)
        value["hours"] = None if windows is None else [w.as_json() for w in windows]
    return value


def _host_json(host: repo_fleet.Host, machines: Sequence[repo_fleet.Machine]) -> dict[str, Any]:
    return {
        "name": host.name,
        "kind": host.kind,
        "url": host.base_url,
        "enabled": host.enabled,
        "settings": host.settings,
        "machines": [_machine_json(machine) for machine in machines],
    }


def _machine_table(
    pairs: Sequence[tuple[repo_fleet.Host, repo_fleet.Machine | None]], out: TextIO
) -> None:
    rows: list[list[object]] = []
    for host, machine in pairs:
        if machine is None:
            rows.append([f"{host.name}/?", host.kind, "-", "-", "-", "-", "(never answered)"])
            continue
        rows.append(
            [
                f"{host.name}/{machine.name}",
                host.kind,
                _yes(machine.trusted),
                _yes(machine.healthy),
                _yes(machine.drained),
                machine.slots,
                ", ".join(machine.models) or "none",
            ]
        )
    _table(["MACHINE", "KIND", "TRUSTED", "HEALTHY", "DRAINED", "SLOTS", "MODELS"], rows, out)


def _check_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        hostname, user = parts.hostname, parts.username
    except ValueError:
        hostname, user, parts = None, None, urlsplit("")
    if parts.scheme not in ("http", "https") or not hostname:
        raise CliError("the URL must look like http://ADDRESS:PORT")
    if user is not None or parts.password is not None:
        raise CliError("a URL with a user name or password is not accepted; it would be stored")
    return url.rstrip("/")


def _report_probe(host: repo_fleet.Host, result: ProbeResult, *, as_json: bool, done: str) -> int:
    if as_json:
        _print_json(_host_json(host, result.machines) | {"ok": result.ok, "error": result.error})
    else:
        count = len(result.machines)
        print(f"{done} {host.name} ({host.kind}).")
        if result.ok:
            print(f"It answered: {count} machine{'' if count == 1 else 's'}.")
        if result.machines:
            _machine_table([(host, machine) for machine in result.machines], sys.stdout)
        for machine in result.machines:
            if not machine.trusted:
                print(
                    f"Not trusted, so it receives no data: odt machine trust"
                    f" {host.name}/{machine.name}"
                )
    if not result.ok:
        print(
            f"odt: {host.name} did not answer: {result.error}\n"
            f"It is saved. When it is up: odt host probe {host.name}",
            file=sys.stderr,
        )
        return 1
    return 0


def _host_add(args: argparse.Namespace) -> int:
    name = str(args.name).strip()
    if not name or "/" in name:
        raise CliError("a host name must not be empty or contain '/'")
    url = _check_url(args.url)
    if args.slots is not None and args.kind == "router":
        raise CliError("--slots is for ollama and sd hosts; a router reports its own")
    settings = {} if args.slots is None else {"max_concurrency": args.slots}
    with _database() as conn:
        with write(conn):
            existing = repo_fleet.get_host_by_name(conn, name)
            if existing is not None:
                if repo_fleet.list_machines(conn, existing.id):
                    raise CliError(f"there is already a host called {name!r}; see odt host list")
                # it never answered, so this is how a mistyped URL is put right
                repo_fleet.delete_host(conn, existing.id)
            host = repo_fleet.add_host(conn, name, args.kind, url, settings)
        result = asyncio.run(probe_host(conn, host.id))
    return _report_probe(host, result, as_json=args.json, done="Added host")


def _host_probe(args: argparse.Namespace) -> int:
    with _database() as conn:
        host = _find_host(conn, args.name)
        result = asyncio.run(probe_host(conn, host.id))
    return _report_probe(host, result, as_json=args.json, done="Probed host")


def _host_list(args: argparse.Namespace) -> int:
    with _database() as conn:
        found = [
            (host, repo_fleet.list_machines(conn, host.id)) for host in repo_fleet.list_hosts(conn)
        ]
    if args.json:
        _print_json([_host_json(host, machines) for host, machines in found])
    elif not found:
        print("No hosts. Add one: odt host add NAME URL --kind ollama|router|sd")
    else:
        pairs: list[tuple[repo_fleet.Host, repo_fleet.Machine | None]] = []
        for host, machines in found:
            shown: Sequence[repo_fleet.Machine | None] = machines or [None]
            pairs.extend((host, machine) for machine in shown)
        _machine_table(pairs, sys.stdout)
        print()
        _table(["HOST", "URL"], [[host.name, host.base_url] for host, _ in found], sys.stdout)
    return 0


_MACHINE_ACTIONS: dict[str, tuple[Callable[[sqlite3.Connection, str, bool], None], bool, str]] = {
    "trust": (repo_fleet.set_trusted, True, "trusted: it may now receive row data"),
    "untrust": (repo_fleet.set_trusted, False, "not trusted: it receives no more data"),
    "drain": (repo_fleet.set_drained, True, "drained: it takes no new work"),
    "resume": (repo_fleet.set_drained, False, "resumed: it takes work again"),
}


def _machine_change(args: argparse.Namespace) -> int:
    change, value, said = _MACHINE_ACTIONS[args.action]
    with _database() as conn:
        machine = _find_machine(conn, args.machine)
        change(conn, machine.id, value)
        changed = repo_fleet.get_machine(conn, machine.id)
    assert changed is not None
    if args.json:
        _print_json({"machine": args.machine} | _machine_json(changed))
    else:
        print(f"{args.machine} is {said}.")
    return 0


def _hours(texts: Sequence[str]) -> str | None:
    """The windows a person typed, as they are stored; ``always`` is None."""
    if list(texts) == ["always"]:
        return None
    if "always" in texts:
        raise CliError("'always' stands alone")
    try:
        return schedule.encode_hours(
            schedule.windows_of([schedule.parse_window(text).as_json() for text in texts])
        )
    except schedule.ScheduleError as error:
        raise CliError(str(error)) from error


def _machine_hours(args: argparse.Namespace) -> int:
    """Set when a machine takes new work, or with no window just say (§24)."""
    hours = _hours(args.windows) if args.windows else None
    with _database() as conn:
        machine = _find_machine(conn, args.machine)
        if args.windows:
            repo_fleet.set_hours(conn, machine.id, hours)
        changed = repo_fleet.get_machine(conn, machine.id)
    assert changed is not None
    if args.json:
        _print_json({"machine": args.machine} | _machine_json(changed))
        return 0
    try:
        windows = schedule.decode_hours(changed.hours)
    except schedule.ScheduleError:
        windows = ()
    if windows is None:
        print(f"{args.machine} takes new work at any time.")
    elif windows:
        listed = ", ".join(str(window) for window in windows)
        print(f"{args.machine} takes new work {listed} (the server's time).")
    closed = schedule.machine_closed(changed.hours, engine_runs.local_now())
    if closed is not None:
        print(f"Now it is {closed}." if windows else f"{args.machine}: {closed}.")
    return 0


# --- projects -----------------------------------------------------------------


def _project_json(conn: sqlite3.Connection, project: repo_projects.Project) -> dict[str, Any]:
    dataset = repo_datasets.current_dataset(conn, project.id)
    return {
        "id": project.id,
        "name": project.name,
        "mode": project.mode,
        "rows": dataset.row_count if dataset else 0,
        "columns": [column.name for column in repo_columns.list_columns(conn, project.id)],
        "runs": len(repo_runs.list_runs(conn, project.id)),
    }


def _project_create(args: argparse.Namespace) -> int:
    name = str(args.name).strip()
    if not name:
        raise CliError("a project needs a name")
    table = read_table(Path(args.data))
    specs: list[ColumnSpec] = []
    warnings: list[str] = []
    if args.config is not None:
        specs, warnings = read_config(Path(args.config))
        if not specs:
            raise CliError(
                "the config file has no output columns; it needs the headers"
                " OutputColumn and PromptTemplate"
            )
    warnings += [
        f"output column {spec.name!r} has the name of a data column;"
        f" exports write it as {spec.name + '_2'!r}"
        for spec in specs
        if spec.name in table.columns
    ]
    with _database() as conn:
        with write(conn):
            if any(p.name == name for p in repo_projects.list_projects(conn)):
                raise CliError(f"there is already a project called {name!r}")
            project = repo_projects.create(conn, name)
            store_table(conn, project.id, table, Path(args.data).name)
            for position, spec in enumerate(specs):
                repo_columns.create_column(conn, project.id, spec.name, position, spec)
        made = _project_json(conn, project)
    for warning in warnings:
        print(f"odt: warning: {warning}", file=sys.stderr)
    if args.json:
        _print_json(made | {"warnings": warnings})
    else:
        columns = ", ".join(made["columns"]) or "none yet"
        print(f"Created project {name} (id {project.id}).")
        print(f"{made['rows']} rows; output columns: {columns}.")
    return 0


def _project_list(args: argparse.Namespace) -> int:
    with _database() as conn:
        found = [_project_json(conn, p) for p in repo_projects.list_projects(conn)]
    if args.json:
        _print_json(found)
    elif not found:
        print("No projects. Make one: odt project create NAME --data file.csv")
    else:
        _table(
            ["ID", "NAME", "ROWS", "COLUMNS", "RUNS"],
            [
                [p["id"][:8], p["name"], p["rows"], ", ".join(p["columns"]), p["runs"]]
                for p in found
            ],
            sys.stdout,
        )
    return 0


def _import_v1(args: argparse.Namespace) -> int:
    with _database() as conn:
        report = import_v1(conn, args.folder)
    skipped = [p for p in report.projects if p.status == "skipped"]
    if args.json:
        _print_json(dataclasses.asdict(report))
    else:
        for project in report.projects:
            about = f": {project.reason}" if project.reason else f" ({project.rows} rows)"
            print(f"{project.status}: {project.name}{about}")
            for warning in project.warnings:
                print(f"  warning: {warning}")
        for note in report.notes:
            print(note)
    if skipped:
        print(f"odt: {len(skipped)} project(s) were not imported", file=sys.stderr)
        return 1
    return 0


# --- runs ---------------------------------------------------------------------


def _print_preview(preview: RunPreview, out: TextIO) -> None:
    sample = ""
    if preview.sample_rows is not None:
        kind = "random " if preview.sample_mode == "random" else ""
        sample = f", a {kind}sample of {preview.sample_rows}"
    count = len(preview.columns)
    columns = f"{count} column{'' if count == 1 else 's'}"
    # A run of image columns only names none: its columns name their own.
    tags = preview.models or tuple(dict.fromkeys(m for n in preview.needs for m in n.models))
    print(
        f"{preview.project_name}: {preview.rows} rows{sample} x {columns}"
        f" = {preview.cells} cells, with {', '.join(tags)}.",
        file=out,
    )
    for extra in preview.added:
        print(f"Added {extra.column}: needed by {', '.join(extra.needed_by)}.", file=out)
    for choice in preview.machines:
        said = "will be used" if choice.usable else f"excluded: {choice.reason}"
        print(f"  {choice.label}: {said}", file=out)
    for host in preview.unprobed_hosts:
        print(f"  {host}: excluded: the host has never answered", file=out)
    if preview.wait_reason:
        print(f"The run will wait: {preview.wait_reason}", file=out)
    _print_needs(preview, out)


def _print_needs(preview: RunPreview, out: TextIO) -> None:
    """What each column needs, when quality settings ask for more than the
    run's models: an escalation that no machine can give is better known now."""
    if all(need.role == "answer" for need in preview.needs):
        return
    print("Models each column needs:", file=out)
    for need in preview.needs:
        said = ", ".join(need.machines) or "no machine has it; the run will wait"
        print(f"  {need.column}, {need.role}: {' or '.join(need.models)}: {said}", file=out)


def _summary_text(summary: RunSummary, out: TextIO) -> None:
    c = summary.counts
    print(
        f"Run {summary.number} of {summary.project_name}: {summary.status} (id {summary.id})",
        file=out,
    )
    print(
        f"cells: {c.total} total, {c.done} done, {c.skipped} skipped, {c.failed} failed,"
        f" {c.blocked} blocked, {c.pending} pending, {c.leased} in flight,"
        f" {c.cancelled} cancelled",
        file=out,
    )
    eta = "" if summary.eta_seconds is None else f", about {summary.eta_seconds} s left"
    print(f"needs review: {summary.needs_review}; {summary.rate_per_min} cells/min{eta}", file=out)
    if summary.wait_reason:
        print(f"waiting: {summary.wait_reason}", file=out)
    for found in summary.cut_off:
        print(
            f"cut off at the token limit: {found.cells} cells of {found.column};"
            " raise max_tokens or lower thinking, then start a new run",
            file=out,
        )
    if summary.machines:
        _table(
            ["MACHINE", "STATE", "IN FLIGHT", "SLOTS", "PER MIN"],
            [[m.name, m.state, m.in_flight, m.slots, m.rate_per_min] for m in summary.machines],
            out,
        )


def _progress(summary: RunSummary, last: str) -> str:
    """One line about the run, printed only when it says something new."""
    c = summary.counts
    line = f"{summary.status}: {c.done + c.skipped}/{c.total} cells, {c.failed} failed"
    if summary.wait_reason:
        line += f" ({summary.wait_reason})"
    if line != last:
        print(line, file=sys.stderr, flush=True)
    return line


def _stop_on_signals(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for number in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
            loop.add_signal_handler(number, stop.set)


async def _wait(conn: sqlite3.Connection, run_id: str) -> None:
    """Until the run is neither running nor waiting, or a signal. Runs the
    engine here when the lock is free, else follows the engine that holds it."""
    stop = asyncio.Event()
    _stop_on_signals(stop)
    last = ""
    while not stop.is_set():
        engine = Engine()
        try:
            engine.acquire()
        except EngineBusy:
            while not stop.is_set():
                summary = run_summary(conn, run_id)
                last = _progress(summary, last)
                if summary.status not in _ACTIVE:
                    return
                if not engine_is_running():
                    break  # it has gone: take its place
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), FOLLOW_S)
            continue
        try:
            task = asyncio.create_task(engine.run_until_idle(run_id=run_id, stop=stop))
            while not task.done():
                await asyncio.wait({task}, timeout=FOLLOW_S)
                last = _progress(run_summary(conn, run_id), last)
            await task
            return
        finally:
            engine.release()


def _rows_taken(run: repo_runs.Run) -> str | None:
    """Which rows a sample run takes (§5 Sampling); None for a full run."""
    if not run.sample_rows:
        return None
    if run.sample_seed is None:
        return f"rows: the first {run.sample_rows}"
    return f"rows: a random sample of {run.sample_rows}, seed {run.sample_seed}"


def _run(args: argparse.Namespace) -> int:
    said = sys.stderr if args.json else sys.stdout
    if args.sample_mode == "random" and args.sample is None:
        raise CliError("--sample-mode random needs --sample N")
    if args.sample_seed is not None and args.sample_mode != "random":
        raise CliError("--sample-seed needs --sample-mode random")
    with _database() as conn:
        project = _find_project(conn, args.project)
        if not engine_is_running():
            asyncio.run(probe_hosts(conn))  # so that health is not from last week
        start = None
        if args.at is not None:
            try:
                start = schedule.parse_at(args.at, engine_runs.local_now())
            except schedule.ScheduleError as error:
                raise CliError(f"--at: {error}") from error
        chosen = None
        if args.column:
            chosen = [find_column(conn, project, name).id for name in args.column]
        request: dict[str, Any] = {
            "models": args.model,
            "sample_rows": args.sample,
            "sample_mode": args.sample_mode,
            "sample_seed": args.sample_seed,
            "start_after": start,
            "column_ids": chosen,
            "with_dependencies": True,
        }
        _print_preview(preview_run(conn, project.id, **request), said)
        said.flush()
        created = create_run(conn, project.id, **request)
        print(f"Created run {created.number} (id {created.run_id}): {created.status}.", file=said)
        if (seed := created.preview.sample_seed) is not None:
            print(
                f"Random sample with seed {seed}. The same rows again:"
                f" --sample {args.sample} --sample-mode random --sample-seed {seed}",
                file=said,
            )
        said.flush()
        if args.wait:
            asyncio.run(_wait(conn, created.run_id))
        summary = run_summary(conn, created.run_id)
    if args.json:
        _print_json(dataclasses.asdict(summary))
    elif args.wait:
        _summary_text(summary, sys.stdout)
    if not args.wait:
        if not engine_is_running():
            print(_NO_ENGINE, file=said)
        return 0
    if summary.status in _ACTIVE:
        print(
            f"odt: stopped waiting; run {summary.number} is still {summary.status}."
            " Continue it with: odt engine",
            file=sys.stderr,
        )
    return 0 if summary.status == "finished" else 1


def _status(args: argparse.Namespace) -> int:
    with _database() as conn:
        taken = None
        if args.run is not None:
            run = _find_run(conn, args.run)
            found = [run_summary(conn, run.id)]
            taken = _rows_taken(run)
        else:
            found = [run_summary(conn, run.id) for run in _all_runs(conn)]
    if args.json:
        values = [dataclasses.asdict(summary) for summary in found]
        _print_json(values[0] if args.run is not None else values)
        return 0
    if args.run is not None:
        _summary_text(found[0], sys.stdout)
        if taken is not None:
            print(taken)
    elif not found:
        print("No runs. Start one: odt run PROJECT --model TAG")
    else:
        _table(
            ["ID", "PROJECT", "RUN", "STATUS", "DONE", "FAILED"],
            [
                [
                    s.id[:8],
                    s.project_name,
                    s.number,
                    s.status,
                    f"{s.counts.done + s.counts.skipped}/{s.counts.total}",
                    s.counts.failed,
                ]
                for s in found
            ],
            sys.stdout,
        )
    print(f"engine: {'running' if engine_is_running() else 'not running'}")
    return 0


_RUN_ACTIONS: dict[str, tuple[Callable[[sqlite3.Connection, str], RunSummary], str]] = {
    "pause": (pause_run, "pause a run; requests already sent finish"),
    "resume": (resume_run, "continue a paused, waiting or stopped run"),
    "stop": (stop_run, "stop a run; its open cells are cancelled"),
    "retry-failed": (retry_failed, "ask the failed cells of a run again"),
}


def _control(args: argparse.Namespace) -> int:
    action, _ = _RUN_ACTIONS[args.command]
    with _database() as conn:
        summary = action(conn, _find_run(conn, args.run).id)
    if args.json:
        _print_json(dataclasses.asdict(summary))
    else:
        _summary_text(summary, sys.stdout)
    if summary.status in _ACTIVE and not engine_is_running():
        print(_NO_ENGINE, file=sys.stderr)
    return 0


def _export(args: argparse.Namespace) -> int:
    with _database() as conn:
        run = _find_run(conn, args.run)
        result = export_run(conn, run.id, fmt=args.format, provenance=args.provenance)
    out = Path(args.out).expanduser()
    try:
        with out.open("xb") as handle:
            handle.write(result.data)
    except FileExistsError:
        raise CliError(f"{out} already exists; name another file or remove it") from None
    except OSError as error:
        raise CliError(f"cannot write {out}: {error.strerror}") from None
    for warning in result.warnings:
        print(f"odt: warning: {warning}", file=sys.stderr)
    if result.unfinished:
        print(
            f"odt: warning: {result.unfinished} cells are empty because the run has not"
            " reached them",
            file=sys.stderr,
        )
    if args.json:
        _print_json({"file": str(out), "rows": result.rows, "unfinished": result.unfinished})
    else:
        print(f"Wrote {result.rows} rows to {out}.")
    return 0


def _bench_row(found: MachineBench) -> list[object]:
    replies = found.ok + found.invalid
    return [
        found.machine,
        found.slots,
        f"{found.ok}/{found.cells}",
        f"{found.invalid_rate:.0%}",
        found.failed,
        found.cells_per_min,
        "-" if found.median_ms is None else found.median_ms,
        round(found.prompt_tokens / replies) if replies else "-",
        round(found.completion_tokens / replies) if replies else "-",
        "-" if found.warmup_ms is None else f"{found.warmup_ms / 1000:.1f}",
    ]


def _bench(args: argparse.Namespace) -> int:
    if engine_is_running():
        print(
            "odt: warning: an engine is running; if it is working, these numbers are low",
            file=sys.stderr,
        )
    with _database() as conn:
        report = asyncio.run(
            run_bench(
                conn,
                args.model,
                args.cells,
                on_start=lambda label: print(f"measuring {label} ...", file=sys.stderr, flush=True),
            )
        )
    if args.json:
        _print_json({"odt": version("odt")} | as_json(report))
    else:
        print(f"model {report.model}, {report.cells} synthetic cells on each machine")
        if report.machines:
            _table(
                ["MACHINE", "SLOTS", "OK", "INVALID", "FAILED", "CELLS/MIN", "MEDIAN MS"]
                + ["TOKENS IN", "TOKENS OUT", "WARM-UP S"],
                [_bench_row(found) for found in report.machines],
                sys.stdout,
            )
        for skipped in report.skipped:
            print(f"not measured: {skipped.machine}: {skipped.reason}")
    for found in report.machines:
        if found.error is not None:
            why = f"given up ({found.stopped})" if found.stopped else "a call failed"
            print(f"odt: {found.machine}: {why}: {found.error}", file=sys.stderr)
        if found.busy:
            print(f"odt: {found.machine}: was busy {found.busy} times", file=sys.stderr)
        if found.reasoning:
            print(
                f"odt: warning: {found.machine}: {found.reasoning} replies carried reasoning"
                " although thinking was off",
                file=sys.stderr,
            )
    if not report.machines:
        print("odt: no machine was measured; see odt host list", file=sys.stderr)
        return 1
    return 0 if all(found.ok and not found.stopped for found in report.machines) else 1


def _engine(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)

    async def serve_runs() -> None:
        engine = Engine()
        engine.acquire()
        stop = asyncio.Event()
        _stop_on_signals(stop)
        print(f"odt engine: working for {default_data_dir()}; Ctrl-C stops", file=sys.stderr)
        try:
            await engine.run_forever(stop)
        finally:
            engine.release()

    asyncio.run(serve_runs())
    return 0


# --- the parser ---------------------------------------------------------------


def _command(
    subparsers: Subparsers,
    name: str,
    func: Callable[[argparse.Namespace], int],
    help_text: str,
    *,
    json_option: bool = True,
) -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = subparsers.add_parser(
        name, help=help_text, description=help_text
    )
    if json_option:
        parser.add_argument("--json", action="store_true", help="print JSON")
    parser.set_defaults(func=func)
    return parser


def _group(subparsers: Subparsers, name: str, help_text: str) -> Subparsers:
    parser: argparse.ArgumentParser = subparsers.add_parser(name, help=help_text)
    return parser.add_subparsers(metavar="ACTION", dest="action", required=True)


def _add_serve(subparsers: Subparsers) -> None:
    """``odt serve`` is the API's; a build without it has no such command."""
    try:
        module = importlib.import_module("odt.api.serve")
    except ModuleNotFoundError as error:
        if error.name != "odt.api.serve":
            raise
        return
    module.add_parser(subparsers)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="odt", description=_DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"odt {version('odt')}")
    commands = parser.add_subparsers(metavar="COMMAND", dest="command")

    hosts = _group(commands, "host", "add, list and probe hosts")
    add = _command(hosts, "add", _host_add, "add a host and show what it has")
    add.add_argument("name")
    add.add_argument("url", help="for example http://127.0.0.1:11434")
    add.add_argument("--kind", required=True, choices=("ollama", "router", "sd"))
    add.add_argument("--slots", type=_positive, help="requests at once (ollama and sd)")
    _command(hosts, "list", _host_list, "list hosts and their machines")
    probe = _command(hosts, "probe", _host_probe, "ask a host what it has")
    probe.add_argument("name")

    machines = _group(
        commands, "machine", "trust, untrust, drain or resume a machine, or set hours"
    )
    for action, (_, _, said) in _MACHINE_ACTIONS.items():
        change = _command(machines, action, _machine_change, f"the machine is {said}")
        change.add_argument("machine", metavar="HOST/MACHINE")
    hours = _command(machines, "hours", _machine_hours, "when the machine takes new work")
    hours.add_argument("machine", metavar="HOST/MACHINE")
    hours.add_argument(
        "windows",
        nargs="*",
        metavar="22:00-07:00|always",
        help="in the server's time; past midnight when the end is earlier. None: say what is set",
    )

    projects = _group(commands, "project", "create and list projects")
    create = _command(projects, "create", _project_create, "make a project from a data file")
    create.add_argument("name")
    create.add_argument("--data", required=True, help="a CSV, TSV, JSONL or XLSX file")
    create.add_argument("--config", help="output columns, as a v1 config CSV")
    _command(projects, "list", _project_list, "list projects")

    run = _command(commands, "run", _run, "start a run of a project")
    run.add_argument("project", help="name or id")
    run.add_argument(
        "--model",
        action="append",
        default=[],
        help="a model tag; may be given again. Not needed when every column makes images",
    )
    run.add_argument("--sample", type=_positive, help="only N rows (see --sample-mode)")
    run.add_argument(
        "--sample-mode",
        choices=("first", "random"),
        default="first",
        help="which rows --sample takes (default: first)",
    )
    run.add_argument(
        "--sample-seed",
        type=int,
        metavar="K",
        help="with --sample-mode random: an earlier run's seed, to take the same rows",
    )
    run.add_argument(
        "--column",
        action="append",
        help="run only this column and those it depends on; may be given again. Default: all",
    )
    run.add_argument(
        "--at",
        metavar="TIME",
        help="start then, not now: 22:00 (the next one) or '2026-12-24 22:00', in the server's time",
    )
    run.add_argument("--wait", action="store_true", help="wait until it ends")

    status = _command(commands, "status", _status, "list runs, or show one")
    status.add_argument("run", nargs="?", help="a run id, or the start of one")

    for name, (_, help_text) in _RUN_ACTIONS.items():
        _command(commands, name, _control, help_text).add_argument("run")

    _command(commands, "engine", _engine, "work on the runs, until stopped", json_option=False)

    export = _command(commands, "export", _export, "write the results of a run to a file")
    export.add_argument("run")
    export.add_argument("--format", choices=sorted(FORMATS), default="csv")
    export.add_argument("--out", required=True, help="a file that does not exist yet")
    export.add_argument(
        "--provenance", action="store_true", help="add the machine and model of every value"
    )

    bench = _command(commands, "bench", _bench, "cells per minute for each machine")
    bench.add_argument("--model", required=True, help="a model tag")
    bench.add_argument(
        "--cells", type=_positive, default=DEFAULT_CELLS, help="synthetic cells per machine"
    )

    importer = _command(commands, "import-v1", _import_v1, "bring over the projects of v1")
    importer.add_argument("folder", metavar="PATH/TO/AthensMT")

    add_agent_parsers(commands)
    register_all(commands)
    _add_serve(commands)
    return parser


def main(argv: list[str] | None = None) -> int:
    # argv=None parses sys.argv[1:]; with no command the help text is printed.
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "func", None) is None:
        parser.print_help()
        return 0
    try:
        return int(args.func(args) or 0)
    except (CliError, RunError, IngestError, EngineBusy) as error:
        print(f"odt: {error}", file=sys.stderr)
    except sqlite3.Error as error:
        print(f"odt: database error: {error}", file=sys.stderr)
    except KeyboardInterrupt:
        print("odt: interrupted", file=sys.stderr)
        return 130
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
