"""Live events of a run (§11).

``cells`` events carry every change since a ``seq``, at most 500 at a time, and
their SSE ``id`` is the last one, so a reconnect goes on where it stopped.
``seq`` is handed out inside the write transaction, so a later commit always has
a higher one and nothing can slip in behind the cursor.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import asdict

from fastapi import Request

from odt.api import models
from odt.api.state import ServerState
from odt.db import repo_cells
from odt.engine import NotFoundError, run_summary

BATCH = 500
POLL_S = 0.5
SUMMARY_EVERY_S = 1.0


def _event(name: str, data: str, event_id: int | None = None) -> str:
    head = "" if event_id is None else f"id: {event_id}\n"
    return f"{head}event: {name}\ndata: {data}\n\n"


def _read(
    state: ServerState, run_id: str, since: int, summary_due: bool
) -> tuple[list[repo_cells.CellView], models.RunSummary | None]:
    with state.db(readonly=True) as conn:
        changed = repo_cells.changes_since(conn, run_id, since, BATCH)
        summary = None
        if summary_due:
            summary = models.RunSummary.model_validate(asdict(run_summary(conn, run_id)))
    return changed, summary


async def stream(
    request: Request, state: ServerState, run_id: str, since: int
) -> AsyncIterator[str]:
    loop = asyncio.get_running_loop()
    summary_at = loop.time()
    yield "retry: 2000\n\n"
    while not state.stopping.is_set() and not await request.is_disconnected():
        due = loop.time() >= summary_at
        try:
            changed, summary = await asyncio.to_thread(_read, state, run_id, since, due)
        except (NotFoundError, KeyError):  # the project was deleted
            return
        if changed:
            since = changed[-1].seq
            event = models.CellsEvent.model_validate(
                {"seq": since, "cells": [asdict(cell) for cell in changed]}
            )
            yield _event("cells", event.model_dump_json(), since)
        if summary is not None:
            summary_at = loop.time() + SUMMARY_EVERY_S
            yield _event("summary", summary.model_dump_json())
        if len(changed) < BATCH:
            await asyncio.sleep(POLL_S)
