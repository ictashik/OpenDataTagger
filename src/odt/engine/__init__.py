"""The tagging engine: what the CLI, the API, the MCP server and bench call.

- ``runs``: create, preview, pause, resume, stop, retry, re-run, review, and
  the RunSummary. Plain functions over a database connection.
- ``health``: probe a host and record its machines.
- ``dispatcher``: :class:`Engine`, which does the work, and
  :func:`engine_is_running`.
- ``scheduler``, ``retry``: the pure rules of DESIGN §10.
"""

from odt.engine.dispatcher import Engine, EngineBusy, engine_is_running
from odt.engine.health import ProbeResult, probe_host, probe_hosts
from odt.engine.runs import (
    CellPrompt,
    CreatedRun,
    InvalidRequestError,
    MachineChoice,
    MachineSummary,
    ModelNeed,
    NotAllowedError,
    NotFoundError,
    RunCounts,
    RunError,
    RunPreview,
    RunSummary,
    cell_prompt,
    create_run,
    database_path,
    default_data_dir,
    open_database,
    pause_run,
    preview_run,
    rerun_cell,
    resume_run,
    retry_failed,
    review_cell,
    run_summary,
    stop_run,
)

__all__ = [
    "CellPrompt",
    "CreatedRun",
    "Engine",
    "EngineBusy",
    "InvalidRequestError",
    "MachineChoice",
    "MachineSummary",
    "ModelNeed",
    "NotAllowedError",
    "NotFoundError",
    "ProbeResult",
    "RunCounts",
    "RunError",
    "RunPreview",
    "RunSummary",
    "cell_prompt",
    "create_run",
    "database_path",
    "default_data_dir",
    "engine_is_running",
    "open_database",
    "pause_run",
    "preview_run",
    "probe_host",
    "probe_hosts",
    "rerun_cell",
    "resume_run",
    "retry_failed",
    "review_cell",
    "run_summary",
    "stop_run",
]
