"""Tokens per project, for the list of projects.

Summing several hundred thousand attempts takes seconds, so each run's total is
kept in memory until the run changes: every call is recorded together with a
write to its cell, which moves the run's newest change on.
"""

from __future__ import annotations

import sqlite3
import threading

from odt.db import repo_cells, repo_counts, repo_projects, repo_runs

__all__ = ["TokenTotals"]

Tokens = tuple[int | None, int | None]


def _add(total: int | None, more: int | None) -> int | None:
    return total if more is None else (total or 0) + more


class TokenTotals:
    def __init__(self) -> None:
        self._runs: dict[str, tuple[int, Tokens]] = {}
        # One sum at a time: a second reader waits for it instead of repeating it.
        self._lock = threading.Lock()

    def _of_run(self, conn: sqlite3.Connection, run_id: str) -> Tokens:
        # Read before the sum: a change in between is then counted next time.
        seq = repo_cells.last_seq(conn, run_id)
        kept = self._runs.get(run_id)
        if kept is None or kept[0] != seq:
            kept = self._runs[run_id] = (seq, repo_counts.run_tokens(conn, run_id))
        return kept[1]

    def by_project(self, conn: sqlite3.Connection) -> dict[str, Tokens]:
        """Every run of every project. A project with no count is left out."""
        found: dict[str, Tokens] = {}
        with self._lock:
            for project in repo_projects.list_projects(conn):
                prompt: int | None = None
                completion: int | None = None
                for run in repo_runs.list_runs(conn, project.id):
                    more_in, more_out = self._of_run(conn, run.id)
                    prompt, completion = _add(prompt, more_in), _add(completion, more_out)
                if prompt is not None or completion is not None:
                    found[project.id] = (prompt, completion)
        return found
