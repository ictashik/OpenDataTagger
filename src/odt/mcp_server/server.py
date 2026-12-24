"""The MCP tools of DESIGN §18, over stdio.

Every call opens its own database connection. A failure is a ``ToolError`` that
says what to do next; logs go to stderr and hold no row data.
"""

from __future__ import annotations

import functools
import logging
import sqlite3
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal, ParamSpec, TypeVar

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from odt import planspec
from odt.db import repo_counts, write
from odt.engine import RunError, pause_run, resume_run, retry_failed, stop_run
from odt.ingest import IngestError, export_run
from odt.mcp_server import arenas, guidance, jobs, reads

log = logging.getLogger(__name__)

P = ParamSpec("P")
R = TypeVar("R")

PlanArgument = Annotated[
    dict[str, Any] | None,
    Field(description="The plan itself (PlanSpec, see `capabilities`). Or give `path`."),
]
PathArgument = Annotated[str | None, Field(description="A .json plan file. Or give `plan`.")]
RunArgument = Annotated[str, Field(description="A run id, as `submit` and `runs` return it.")]


def _listed(problems: tuple[planspec.Problem, ...]) -> str:
    lines = [f"- {p.pointer or '/'}: {p.message} (fix: {p.fix})" for p in problems]
    return "the plan cannot be used; fix these and try again:\n" + "\n".join(lines)


def _answering(function: Callable[P, R]) -> Callable[P, R]:
    """Turn every failure into a ``ToolError`` the agent can act on."""

    @functools.wraps(function)
    def call(*args: P.args, **kwargs: P.kwargs) -> R:
        try:
            return function(*args, **kwargs)
        except planspec.PlanError as error:
            raise ToolError(_listed(error.problems)) from None
        except (jobs.JobError, RunError, IngestError) as error:
            raise ToolError(str(error)) from None
        except sqlite3.Error as error:
            raise ToolError(f"the database could not be used ({error}); try again") from None
        except Exception as error:
            # no traceback: an exception's text can quote a row
            log.error("%s failed: %s", function.__name__, type(error).__name__)
            raise ToolError(
                f"{function.__name__} failed unexpectedly ({type(error).__name__});"
                " nothing more is known. Tell the person."
            ) from None

    return call


def _status(conn: sqlite3.Connection, run: str) -> dict[str, Any]:
    return reads.status(conn, run) | {"engine": jobs.engine_state()}


def _control(action: Callable[[sqlite3.Connection, str], object], run: str) -> dict[str, Any]:
    with jobs.database() as conn:
        reads.find_run(conn, run)
        action(conn, run)
        return _status(conn, run)


def _retry(conn: sqlite3.Connection, run: str) -> None:
    with write(conn):
        reviewed = repo_counts.reviewed_failures(conn, run)
        if reviewed:
            raise jobs.JobError(
                f"{reviewed} failed cell(s) of this run have a person's review, so it is not"
                " retried from here; the person can run: odt retry-failed " + run
            )
        retry_failed(conn, run)


