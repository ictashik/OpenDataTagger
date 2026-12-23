"""When machines and runs may work (DESIGN §24).

A stub until T48: every machine is open. The engine already asks these two
questions, so T48 changes only this module for the rule itself.
"""

from __future__ import annotations

from datetime import datetime


def machine_closed(hours: str | None, moment: datetime) -> str | None:
    """Why a machine with these ``hours`` (the stored JSON) takes no new work at
    ``moment``, or None when it is open. Always open for now."""
    return None


def not_started(start_after: str | None, moment: datetime) -> str | None:
    """Why a run takes no work at ``moment``, or None when it may. ``moment``
    and ``start_after`` both carry an offset."""
    if start_after is None or datetime.fromisoformat(start_after) <= moment:
        return None
    return f"scheduled to start at {start_after}"
