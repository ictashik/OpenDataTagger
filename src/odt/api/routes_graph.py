"""The graph view of a project's columns (DESIGN §24, §26).

The graph is a second view of the columns, so it keeps nothing of its own but
where the nodes are. Its wires are each column's context and condition; adding
or removing one is an ordinary ``PATCH /api/columns/{id}``, which makes a
version. ``PUT …/position`` makes none.

The context of every column is resolved here with the same rule the engine
uses (§7), so a wire on screen is a value the column's call really gets.
"""

from __future__ import annotations

import sqlite3
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from odt.api import models
from odt.api.deps import State
from odt.api.views import column_or_404, project_or_404
from odt.contracts import AnswerType
from odt.db import repo_columns, repo_datasets, repo_positions, repo_projects, write
from odt.domain.context import resolve_context
from odt.domain.extra import is_image, position_of

router = APIRouter(tags=["graph"])

#: The automatic layout: run order, left to right, four to a row, alternating
#: low and high so that a wire which skips a column passes beside it instead of
#: behind it. The first is low: the data's node, kept at the top left by the web
#: app, then wires to the second along open space.
_FIRST = (340.0, 40.0)
_STEP_X = 300.0
_STAGGER_Y = 240.0
_ROW_Y = 480.0
_PER_ROW = 4
#: The room one node needs, so that an arranged node does not hide a new one.
_NODE_WIDTH = 260.0
_NODE_HEIGHT = 170.0
#: Far beyond any layout; keeps a stored position something a browser can draw.
_LIMIT = 1_000_000.0


class GraphColumn(BaseModel):
    id: str
    name: str
    version: int
    type: AnswerType
    image: bool
    context_setting: list[str] | None
    """``ColumnSpec.context`` as saved: null is the default, ``[]`` is nothing."""
    context: list[str]
    """What that resolves to now: these are the context wires."""
    default_context: list[str]
    """What ``null`` would resolve to."""
    condition: models.ConditionOut | None
    x: float
    y: float
    placed: Literal["saved", "imported", "auto"]
    """``saved`` by the graph, ``imported`` from v1, or laid out here."""


class GraphOut(BaseModel):
    inputs: list[str]
    """The columns of the current data, in file order."""
    default_inputs: list[str]
    """Those of them a column gets unless it chooses otherwise."""
    columns: list[GraphColumn]
    """The output columns in run order: a wire goes from an earlier to a later one."""


class PositionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: float = Field(ge=-_LIMIT, le=_LIMIT, allow_inf_nan=False)
    y: float = Field(ge=-_LIMIT, le=_LIMIT, allow_inf_nan=False)


def _auto_position(index: int, taken: list[tuple[float, float]]) -> tuple[float, float]:
    """A place for the ``index``-th column, below any node already put there."""
    row, place = divmod(index, _PER_ROW)
    x = _FIRST[0] + place * _STEP_X
    y = _FIRST[1] + row * _ROW_Y + (1 - place % 2) * _STAGGER_Y
    while any(abs(x - ox) < _NODE_WIDTH and abs(y - oy) < _NODE_HEIGHT for ox, oy in taken):
        y += _NODE_HEIGHT
    return x, y


def _graph(conn: sqlite3.Connection, project: repo_projects.Project) -> GraphOut:
    dataset = repo_datasets.current_dataset(conn, project.id)
    inputs = list(dataset.columns) if dataset else []
    project_context = project.context_columns
    found = []
    for column in repo_columns.list_columns(conn, project.id):
        version = repo_columns.latest_version(conn, column.id)
        assert version is not None  # a column is created with its first version
        found.append((column, version))

    saved = repo_positions.list_positions(conn, project.id)
    placed: dict[str, tuple[float, float]] = {}
    for column, version in found:
        place = saved.get(column.id) or position_of(version.spec)
        if place is not None:
            placed[column.id] = place
    taken = list(placed.values())

    columns: list[GraphColumn] = []
    earlier: list[str] = []
    for index, (column, version) in enumerate(found):
        spec = version.spec
        condition = spec.condition
        x, y = placed.get(column.id) or _auto_position(index, taken)
        columns.append(
            GraphColumn(
                id=column.id,
                name=column.name,
                version=version.version,
                type=spec.type,
                image=is_image(spec),
                context_setting=None if spec.context is None else list(spec.context),
                context=list(resolve_context(spec.context, project_context, inputs, earlier)),
                default_context=list(resolve_context(None, project_context, inputs, earlier)),
                condition=None
                if condition is None or not condition.field.strip()
                else models.ConditionOut(
                    field=condition.field.strip(),
                    op=condition.op,
                    value=condition.value,
                    default=condition.default,
                    send_context=condition.send_context,
                ),
                x=x,
                y=y,
                placed="saved"
                if column.id in saved
                else "imported"
                if column.id in placed
                else "auto",
            )
        )
        earlier.append(column.name)
    return GraphOut(
        inputs=inputs,
        default_inputs=list(resolve_context(None, project_context, inputs, [])),
        columns=columns,
    )


@router.get("/projects/{project_id}/graph")
def get_graph(project_id: str, state: State) -> GraphOut:
    with state.db(readonly=True) as conn:
        return _graph(conn, project_or_404(conn, project_id))


@router.put("/columns/{column_id}/position", status_code=204, response_class=Response)
def put_position(column_id: str, body: PositionIn, state: State) -> None:
    """Where the column's node was dropped. The column itself does not change."""
    with state.db() as conn, write(conn):
        column_or_404(conn, column_id)
        repo_positions.set_node_position(conn, column_id, body.x, body.y)
