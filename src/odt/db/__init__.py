"""SQLite storage for ODT v2: migration 0001_init.sql (DESIGN §5), connection factory, repositories.

All SQL lives in this package; no ORM (DESIGN §3). Entry points:

- ``connection.open_db(path)`` — connect (WAL, foreign keys, busy_timeout 5 s)
  and apply every pending migration;
- ``connection.write(conn)`` — one ``BEGIN IMMEDIATE`` transaction;
- the ``repo_*`` modules — synchronous repositories with typed dataclass
  results. Async callers wrap them in ``asyncio.to_thread`` (T15+, not T11).
"""

from odt.db.connection import BUSY_TIMEOUT_MS, connect, open_db, write
from odt.db.migrate import applied_versions, migrate

__all__ = [
    "BUSY_TIMEOUT_MS",
    "applied_versions",
    "connect",
    "migrate",
    "open_db",
    "write",
]
