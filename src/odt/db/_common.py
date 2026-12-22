"""Small shared helpers for the repositories: ids, timestamps, JSON columns."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any


def new_id() -> str:
    """A primary key: uuid4 hex (DESIGN §5, projects.id comment)."""
    return uuid.uuid4().hex


def now() -> str:
    """Current UTC time as an ISO-8601 string, for the *_at TEXT columns."""
    return datetime.now(timezone.utc).isoformat()


def dumps(value: Any) -> str:
    """Compact JSON for the TEXT columns that hold JSON lists/objects."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def loads(text: str) -> Any:
    return json.loads(text)


def tuple_or_none(value: Any) -> tuple[str, ...] | None:
    """A JSON list column read back as a tuple, or None for SQL NULL."""
    if value is None:
        return None
    return tuple(str(item) for item in json.loads(value))


def json_list(values: Sequence[str]) -> str:
    return dumps(list(values))
