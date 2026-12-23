"""Helpers of the PlanSpec tests. Synthetic data only. Not a conftest: several
folders have one, so ``from conftest import`` can reach the wrong file."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from odt.contracts import MachineInfo, RunSnapshot
from odt.db import repo_columns, repo_fleet, repo_projects, repo_runs

REPO = Path(__file__).parents[3]
EXAMPLES = sorted((REPO / "docs" / "v2" / "planspec" / "examples").glob("*.json"))
FIXTURES = REPO / "tests" / "fixtures" / "planspec"


def add_machine(
    conn: sqlite3.Connection,
    host: str,
    url: str,
    *,
    kind: str = "ollama",
    name: str | None = None,
    trusted: bool = True,
    models: tuple[str, ...] = ("qwen3:8b", "llama3.2:1b"),
) -> str:
    found = repo_fleet.get_host_by_name(conn, host) or repo_fleet.add_host(conn, host, kind, url)
    infos = [
        MachineInfo(m.name, m.healthy, m.models, m.slots, m.context_length, m.version)
        for m in repo_fleet.list_machines(conn, found.id)
    ]
    infos.append(MachineInfo(name or host, True, models, 1, 8192, "0"))
    machine = repo_fleet.record_machines(conn, found.id, infos)[-1]
    repo_fleet.set_trusted(conn, machine.id, trusted)
    return machine.id


class Runs:
    """Stands in for the engine's run creation (T15)."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        dataset_id: str,
        *,
        models: tuple[str, ...],
        sample_rows: int | None,
        priority: int,
        start_after: str | None,
    ) -> str:
        self.calls.append(
            {
                "models": models,
                "sample_rows": sample_rows,
                "priority": priority,
                "start_after": start_after,
            }
        )
        project = repo_projects.get(conn, project_id)
        assert project is not None
        columns = []
        for column in repo_columns.list_columns(conn, project_id):
            version = repo_columns.latest_version(conn, column.id)
            assert version is not None
            columns.append((column.id, version.id, version.spec))
        allowed = project.allowed_machines
        machine_ids = tuple(
            m.id
            for m in repo_fleet.list_machines(conn, trusted=True)
            if allowed is None or m.id in allowed
        )
        snapshot = RunSnapshot(
            columns=tuple(columns),
            context_columns=project.context_columns,
            models=models,
            machine_ids=machine_ids,
        )
        number = repo_runs.next_run_number(conn, project_id)
        return repo_runs.create_run(
            conn,
            project_id,
            dataset_id,
            number,
            snapshot,
            status="running",
            priority=priority,
            sample_rows=sample_rows,
            start_after=start_after,
        ).id


def plan(**changes: Any) -> dict[str, Any]:
    """A small valid plan; keyword arguments replace its keys."""
    base: dict[str, Any] = {
        "planspec": 1,
        "name": "toy",
        "data": {"records": [{"note": "first"}, {"note": "second"}, {"note": "third"}]},
        "columns": [
            {"name": "kind", "type": "category", "prompt": "Kind?", "options": ["a", "b"]}
        ],
        "run": {"models": ["qwen3:8b"]},
    }
    base.update(changes)
    return {key: value for key, value in base.items() if value is not None}


def column(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {"name": "out", "type": "text", "prompt": "Say."}
    base.update(changes)
    return {key: value for key, value in base.items() if value is not None}
