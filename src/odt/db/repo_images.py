"""Images repository (DESIGN §22): the ``images`` rows, the seeds wanted for the
next generations (``cells.seed``, ``runs.seeds_from``) and what the gallery,
the export and the zip read about image cells.

An image has a row only when its cell was stored with it (I1), with the machine,
model and time that made it (I3). ``file`` is relative to the data directory and
named by ODT. A re-run keeps older rows with ``current`` 0 (trigger of 0005).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from odt.db._common import dumps, now
from odt.db.connection import write

#: The gallery's filters, as conditions on one image cell and its latest review.
FILTERS = {
    "all": "1",
    "failed": "status = 'failed' AND IFNULL(action, '') != 'edit'",
    "unreviewed": "status = 'done' AND action IS NULL",
    # An edit is a person choosing the image to keep.
    "approved": "IFNULL(action, '') IN ('accept', 'edit')",
    "rejected": "IFNULL(action, '') = 'reject'",
}

#: The file a cell shows: the chosen one of the latest edit review, else its
#: value. ``{cell}`` is the alias of the cells table.
_SHOWN = (
    "COALESCE((SELECT CASE WHEN r.action = 'edit' THEN r.value END FROM reviews r"
    " WHERE r.cell_id = {cell}.id ORDER BY r.id DESC LIMIT 1), {cell}.value, '')"
)
_LATEST_REVIEW = "r.id = (SELECT MAX(id) FROM reviews WHERE cell_id = c.id)"


@dataclass(frozen=True)
class Image:
    id: str
    cell_id: int
    file: str
    seed: int
    params: dict[str, Any]
    """The request as sent."""
    machine_id: str
    machine_name: str
    served_model: str
    elapsed_ms: int
    current: bool
    verdict: str | None
    verdict_reason: str | None
    created_at: str


@dataclass(frozen=True)
class ImageCell:
    """One cell of an image column, with its latest review."""

    cell_id: int
    run_id: str
    row_idx: int
    column_id: str
    status: str
    value: str | None
    error: str | None
    flag: str | None
    review_action: str | None
    review_value: str | None

    @property
    def effective_value(self) -> str | None:
        """§5: an ``edit`` → its value, a ``reject`` → empty, else the answer."""
        if self.review_action == "edit":
            return self.review_value
        if self.review_action == "reject":
            return ""
        return self.value


_IMAGE_COLUMNS = (
    "i.id, i.cell_id, i.file, i.seed, i.params, i.machine_id, i.machine_name,"
    " i.served_model, i.elapsed_ms, i.current, i.verdict, i.verdict_reason, i.created_at"
)
_CELL_COLUMNS = (
    "c.id, c.run_id, c.row_idx, c.column_id, c.status, c.value, c.error, c.flag,"
    " r.action AS review_action, r.value AS review_value"
)


def _image(row: sqlite3.Row) -> Image:
    return Image(
        id=str(row["id"]),
        cell_id=int(row["cell_id"]),
        file=str(row["file"]),
        seed=int(row["seed"]),
        params=json.loads(row["params"]),
        machine_id=str(row["machine_id"]),
        machine_name=str(row["machine_name"]),
        served_model=str(row["served_model"]),
        elapsed_ms=int(row["elapsed_ms"]),
        current=bool(row["current"]),
        verdict=str(row["verdict"]) if row["verdict"] is not None else None,
        verdict_reason=(
            str(row["verdict_reason"]) if row["verdict_reason"] is not None else None
        ),
        created_at=str(row["created_at"]),
    )


def _cell(row: sqlite3.Row) -> ImageCell:
    def text(name: str) -> str | None:
        return str(row[name]) if row[name] is not None else None

    return ImageCell(
        cell_id=int(row["id"]),
        run_id=str(row["run_id"]),
        row_idx=int(row["row_idx"]),
        column_id=str(row["column_id"]),
        status=str(row["status"]),
        value=text("value"),
        error=text("error"),
        flag=text("flag"),
        review_action=text("review_action"),
        review_value=text("review_value"),
    )


# --- images -----------------------------------------------------------------


def add(
    conn: sqlite3.Connection,
    *,
    image_id: str,
    cell_id: int,
    file: str,
    seed: int,
    params: dict[str, Any],
    machine_id: str,
    machine_name: str,
    served_model: str,
    elapsed_ms: int,
) -> None:
    """Record one image; part of the write that stores its cell."""
    with write(conn):
        conn.execute(
            "INSERT INTO images (id, cell_id, file, seed, params, machine_id, machine_name,"
            " served_model, elapsed_ms, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                image_id,
                cell_id,
                file,
                seed,
                dumps(params),
                machine_id,
                machine_name,
                served_model,
                elapsed_ms,
                now(),
            ),
        )


def judge(conn: sqlite3.Connection, *, image_id: str, accepted: bool, reason: str) -> None:
    """What the check of make-and-check said about one image (§22); part of the
    write that keeps the verdict."""
    with write(conn):
        conn.execute(
            "UPDATE images SET verdict = ?, verdict_reason = ? WHERE id = ?",
            ("accepted" if accepted else "rejected", reason, image_id),
        )


def get(conn: sqlite3.Connection, image_id: str) -> Image | None:
    row = conn.execute(
        f"SELECT {_IMAGE_COLUMNS} FROM images i WHERE i.id = ?", (image_id,)
    ).fetchone()
    return _image(row) if row is not None else None


def of_cells(conn: sqlite3.Connection, cell_ids: Sequence[int]) -> dict[int, list[Image]]:
    """``{cell_id: images, oldest first}``; a cell with none is absent."""
    found: dict[int, list[Image]] = {}
    for start in range(0, len(cell_ids), 500):
        part = list(cell_ids[start : start + 500])
        marks = ",".join("?" * len(part))
        for row in conn.execute(
            f"SELECT {_IMAGE_COLUMNS} FROM images i WHERE i.cell_id IN ({marks}) ORDER BY i.rowid",
            part,
        ):
            found.setdefault(int(row["cell_id"]), []).append(_image(row))
    return found


def of_run(conn: sqlite3.Connection, run_id: str) -> dict[int, list[Image]]:
    """:func:`of_cells` for every cell of a run."""
    found: dict[int, list[Image]] = {}
    for row in conn.execute(
        f"SELECT {_IMAGE_COLUMNS} FROM cells c JOIN images i ON i.cell_id = c.id"
        " WHERE c.run_id = ? ORDER BY i.rowid",
        (run_id,),
    ):
        found.setdefault(int(row["cell_id"]), []).append(_image(row))
    return found


# --- image cells ----------------------------------------------------------------


def cells_of_columns(
    conn: sqlite3.Connection, run_id: str, column_ids: Collection[str]
) -> list[ImageCell]:
    """The run's cells of these columns, by row."""
    if not column_ids:
        return []
    marks = ",".join("?" * len(column_ids))
    rows = conn.execute(
        f"SELECT {_CELL_COLUMNS} FROM cells c LEFT JOIN reviews r ON {_LATEST_REVIEW}"
        f" WHERE c.run_id = ? AND c.column_id IN ({marks}) ORDER BY c.row_idx, c.id",
        (run_id, *column_ids),
    )
    return [_cell(row) for row in rows]


