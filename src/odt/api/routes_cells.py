"""One cell: its detail, running it again, reviewing it (§11)."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict

from fastapi import APIRouter, HTTPException

from odt.api import models
from odt.api.deps import State
from odt.db import repo_attempts, repo_cells, repo_reference, repo_votes, write
from odt.engine import RunError, cell_prompt
from odt.engine import rerun_cell as run_again
from odt.engine import review_cell as review

router = APIRouter(tags=["cells"])

#: A cell id is a SQLite integer; a larger number names nothing.
_MAX_ID = 2**63 - 1


def _view_or_404(conn: sqlite3.Connection, cell_id: int) -> repo_cells.CellView:
    view = repo_cells.get_cell_view(conn, cell_id) if 0 < cell_id <= _MAX_ID else None
    if view is None:
        raise HTTPException(404, "no such cell")
    return view


def _cell_view(view: repo_cells.CellView) -> models.CellView:
    return models.CellView.model_validate(asdict(view))


def _vote(vote: repo_votes.Vote) -> models.Vote:
    return models.Vote.model_validate(
        {**asdict(vote), "machine": vote.machine_name, "model": vote.served_model}
    )


@router.get("/cells/{cell_id}")
def get_cell(cell_id: int, state: State) -> models.CellDetail:
    with state.db(readonly=True) as conn:
        view = _view_or_404(conn, cell_id)
        cell = repo_cells.get_cell(conn, cell_id)
        attempts = repo_attempts.list_for_cell(conn, cell_id)
        votes = repo_votes.list_for_cell(conn, cell_id)
        prompt = cell_prompt(conn, cell_id)
        sources = repo_reference.cell_sources(conn, cell_id)
    return models.CellDetail.model_validate(
        {
            **asdict(view),
            "run_id": cell.run_id,
            "attempts": [asdict(attempt) for attempt in attempts],
            "votes": [_vote(vote) for vote in votes],
            "prompt": {"messages": list(prompt.messages), "schema": prompt.schema},
            "sources": sources,
        }
    )


@router.post("/cells/rerun")
def rerun_cells(body: models.CellsRerunIn, state: State) -> models.CellsRerunOut:
    """Ask several cells again, in one write. A cell that cannot be is named
    with the reason; the others still are."""
    rerun: list[int] = []
    refused: list[models.CellRefused] = []
    with state.db() as conn, write(conn):
        for cell_id in dict.fromkeys(body.cell_ids):
            try:  # a refusal is raised before anything of that cell is written
                run_again(conn, cell_id, same_seed=body.same_seed)
                rerun.append(cell_id)
            except RunError as error:
                refused.append(models.CellRefused(cell_id=cell_id, detail=str(error)))
    return models.CellsRerunOut(rerun=rerun, refused=refused)


@router.post("/cells/{cell_id}/rerun")
def rerun_cell(cell_id: int, state: State, body: models.RerunIn | None = None) -> models.CellView:
    """Ask a done, failed or skipped cell again. Its reviews are removed."""
    with state.db() as conn:
        _view_or_404(conn, cell_id)
        same_seed = body.same_seed if body else False
        return _cell_view(run_again(conn, cell_id, same_seed=same_seed))


@router.post("/cells/{cell_id}/review")
def review_cell(cell_id: int, body: models.ReviewIn, state: State) -> models.CellView:
    """Accept, edit or reject. The model's answer is never overwritten."""
    with state.db() as conn:
        _view_or_404(conn, cell_id)
        return _cell_view(review(conn, cell_id, body.action, body.value))
