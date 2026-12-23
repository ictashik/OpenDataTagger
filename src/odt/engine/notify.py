"""The webhook the operator may set: ``ODT_WEBHOOK_URL``.

The engine tells it when a run finishes, fails or waits. The message names the
project, the run and how many cells ended how; it never carries row data,
prompts or answers (I4). A webhook that does not answer is logged and dropped:
it holds up no work and changes nothing.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from odt.db import repo_cells as cells
from odt.db import repo_projects as projects
from odt.db import repo_runs as runs
from odt.engine.runs import InvalidRequestError

log = logging.getLogger(__name__)

ENV = "ODT_WEBHOOK_URL"
TIMEOUT_S = 10.0
TRIES = 3
RETRY_S = 2.0
#: A machine that comes and goes does not send "waiting" more often than this.
WAITING_QUIET_S = 600.0

#: Statuses worth telling somebody about, and what they are called.
_EVENTS = {
    "finished": "finished",
    "finished_with_errors": "failed",
    "waiting": "waiting",
    "paused": "paused",
}


def webhook_url_from_env() -> str | None:
    """``ODT_WEBHOOK_URL``, or None when unset. :class:`InvalidRequestError`
    when it is not an http or https address; the message does not repeat it (it
    may hold a token)."""
    url = os.environ.get(ENV, "").strip()
    if not url:
        return None
    try:
        parts = urlsplit(url)
        parts.port  # raises on a port that is not a number
    except ValueError:
        parts = None
    if parts is None or parts.scheme not in ("http", "https") or not parts.hostname:
        raise InvalidRequestError(f"{ENV} must be an http or https address")
    return url


@dataclass(frozen=True)
class Notice:
    run_id: str
    body: Mapping[str, Any]


def notice(conn: sqlite3.Connection, run: runs.Run) -> Notice | None:
    """What to say about a run as it now is; None when there is nothing to say.

    A run a person paused or stopped is not news to them. One the engine paused
    has a reason, which is left out: it can quote a machine's error text, and
    that can quote the request. An arena's contenders are not told one by one:
    lists of runs leave them out, and so does this.
    """
    event = _EVENTS.get(run.status)
    if run.arena_id is not None or event is None or (run.status == "paused" and not run.wait_reason):
        return None
    project = projects.get(conn, run.project_id)
    if project is None:
        return None
    found = cells.status_counts(conn, run.id)
    counts = {
        "total": sum(found.values()),
        **{status: found.get(status, 0) for status in ("done", "skipped", "failed", "pending")},
    }
    said = {
        "finished": "finished",
        "failed": "finished with errors",
        "waiting": "is waiting",
        "paused": "was paused by the engine",
    }[event]
    text = (
        f"OpenDataTagger: run {run.number} of {project.name} {said}:"
        f" {counts['done'] + counts['skipped']} of {counts['total']} cells answered,"
        f" {counts['failed']} failed."
    )
    return Notice(
        run.id,
        {
            "event": event,
            "text": text,
            "project": {"id": project.id, "name": project.name},
            "run": {
                "id": run.id,
                "number": run.number,
                "status": run.status,
                "wait_reason": run.wait_reason if event == "waiting" else None,
            },
            "counts": counts,
        },
    )


async def post(url: str, body: Mapping[str, Any]) -> None:
    """Send one notice. Never raises; the address is never logged."""
    failure = ""
    # trust_env=False: no request to an address the operator did not give.
    async with httpx.AsyncClient(timeout=TIMEOUT_S, trust_env=False) as client:
        for attempt in range(1, TRIES + 1):
            try:
                response = await client.post(url, json=dict(body))
                if response.is_success:
                    return
                failure = f"HTTP {response.status_code}"
                if response.is_client_error and response.status_code != 429:
                    break
            except (httpx.HTTPError, httpx.InvalidURL) as error:
                failure = type(error).__name__
            if attempt < TRIES:
                await asyncio.sleep(RETRY_S * attempt)
    log.warning("the webhook was not told about run %s: %s", body["run"]["id"], failure)