def run_ids_of_cells(conn: sqlite3.Connection, cell_ids: Sequence[int]) -> list[str]:
    """The runs these cells belong to, oldest first. Unknown ids name none."""
    found: set[str] = set()
    for start in range(0, len(cell_ids), 500):
        part = list(cell_ids[start : start + 500])
        marks = ",".join("?" * len(part))
        rows = conn.execute(f"SELECT DISTINCT run_id FROM cells WHERE id IN ({marks})", part)
        found.update(str(row[0]) for row in rows)
    ordered = conn.execute("SELECT id FROM runs ORDER BY created_at, rowid")
    return [str(row[0]) for row in ordered if str(row[0]) in found]


def gallery(
    conn: sqlite3.Connection,
    columns: Sequence[tuple[str, str, int, int]],
    *,
    wanted: str = "all",
    offset: int = 0,
    limit: int = 100,
    cell_id: int | None = None,
) -> tuple[dict[str, int], list[ImageCell]]:
    """The image cells of ``columns``, ``(run_id, column_id, run place, column
    place)`` each, that hold an image or failed: how many pass each filter, and
    one page of those that pass ``wanted``, ordered by run place, row and column
    place."""
    listed = json.dumps([list(entry) for entry in columns])
    one = "" if cell_id is None else " AND c.id = ?"
    found = (
        "WITH wanted AS (SELECT json_extract(value, '$[0]') AS run_id,"
        " json_extract(value, '$[1]') AS column_id, json_extract(value, '$[2]') AS run_place,"
        " json_extract(value, '$[3]') AS column_place FROM json_each(?)),"
        f" found AS (SELECT {_CELL_COLUMNS}, r.action AS action, w.run_place, w.column_place"
        " FROM wanted w JOIN cells c ON c.run_id = w.run_id AND c.column_id = w.column_id"
        f" LEFT JOIN reviews r ON {_LATEST_REVIEW}"
        " WHERE (c.status = 'failed'"
        f" OR EXISTS (SELECT 1 FROM images i WHERE i.cell_id = c.id)){one})"
    )
    params: list[Any] = [listed] if cell_id is None else [listed, cell_id]
    totals = ", ".join(f"IFNULL(SUM({condition}), 0)" for condition in FILTERS.values())
    counted = conn.execute(f"{found} SELECT {totals} FROM found", params).fetchone()
    counts = {name: int(counted[place]) for place, name in enumerate(FILTERS)}
    rows = conn.execute(
        f"{found} SELECT * FROM found WHERE {FILTERS[wanted]}"
        " ORDER BY run_place, row_idx, column_place LIMIT ? OFFSET ?",
        [*params, limit, offset],
    )
    return counts, [_cell(row) for row in rows]


