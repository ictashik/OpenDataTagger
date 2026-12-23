"""Night shift (DESIGN §24, §26): when each machine takes new work, as the
server's clock stands. Hours are set by a person, with
``PATCH /api/machines/{id}``; a run's start time with the run."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from odt.api.deps import State
from odt.db import repo_fleet
from odt.domain import schedule
from odt.engine import runs

router = APIRouter(tags=["schedule"])


class WindowOut(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    days: list[int] | None
    """The days it begins on, Monday = 0; null: every day."""
    start: str = Field(alias="from")
    end: str = Field(alias="to")


class MachineHours(BaseModel):
    machine_id: str
    hours: list[WindowOut] | None
    """Null: any time."""
    closed: str | None
    """Why its hours keep new work off it now, and until when; else null."""


class ScheduleOut(BaseModel):
    now: str
    """The server's clock with its offset: hours are in its local time."""
    machines: list[MachineHours]


def _windows(hours: str | None) -> list[dict[str, Any]] | None:
    try:
        windows = schedule.decode_hours(hours)
    except schedule.ScheduleError:
        return []  # ``closed`` says that they cannot be read
    if windows is None:
        return None
    return [{"days": None} | window.as_json() for window in windows]


@router.get("/schedule")
def get_schedule(state: State) -> ScheduleOut:
    """Every machine's hours and whether they let it work now. Writes nothing."""
    with state.db(readonly=True) as conn:
        machines = repo_fleet.list_machines(conn)
    now = runs.local_now()
    return ScheduleOut.model_validate(
        {
            "now": now.isoformat(timespec="seconds"),
            "machines": [
                {
                    "machine_id": machine.id,
                    "hours": _windows(machine.hours),
                    "closed": schedule.machine_closed(machine.hours, now),
                }
                for machine in machines
            ],
        }
    )
