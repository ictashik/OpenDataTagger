"""Hours and start times (DESIGN §24): midnight, days of the week and the nights
the clocks change. No clock is read: every moment is given."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from odt.domain.schedule import (
    ScheduleError,
    Window,
    decode_hours,
    encode_hours,
    is_open,
    machine_closed,
    next_opening,
    parse_at,
    parse_window,
    start_time,
    windows_of,
)

#: Its clocks went forward at 02:00 on 29 March 2026, back at 03:00 on 25 October.
BERLIN = ZoneInfo("Europe/Berlin")
NIGHT = parse_window("22:00-07:00")


def local(month: int, day: int, hour: int, minute: int = 0, fold: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=BERLIN, fold=fold)


def shown(moment: datetime | None) -> str:
    assert moment is not None
    return moment.astimezone(BERLIN).isoformat(timespec="minutes")


def opens(window: str, moment: datetime) -> str:
    return shown(next_opening([parse_window(window)], moment, BERLIN))


def test_windows_are_read_and_written_as_stored() -> None:
    stored = '[{"days":[0,4],"from":"22:00","to":"07:00"},{"from":"12:00","to":"24:00"}]'
    windows = decode_hours(stored)
    assert windows == (Window(22 * 60, 7 * 60, (0, 4)), Window(12 * 60, 24 * 60))
    assert encode_hours(windows) == stored
    assert [str(window) for window in windows or ()] == ["Mon Fri 22:00-07:00", "12:00-24:00"]
    assert decode_hours(None) is None and encode_hours(None) is None


def test_days_are_put_in_order_and_all_seven_are_every_day() -> None:
    [weekend] = windows_of([{"days": [6, 5, 6], "from": "0:00", "to": "24:00"}])
    assert weekend == Window(0, 24 * 60, (5, 6))
    [always] = windows_of([{"days": list(range(7)), "from": "22:00", "to": "07:00"}])
    assert always.days is None


@pytest.mark.parametrize(
    "value",
    [
        [],
        "22:00-07:00",
        [{"from": "22:00"}],
        [{"from": "22:00", "to": "07:00", "day": [1]}],
        [{"from": "22:00", "to": "22:00"}],
        [{"from": "24:00", "to": "07:00"}],
        [{"from": "22:00", "to": "7"}],
        [{"from": 22, "to": "07:00"}],
        [{"days": [], "from": "22:00", "to": "07:00"}],
        [{"days": [7], "from": "22:00", "to": "07:00"}],
        [{"days": [True], "from": "22:00", "to": "07:00"}],
        [{"days": "1", "from": "22:00", "to": "07:00"}],
        [{"from": "22:00", "to": "07:00"}] * 51,
    ],
)
def test_hours_that_make_no_sense_are_refused(value: Any) -> None:
    with pytest.raises(ScheduleError):
        windows_of(value)


@pytest.mark.parametrize("text", ["22:00", "always", "25:00-07:00", "22:60-07:00", "22:00-07:00-"])
def test_a_window_that_cannot_be_read_is_refused(text: str) -> None:
    with pytest.raises(ScheduleError):
        parse_window(text)


@pytest.mark.parametrize(
    ("day", "hour", "minute", "expected"),
    [  # 9 January 2026 is a Friday; only the night that begins on it is open
        (9, 6, 0, False),
        (9, 21, 59, False),
        (9, 22, 0, True),
        (10, 0, 0, True),
        (10, 6, 59, True),
        (10, 7, 0, False),
        (10, 22, 0, False),
    ],
)
def test_a_window_across_midnight_belongs_to_the_day_it_begins(
    day: int, hour: int, minute: int, expected: bool
) -> None:
    friday = Window(22 * 60, 7 * 60, (4,))
    assert is_open([friday], local(1, day, hour, minute)) is expected


def test_a_sunday_night_is_open_on_monday_morning() -> None:
    sunday = Window(22 * 60, 7 * 60, (6,))
    assert is_open([sunday], local(1, 12, 3))  # a Monday
    assert not is_open([sunday], local(1, 13, 3))


def test_the_next_opening_passes_over_closed_days() -> None:
    weeknights = [Window(22 * 60, 7 * 60, (0, 1, 2, 3, 4))]
    saturday = local(1, 10, 12)
    assert shown(next_opening(weeknights, saturday, BERLIN)) == "2026-01-12T22:00+01:00"
    assert next_opening(weeknights, local(1, 12, 23), BERLIN) == local(1, 12, 23)


def test_the_night_the_clocks_go_forward() -> None:
    before = local(3, 28, 23)
    assert is_open([NIGHT], before)
    said = "outside its hours until 2026-03-29T22:00+02:00"
    hours = encode_hours([NIGHT])
    assert machine_closed(hours, local(3, 29, 6, 59), BERLIN) is None
    assert machine_closed(hours, local(3, 29, 7), BERLIN) == said
    # 02:30 is skipped: the clock jumps from 01:59 into the window, at 03:00.
    assert opens("02:30-04:00", local(3, 29, 1)) == "2026-03-29T03:00+02:00"
    # A window wholly inside the skipped hour has no time that night.
    assert opens("02:10-02:40", local(3, 29, 1)) == "2026-03-30T02:10+02:00"


def test_the_night_the_clocks_go_back() -> None:
    # 02:00 to 02:59 come twice, and the window is open both times until 02:30.
    early = [parse_window("01:00-02:30")]
    assert is_open(early, local(10, 25, 2, 15, fold=1).astimezone(BERLIN))
    assert opens("01:00-02:30", local(10, 25, 2, 45)) == "2026-10-25T02:00+01:00"
    assert opens("02:30-02:45", local(10, 25, 2, 50)) == "2026-10-25T02:30+01:00"
    later = machine_closed(encode_hours(early), local(10, 25, 2, 45, fold=1), BERLIN)
    assert later == "outside its hours until 2026-10-26T01:00+01:00"


def test_a_moment_in_any_offset_is_read_on_the_server_clock() -> None:
    hours = encode_hours([NIGHT])
    in_utc = datetime(2026, 1, 9, 21, 30, tzinfo=timezone.utc)  # 22:30 in Berlin
    assert machine_closed(hours, in_utc, BERLIN) is None
    assert machine_closed(hours, in_utc, timezone.utc) is not None


def test_hours_that_cannot_be_read_keep_work_off() -> None:
    for stored in ("", "{}", "[]", "not json", '[{"from": "x", "to": "y"}]'):
        reason = machine_closed(stored, local(1, 9, 23), BERLIN)
        assert reason == "its hours cannot be read; set them again", stored


def test_a_start_time_is_stored_in_the_server_offset() -> None:
    assert start_time("2026-12-23T21:00:00.000Z", BERLIN) == "2026-12-23T22:00:00+01:00"
    assert start_time("2026-07-01T22:00+02:00", BERLIN) == "2026-07-01T22:00:00+02:00"


@pytest.mark.parametrize(
    "value",
    ["", "tonight", "22:00", "2026-12-23T22:00:00", "2026-12-23", "9999-12-31T23:59:00Z"],
)
def test_a_start_time_must_be_one_instant(value: str) -> None:
    with pytest.raises(ScheduleError, match="offset"):
        start_time(value, BERLIN)


@pytest.mark.parametrize(
    ("now", "text", "expected"),
    [
        (local(1, 9, 12), "22:00", "2026-01-09T22:00:00+01:00"),
        (local(1, 9, 23), "22:00", "2026-01-10T22:00:00+01:00"),
        (local(1, 9, 22), "22:00", "2026-01-10T22:00:00+01:00"),
        (local(1, 9, 23, 30), "0:15", "2026-01-10T00:15:00+01:00"),
        # skipped that night: read as the clocks will then show it
        (local(3, 29, 1), "02:30", "2026-03-29T03:30:00+02:00"),
        # between its two showings, the second is next
        (local(10, 25, 2, 45), "02:30", "2026-10-25T02:30:00+01:00"),
        (local(10, 25, 1), "02:30", "2026-10-25T02:30:00+02:00"),
        (local(1, 9, 12), "2026-12-24 22:00", "2026-12-24T22:00:00+01:00"),
        (local(1, 9, 12), "2026-01-09T13:00Z", "2026-01-09T14:00:00+01:00"),
    ],
)
def test_at_names_the_next_such_time(now: datetime, text: str, expected: str) -> None:
    assert parse_at(text, now, BERLIN) == expected


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("2026-01-09 11:00", "has passed"),
        ("2026-01-10", "is not a time"),
        ("soon", "is not a time"),
        ("24:00", "is not a time"),
        ("2026-13-01 22:00", "is not a time"),
    ],
)
def test_at_refuses_what_it_cannot_mean(text: str, said: str) -> None:
    with pytest.raises(ScheduleError, match=said):
        parse_at(text, local(1, 9, 12), BERLIN)


def test_without_a_zone_the_system_clock_is_the_server_clock() -> None:
    """As the engine calls it: a wall-clock time here, whatever here is."""
    now = datetime(2026, 1, 9, 12).astimezone()
    start = datetime.fromisoformat(parse_at("22:00", now))
    assert start - now == timedelta(hours=10)
    hours = encode_hours([NIGHT])
    said = machine_closed(hours, now)
    assert said == f"outside its hours until {start.isoformat(timespec='minutes')}"
    assert machine_closed(hours, start) is None
