"""Synthetic reference files, and servers that make vectors."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from engine_helpers import MODEL

from odt.contracts import ColumnSpec
from odt.db import repo_columns, repo_datasets, repo_projects, repo_reference
from odt.ingest.reference import add_reference
from odt.testing import FakeServer

EMBED = "embed-model"

CODES = (
    b"term,code\n"
    b"fracture of the arm,S52\n"
    b"fracture of the leg,S82\n"
    b"high blood sugar,E11\n"
    b"fever and cough,R50\n"
)
ARM = "[1] (codes.csv \u2014 row 0) term: fracture of the arm\ncode: S52"
LEG = "[2] (codes.csv \u2014 row 1) term: fracture of the leg\ncode: S82"


def server(*models: str) -> FakeServer:
    """A machine that serves these: the chat model and the embedding one."""
    found = FakeServer(mode="ollama")
    found.model_tags = list(models or (MODEL, EMBED))
    return found


def looking(name: str = "code", top_k: int = 2, **fields: Any) -> ColumnSpec:
    fields.setdefault("prompt", f"Fill in {name}.")
    fields.setdefault("explain", False)
    fields.setdefault("extra", {"retrieval": {"top_k": top_k}})
    return ColumnSpec(name=name, **fields)


def make_rows(
    conn: sqlite3.Connection,
    specs: Sequence[ColumnSpec],
    notes: Sequence[str] = ("fracture of the arm",),
    *,
    name: str = "synthetic",
    **project_fields: Any,
) -> str:
    project = repo_projects.create(conn, name, **project_fields)
    dataset = repo_datasets.create_dataset(
        conn, project.id, "synthetic.csv", ["note"], len(notes), "0" * 64
    )
    repo_datasets.insert_rows(conn, dataset.id, [{"note": note} for note in notes])
    for position, spec in enumerate(specs):
        repo_columns.create_column(conn, project.id, spec.name, position, spec)
    return project.id


def attach(
    conn: sqlite3.Connection,
    data_dir: Path,
    project_id: str,
    name: str = "codes.csv",
    data: bytes = CODES,
    model: str = EMBED,
) -> repo_reference.ReferenceFile:
    return add_reference(conn, data_dir, project_id, name, data, model).file


def embed_inputs(found: FakeServer) -> list[str]:
    """Every text the server was asked to make a vector of, in order."""
    return [
        str(text)
        for request in found.requests
        if request.path == "/api/embed"
        for text in request.json_body()["input"]
    ]
