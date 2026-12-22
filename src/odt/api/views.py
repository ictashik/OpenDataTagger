"""Database rows as API models, and the lookups that answer 404."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict

from fastapi import HTTPException

from odt.api import models
from odt.db import repo_columns, repo_datasets, repo_fleet, repo_projects, repo_runs


def project_or_404(conn: sqlite3.Connection, project_id: str) -> repo_projects.Project:
    project = repo_projects.get(conn, project_id)
    if project is None:
        raise HTTPException(404, "no such project")
    return project


def run_or_404(conn: sqlite3.Connection, run_id: str) -> repo_runs.Run:
    run = repo_runs.get_run(conn, run_id)
    if run is None:
        raise HTTPException(404, "no such run")
    return run


def column_or_404(conn: sqlite3.Connection, column_id: str) -> repo_columns.Column:
    column = repo_columns.get_column(conn, column_id)
    if column is None:
        raise HTTPException(404, "no such column")
    return column


def dataset_out(dataset: repo_datasets.Dataset) -> models.DatasetOut:
    return models.DatasetOut.model_validate(asdict(dataset))


def project_out(conn: sqlite3.Connection, project: repo_projects.Project) -> models.ProjectOut:
    dataset = repo_datasets.current_dataset(conn, project.id)
    runs = repo_runs.list_runs(conn, project.id)
    latest = runs[-1] if runs else None
    return models.ProjectOut.model_validate(
        {
            **asdict(project),
            "dataset": dataset_out(dataset) if dataset else None,
            "column_count": len(repo_columns.list_columns(conn, project.id)),
            "run_count": len(runs),
            "latest_run": models.RunRef.model_validate(latest, from_attributes=True)
            if latest
            else None,
        }
    )


def column_out(conn: sqlite3.Connection, column: repo_columns.Column) -> models.ColumnOut:
    version = repo_columns.latest_version(conn, column.id)
    if version is None:  # pragma: no cover — a column is created with its first version
        raise HTTPException(404, "the column has no version")
    return models.ColumnOut.model_validate(
        {
            "id": column.id,
            "name": column.name,
            "position": column.position,
            "archived": column.archived,
            "version": version.version,
            "version_id": version.id,
            "spec": asdict(version.spec),
        }
    )


def machine_out(machine: repo_fleet.Machine) -> models.MachineOut:
    return models.MachineOut.model_validate(asdict(machine))


def host_out(conn: sqlite3.Connection, host: repo_fleet.Host) -> models.HostOut:
    slots = host.settings.get("max_concurrency", 1)
    return models.HostOut.model_validate(
        {
            "id": host.id,
            "name": host.name,
            "kind": host.kind,
            "base_url": host.base_url,
            "max_concurrency": slots if isinstance(slots, int) and slots > 0 else 1,
            "enabled": host.enabled,
            "created_at": host.created_at,
            "machines": [machine_out(m) for m in repo_fleet.list_machines(conn, host.id)],
        }
    )
