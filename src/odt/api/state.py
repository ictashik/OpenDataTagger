"""What the running server holds: settings, the database, who is signed in.

Nothing here happens until the lifespan starts, so building the app (to read its
OpenAPI document) touches no file.
"""

from __future__ import annotations

import asyncio
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from odt.api.auth import LoginLimiter, PairingCodes, Sessions, load_token
from odt.api.usage import TokenTotals
from odt.db import connect, open_db
from odt.engine import database_path, default_data_dir
from odt.engine.notify import webhook_url_from_env
from odt.engine.runs import DB_FILENAME
from odt.ingest import MAX_BYTES

__all__ = ["DB_FILENAME", "ServerState", "Settings"]


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    admin_token: str | None
    max_upload_bytes: int
    allowed_hosts: frozenset[str]
    web_dir: Path | None
    """``ODT_WEB_DIR``; None looks for the built app in the usual places."""
    webhook_url: str | None
    """``ODT_WEBHOOK_URL``, for the engine this server runs."""

    @classmethod
    def from_env(cls) -> Settings:
        env = os.environ
        megabytes = env.get("ODT_MAX_UPLOAD_MB", "").strip()
        if megabytes and not (megabytes.isdigit() and int(megabytes) > 0):
            raise ValueError(f"ODT_MAX_UPLOAD_MB must be a number of megabytes, not {megabytes!r}")
        hosts = env.get("ODT_ALLOWED_HOSTS", "").split(",")
        web = env.get("ODT_WEB_DIR", "").strip()
        return cls(
            data_dir=default_data_dir(),
            admin_token=env.get("ODT_ADMIN_TOKEN", "").strip() or None,
            max_upload_bytes=int(megabytes) * 1024 * 1024 if megabytes else MAX_BYTES,
            allowed_hosts=frozenset(h.strip().lower().rstrip(".") for h in hosts if h.strip()),
            web_dir=Path(web).expanduser() if web else None,
            webhook_url=webhook_url_from_env(),
        )


class ServerState:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        directory = settings.data_dir
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = database_path(directory)
        open_db(self.database).close()  # create and migrate once, before any request
        self.token, self.new_token_file = load_token(directory, settings.admin_token)
        self.sessions = Sessions(self.token)
        self.pairing = PairingCodes()
        self.limiter = LoginLimiter()
        self.token_totals = TokenTotals()
        #: Set when the server is shutting down: event streams end themselves.
        self.stopping = asyncio.Event()

    @contextmanager
    def db(self, *, readonly: bool = False) -> Iterator[sqlite3.Connection]:
        """A connection for one unit of work, on the calling thread.

        ``readonly`` is for every GET: SQLite itself then refuses a write (I5).
        """
        conn = connect(self.database)
        try:
            if readonly:
                conn.execute("PRAGMA query_only=ON")
            yield conn
        finally:
            conn.close()
