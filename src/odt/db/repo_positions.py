"""Where the graph view has each output column (DESIGN §24, ``node_positions``).

A position is how the graph is drawn, not a setting of the column: saving one
touches no ``column_versions`` row, so moving a node never makes a version.
"""

from __future__ import annotations

import sqlite3

from odt.db.connection import write


def list_positions(conn: sqlite3.Connection, project_id: str) -> dict[str, tuple[float, float]]:
    """``{column_id: (x, y)}`` for every column of the project that has one."""
    rows = conn.execute(
        "SELECT p.column_id, p.x, p.y FROM node_positions p"
        " JOIN columns c ON c.id = p.column_id WHERE c.project_id = ?",
        (project_id,),
    )
    return {str(row["column_id"]): (float(row["x"]), float(row["y"])) for row in rows}


def set_node_position(conn: sqlite3.Connection, column_id: str, x: float, y: float) -> None:
    """Keep where a column's node was put. An unknown column is refused by the
    foreign key (``sqlite3.IntegrityError``)."""
    with write(conn):
        conn.execute(
            "INSERT INTO node_positions (column_id, x, y) VALUES (?, ?, ?)"
            " ON CONFLICT (column_id) DO UPDATE SET x = excluded.x, y = excluded.y",
            (column_id, x, y),
        )
