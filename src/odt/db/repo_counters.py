"""Counters: the global change counter that gives every cell write its ``seq``.

DESIGN §5: "``seq`` is taken from ``counters`` inside that transaction, because
the CLI and the server may both write." Never compute a seq in Python: always
``next_value`` inside the write transaction that stamps the cell, so two
processes serialise on the database lock and never share a seq.
"""

from __future__ import annotations

import sqlite3

#: The counter name used for cell seq (0001_init.sql comment: 'cell_seq').
CELL_SEQ = "cell_seq"

# Increment-then-read in one statement pair; both run inside the caller's
# BEGIN IMMEDIATE transaction, so the read sees exactly this increment. The
# first insert starts the counter at 0 and adds ``amount``; later inserts
# increment by ``amount``.
_BUMP = (
    "INSERT INTO counters (name, value) VALUES (?, ?) "
    "ON CONFLICT(name) DO UPDATE SET value = value + excluded.value"
)


def next_value(conn: sqlite3.Connection, name: str, amount: int = 1) -> int:
    """Increment counter ``name`` by ``amount`` and return the new value.

    Must be called inside a write transaction (``connection.write``). The first
    call for a name starts it at 0 and returns ``amount``.
    """
    conn.execute(_BUMP, (name, amount))
    row = conn.execute("SELECT value FROM counters WHERE name = ?", (name,)).fetchone()
    if row is None:  # pragma: no cover — the upsert above guarantees the row
        raise RuntimeError(f"counter {name!r} vanished mid-transaction")
    return int(row[0])


def current_value(conn: sqlite3.Connection, name: str) -> int:
    """The current value of a counter without changing it; 0 when unseen."""
    row = conn.execute("SELECT value FROM counters WHERE name = ?", (name,)).fetchone()
    return int(row[0]) if row is not None else 0