# --- seeds ----------------------------------------------------------------------


def shown_seed(conn: sqlite3.Connection, cell_id: int) -> int | None:
    """The seed of the image the cell shows, else of its newest one."""
    row = conn.execute(
        "SELECT i.seed FROM cells c JOIN images i ON i.cell_id = c.id WHERE c.id = ?"
        f" ORDER BY i.file = {_SHOWN.format(cell='c')} DESC, i.current DESC, i.rowid DESC LIMIT 1",
        (cell_id,),
    ).fetchone()
    return int(row[0]) if row is not None else None


def set_seed(conn: sqlite3.Connection, cell_id: int, seed: int) -> None:
    """The seed wanted for the cell's next generation."""
    with write(conn):
        conn.execute("UPDATE cells SET seed = ? WHERE id = ?", (seed, cell_id))


def reseed_failed(conn: sqlite3.Connection, run_id: str, column_ids: Collection[str]) -> None:
    """A new random seed for each failed cell of these columns: asking again
    with the seed that failed could only fail again."""
    if not column_ids:
        return
    marks = ",".join("?" * len(column_ids))
    with write(conn):
        conn.execute(
            "UPDATE cells SET seed = random() & 4294967295"
            f" WHERE run_id = ? AND status = 'failed' AND column_id IN ({marks})",
            (run_id, *column_ids),
        )


def set_seeds_from(conn: sqlite3.Connection, run_id: str, source_run_id: str) -> None:
    with write(conn):
        conn.execute("UPDATE runs SET seeds_from = ? WHERE id = ?", (source_run_id, run_id))


def copy_seeds(
    conn: sqlite3.Connection, run_id: str, source_run_id: str, row_from: int, row_to: int
) -> None:
    """Give the pending cells of these rows the seed ``source_run_id`` used for
    the same row and column (§22)."""
    with write(conn):
        conn.execute(
            "UPDATE cells SET seed = (SELECT i.seed FROM cells s"
            " JOIN images i ON i.cell_id = s.id WHERE s.run_id = ?"
            " AND s.row_idx = cells.row_idx AND s.column_id = cells.column_id"
            f" ORDER BY i.file = {_SHOWN.format(cell='s')} DESC, i.current DESC, i.rowid DESC"
            " LIMIT 1) WHERE run_id = ? AND row_idx BETWEEN ? AND ? AND status = 'pending'"
            " AND seed IS NULL",
            (source_run_id, run_id, row_from, row_to),
        )
