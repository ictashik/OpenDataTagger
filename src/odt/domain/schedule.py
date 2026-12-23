"""When machines and runs may work (DESIGN §24).

``machines.hours`` is a JSON list of windows in the server's local time::

    [{"days": [0, 1, 2, 3, 4], "from": "22:00", "to": "07:00"}]

``days`` (Monday = 0) may be left out: every day. A window whose ``to`` is
earlier than its ``from`` crosses midnight, and ``days`` are those it begins on.
``to`` may also be ``24:00``. NULL means any time. A window is a span of the
wall clock: the night the clocks change it lasts an hour more or less, and a
clock that jumps into it opens it.

No I/O and no clock. Every question is about a ``moment`` that carries an
offset, and ``zone`` is the server's time zone (None: the system's local one).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any

#: The most windows one machine may have.
MAX_WINDOWS = 50

_DAY = 24 * 60
_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_CLOCK = re.compile(r"([01]?[0-9]|2[0-3]):([0-5][0-9])")


class ScheduleError(ValueError):
    """Hours or a time that cannot be understood. The message is for a person."""


@dataclass(frozen=True)
class Window:
    """One span of the day in which a machine takes new work."""

    start: int
    """Minutes after midnight."""
    end: int
    """Minutes after midnight, up to 24 * 60; less than ``start``: the next day."""
    days: tuple[int, ...] | None = None
    """The days it begins on, Monday = 0; None: every day."""

    def covers(self, weekday: int, minute: int) -> bool:
        """Whether the clock showing ``minute`` on ``weekday`` is inside it."""

        def begins(day: int) -> bool:
            return self.days is None or day % 7 in self.days

        if self.start < self.end:
            return begins(weekday) and self.start <= minute < self.end
        return (begins(weekday) and minute >= self.start) or (
            begins(weekday - 1) and minute < self.end
        )

    def as_json(self) -> dict[str, Any]:
        """As ``machines.hours`` and the API hold it."""
        value: dict[str, Any] = {} if self.days is None else {"days": list(self.days)}
        return value | {"from": _written(self.start), "to": _written(self.end)}

    def __str__(self) -> str:
        days = "" if self.days is None else " ".join(_DAY_NAMES[day] for day in self.days) + " "
        return f"{days}{_written(self.start)}-{_written(self.end)}"


def _written(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _minutes(text: object, *, end: bool = False) -> int:
    if isinstance(text, str):
        if end and text == "24:00":
            return _DAY
        if (found := _CLOCK.fullmatch(text)) is not None:
            return int(found[1]) * 60 + int(found[2])
    raise ScheduleError(f"{text!r} is not a time of day; write it like 22:00")


# --- reading and writing hours ------------------------------------------------


def window_of(value: object) -> Window:
    """One window as JSON gives it, checked."""
    if not isinstance(value, Mapping) or not {"from", "to"} <= value.keys() <= {
        "days",
        "from",
        "to",
    }:
        raise ScheduleError('a window has "from", "to" and, if not every day, "days"')
    start, end = _minutes(value["from"]), _minutes(value["to"], end=True)
    if start == end:
        raise ScheduleError(
            f"a window from {value['from']} to {value['to']} is empty;"
            " the whole day is 00:00 to 24:00"
        )
    days = value.get("days")
    if days is not None:
        if (
            not isinstance(days, list | tuple)
            or not days
            or any(type(day) is not int or not 0 <= day <= 6 for day in days)
        ):
            raise ScheduleError('"days" is a list of 0 (Monday) to 6 (Sunday), with at least one')
        days = tuple(sorted(set(days)))
        if len(days) == 7:
            days = None
    return Window(start, end, days)


def windows_of(values: object) -> tuple[Window, ...]:
    """A machine's windows, checked. An empty list is refused: it would never
    open, which is what draining a machine is for."""
    if not isinstance(values, list | tuple) or not 1 <= len(values) <= MAX_WINDOWS:
        raise ScheduleError(f"hours are 1 to {MAX_WINDOWS} windows; for any time, clear them")
    return tuple(window_of(value) for value in values)


def parse_window(text: str) -> Window:
    """``22:00-07:00``, as ``odt machine hours`` takes it."""
    start, dash, end = text.strip().partition("-")
    if not dash:
        raise ScheduleError(f"{text!r} is not a window; write it like 22:00-07:00")
    return window_of({"from": start, "to": end})


def encode_hours(windows: Sequence[Window] | None) -> str | None:
    """What ``machines.hours`` stores."""
    if windows is None:
        return None
    return json.dumps([window.as_json() for window in windows], separators=(",", ":"))


def decode_hours(hours: str | None) -> tuple[Window, ...] | None:
    """The stored hours; None for any time."""
    if hours is None:
        return None
    try:
        values = json.loads(hours)
    except (ValueError, RecursionError) as error:
        raise ScheduleError("the stored hours are not JSON") from error
    return windows_of(values)


# --- the clock ----------------------------------------------------------------


def is_open(windows: Sequence[Window], local: datetime) -> bool:
    """Whether the wall clock ``local`` shows is inside one of ``windows``."""
    minute = local.hour * 60 + local.minute
    return any(window.covers(local.weekday(), minute) for window in windows)


def _at(day: date, minutes: int, zone: tzinfo | None, fold: int = 0) -> datetime:
    """The instant, in UTC, at which the clock shows that time of that day.

    A time the clocks show twice is the first with ``fold`` 0, the second with
    1. One they skip is read with the offset before the change (``fold`` 0).
    """
    wall = datetime.combine(day, time(minutes // 60, minutes % 60), tzinfo=zone)
    return wall.replace(fold=fold).astimezone(timezone.utc)


def _clock_changes(day: date, zone: tzinfo | None) -> Iterator[datetime]:
    """The instant of ``day``, if any, at which the clock jumps."""
    first, last = _at(day, 0, zone), _at(day + timedelta(days=1), 0, zone)
    before = first.astimezone(zone).utcoffset()
    if last.astimezone(zone).utcoffset() == before:
        return
    minute = timedelta(minutes=1)
    low, high = 0, (last - first) // minute
    while high - low > 1:
        middle = (low + high) // 2
        if (first + middle * minute).astimezone(zone).utcoffset() == before:
            low = middle
        else:
            high = middle
    yield first + high * minute


def next_opening(
    windows: Sequence[Window], moment: datetime, zone: tzinfo | None = None
) -> datetime | None:
    """The first instant from ``moment`` on at which the clock is inside one of
    ``windows``; ``moment`` itself when it is. None: not within a week."""
    now = moment.astimezone(timezone.utc)
    if is_open(windows, now.astimezone(zone)):
        return now
    # A clock enters a window when it reaches its start, or jumps into it.
    today = now.astimezone(zone).date()
    candidates: list[datetime] = []
    for offset in range(-1, 10):
        day = today + timedelta(days=offset)
        candidates += _clock_changes(day, zone)
        candidates += (_at(day, w.start, zone, fold) for w in windows for fold in (0, 1))
    return next(
        (at for at in sorted(candidates) if at > now and is_open(windows, at.astimezone(zone))),
        None,
    )


# --- the two questions of the engine ------------------------------------------


def machine_closed(hours: str | None, moment: datetime, zone: tzinfo | None = None) -> str | None:
    """Why a machine with these ``hours`` (the stored JSON) takes no new work at
    ``moment``, or None when it is open.

    Hours that cannot be read close the machine: they were set to keep work off.
    """
    try:
        windows = decode_hours(hours)
    except ScheduleError:
        return "its hours cannot be read; set them again"
    if windows is None or is_open(windows, moment.astimezone(zone)):
        return None
    opens = next_opening(windows, moment, zone)
    if opens is None:
        return "outside its hours"
    return f"outside its hours until {opens.astimezone(zone).isoformat(timespec='minutes')}"


def not_started(start_after: str | None, moment: datetime) -> str | None:
    """Why a run takes no work at ``moment``, or None when it may. ``moment``
    and ``start_after`` both carry an offset."""
    if start_after is None or datetime.fromisoformat(start_after) <= moment:
        return None
    return f"scheduled to start at {start_after}"


# --- the start time a person gives --------------------------------------------


def start_time(value: str, zone: tzinfo | None = None) -> str:
    """A ``start_after`` as it is stored: ISO-8601, with the server's offset.
    It must carry an offset, so that it means one instant."""
    wrong = f"{value!r} is not a time with an offset, like 2026-12-24T22:00:00+01:00"
    try:
        moment = datetime.fromisoformat(value.strip())
        if moment.utcoffset() is None:
            raise ScheduleError(wrong)
        return moment.astimezone(zone).isoformat()
    except (ValueError, OverflowError, OSError) as error:
        raise ScheduleError(wrong) from error


def parse_at(text: str, now: datetime, zone: tzinfo | None = None) -> str:
    """What ``odt run --at TIME`` means, as :func:`start_time` writes it.

    ``22:00`` is the next time the server's clock shows it. A date and time is
    in the server's time zone unless it has an offset, and one that has passed
    is refused: it is more likely a slip than a wish to start now.
    """
    text = text.strip()
    current = now.astimezone(timezone.utc)
    if _CLOCK.fullmatch(text):
        minutes = _minutes(text)
        today = now.astimezone(zone).date()
        for offset in range(3):
            day = today + timedelta(days=offset)
            wall = datetime.combine(day, time(minutes // 60, minutes % 60))
            found = [_at(day, minutes, zone, fold) for fold in (0, 1)]
            shown = [at for at in found if at.astimezone(zone).replace(tzinfo=None) == wall]
            # A time the clocks skip that night is read as they will then show it.
            for at in sorted(shown) or found[:1]:
                if at > current:
                    return at.astimezone(zone).isoformat()
    wrong = f"{text!r} is not a time; write 22:00, or 2026-12-24 22:00"
    if len(text) <= len("2026-12-24"):  # a date alone would mean midnight
        raise ScheduleError(wrong)
    try:
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None and zone is not None:
            moment = moment.replace(tzinfo=zone)
        instant = moment.astimezone(timezone.utc)  # naive: the system's local time
        if instant <= current:
            raise ScheduleError(f"{text} has passed")
        return instant.astimezone(zone).isoformat()
    except ScheduleError:
        raise
    except (ValueError, OverflowError, OSError) as error:
        raise ScheduleError(wrong) from error