def build_server(cwd: Path | None = None) -> MCPServer:
    """The server for the folder ``cwd`` (the working folder when None)."""
    place = jobs.here(cwd)
    server = MCPServer(
        "odt",
        instructions=guidance.INSTRUCTIONS,
        version=version("odt"),
        log_level="WARNING",
    )

    def tool(function: Callable[P, R], name: str | None = None) -> None:
        server.tool(name)(_answering(function))

    @tool
    def capabilities() -> dict[str, Any]:
        """The plan format (JSON schema), what this build supports, an example
        plan, which plan suits which job, and how to write a good one. Call this
        before writing a plan."""
        return {
            "supports": planspec.capabilities(),
            "plan_schema": planspec.SCHEMA,
            "example": guidance.EXAMPLE,
            "uses": [{"want": want, "how": how} for want, how in guidance.USES],
            "writing_a_good_plan": list(guidance.GOOD_PLAN),
        }

    @tool
    def models() -> dict[str, Any]:
        """The hosts and machines odt knows and the model tags each one has.
        Only trusted, healthy, undrained machines take work."""
        with jobs.database() as conn:
            return reads.models(conn)

    @tool
    def validate(plan: PlanArgument = None, path: PathArgument = None) -> dict[str, Any]:
        """Check a plan without calling any model. Returns its problems, or the
        compiled columns, the exact messages for the first row, the number of
        model calls and which machines would take the work.
        `preview.will_archive` names the project's columns that the plan does
        not list: `submit` refuses to archive them unless `archive_unlisted` is
        true."""
        found, base = jobs.mcp_plan(place, plan, path)
        relative = path is not None or not place.broad
        return jobs.validate(found, base, place.roots, relative_images=relative)

    @tool
    def submit(
        plan: PlanArgument = None,
        path: PathArgument = None,
        force_new_run: bool = False,
        archive_unlisted: bool = False,
    ) -> dict[str, Any]:
        """Create or update the plan's project and start its run. Submitting the
        same plan again returns the same run unless force_new_run is true. Gold
        labels in the plan are recorded as an agent's. A plan that leaves out a
        column of the project is refused, and nothing changes. Pass
        archive_unlisted only if those columns should leave the next run, after
        asking the person when you did not add them; `archived` names them."""
        found, base = jobs.mcp_plan(place, plan, path)
        return jobs.submit(
            found,
            base,
            place.roots,
            force_new_run=force_new_run,
            gold_source="agent",
            relative_images=path is not None or not place.broad,
            archive_unlisted=archive_unlisted,
        )

    @tool
    def projects() -> dict[str, Any]:
        """The projects: name, rows, output columns and number of runs."""
        with jobs.database() as conn:
            return reads.projects(conn)

    @tool
    def runs(
        project: Annotated[str | None, Field(description="A project name or id.")] = None,
    ) -> dict[str, Any]:
        """The runs, of one project or of all."""
        with jobs.database() as conn:
            return reads.runs(conn, project)

    @tool
    def status(run: RunArgument) -> dict[str, Any]:
        """Where a run stands: status, counts, why it waits, machines, and
        whether the engine that does the work is running."""
        with jobs.database() as conn:
            return _status(conn, run)

    @tool
    def summary(run: RunArgument) -> dict[str, Any]:
        """Per output column: how often each value occurs (top 30; not for image
        columns), min, mean and max of numbers, and how many cells failed, are
        blocked, skipped, unsure or pending."""
        with jobs.database() as conn:
            return reads.summary(conn, run)

    @tool
    def results(
        run: RunArgument,
        filter: Literal["all", "failed", "blocked", "flagged", "unsure"] = "all",
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 20,
        columns: Annotated[
            list[str] | None, Field(description="Only these output columns.")
        ] = None,
        include_inputs: Annotated[
            bool, Field(description="Also return the input values. They reach your own model.")
        ] = False,
    ) -> dict[str, Any]:
        """One page of a run's rows: row number (from 1) and each output's value,
        explanation, status and flag. Long texts are cut."""
        with jobs.database() as conn:
            return reads.results(
                conn,
                run,
                row_filter=filter,
                offset=offset,
                limit=limit,
                columns=columns,
                include_inputs=include_inputs,
            )

    @tool
    def arena(
        project: Annotated[str, Field(description="A project name or id.")],
        column: Annotated[str, Field(description="The output column to compare models on.")],
        models: Annotated[
            list[str],
            Field(min_length=1, max_length=8, description="Model tags, one contender each."),
        ],
        rows: Annotated[
            int | None,
            Field(ge=1, description="How many rows. Omit for every row with a gold label."),
        ] = None,
    ) -> dict[str, Any]:
        """Compare models on one column: each answers the same rows and is scored
        against the gold labels. Without labels, give rows to see the answers
        side by side. Starts one run per model; read it with arena_report."""
        with jobs.database() as conn:
            return arenas.start(conn, project, column, models, rows)

    @tool
    def arena_report(
        arena: Annotated[str, Field(description="An arena id, as `arena` returns it.")],
    ) -> dict[str, Any]:
        """Each contender of an arena: accuracy with its 95% interval, kappa,
        failures and seconds per cell, the best first."""
        with jobs.database() as conn:
            return arenas.show(conn, arena)

    @tool
    def pause(run: RunArgument) -> dict[str, Any]:
        """Pause a run. Requests already sent still finish."""
        return _control(pause_run, run)

    @tool
    def resume(run: RunArgument) -> dict[str, Any]:
        """Continue a paused, waiting or stopped run."""
        return _control(resume_run, run)

    @tool
    def stop(run: RunArgument) -> dict[str, Any]:
        """Stop a run and cancel its open cells."""
        return _control(stop_run, run)

    def retry(run: RunArgument) -> dict[str, Any]:
        """Ask the failed cells of a run again. Refused when a person has
        reviewed one of them."""
        return _control(_retry, run)

    tool(retry, "retry_failed")

    @tool
    def export(
        run: RunArgument,
        path: Annotated[str, Field(description="A new file; it is never overwritten.")],
        format: Literal["csv", "xlsx", "jsonl"] = "csv",
        provenance: Annotated[
            bool, Field(description="Add the machine and model of every value.")
        ] = False,
    ) -> dict[str, Any]:
        """Write a run's inputs and results to a new file in the working folder
        (or a folder in ODT_PLAN_ROOTS). The name must end in the format. Images
        are named in it, not written beside it: the person gets them with the
        gallery or `odt images zip`."""
        target = jobs.new_file(place, path, f".{format}")
        with jobs.database() as conn:
            reads.find_run(conn, run)
            made = export_run(conn, run, fmt=format, provenance=provenance)
        try:
            with target.open("xb") as handle:
                handle.write(made.data)
        except OSError as error:
            raise jobs.JobError(f"the file could not be written: {error.strerror}") from None
        return {
            "file": str(target),
            "rows": made.rows,
            "unfinished_cells": made.unfinished,
            "warnings": list(made.warnings),
        }

    return server
