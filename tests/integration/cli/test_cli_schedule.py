"""``odt machine hours`` and ``odt run --at`` (DESIGN §24, §26), against a fake
Ollama. The server's clock is one the test holds."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from cli_helpers import Run

from odt.engine import runs

NOON = datetime(2026, 1, 5, 12).astimezone()  # a Monday
TONIGHT = datetime(2026, 1, 5, 22).astimezone()


@pytest.fixture(autouse=True)
def noon(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runs, "local_now", lambda: NOON)


@pytest.fixture
def desk(odt: Run, url: str) -> str:
    assert odt("host", "add", "desk", url, "--kind", "ollama").code == 0
    return "desk/desk"


def test_machine_hours_are_set_said_and_cleared(odt: Run, desk: str) -> None:
    lunch = NOON.replace(hour=12, minute=30).isoformat(timespec="minutes")
    said = f"Now it is outside its hours until {lunch}."

    made = odt("machine", "hours", desk, "22:00-07:00", "12:30-13:00")

    assert made.code == 0, made.err
    assert f"{desk} takes new work 22:00-07:00, 12:30-13:00 (the server's time)." in made.out
    assert said in made.out
    assert odt("machine", "hours", desk).out == made.out  # no window: only says
    [host] = odt("host", "list", "--json").json()
    assert host["machines"][0]["hours"] == [
        {"from": "22:00", "to": "07:00"},
        {"from": "12:30", "to": "13:00"},
    ]

    open_now = odt("machine", "hours", desk, "09:00-17:00")
    assert open_now.out == f"{desk} takes new work 09:00-17:00 (the server's time).\n"
    cleared = odt("machine", "hours", desk, "always", "--json")
    assert cleared.json()["hours"] is None
    assert odt("machine", "hours", desk).out == f"{desk} takes new work at any time.\n"


@pytest.mark.parametrize(
    "windows",
    [["25:00-07:00"], ["22:00"], ["22:00-22:00"], ["always", "22:00-07:00"], ["never"]],
)
def test_bad_hours_are_refused_and_change_nothing(odt: Run, desk: str, windows: list[str]) -> None:
    assert odt("machine", "hours", desk, "09:00-17:00").code == 0

    refused = odt("machine", "hours", desk, *windows)

    assert refused.code == 1 and refused.err.startswith("odt: ")
    assert "09:00-17:00" in odt("machine", "hours", desk).out


def test_hours_of_an_unknown_machine(odt: Run, desk: str) -> None:
    refused = odt("machine", "hours", "desk/other", "always")
    assert refused.code == 1 and "there is no machine 'desk/other'" in refused.err


def test_run_at_makes_a_run_that_waits(odt: Run, desk: str, files: tuple[Path, Path]) -> None:
    data, config = files
    assert odt("project", "create", "p", "--data", data, "--config", config).code == 0
    assert odt("machine", "hours", desk, "22:00-07:00").code == 0

    made = odt("run", "p", "--model", "fake-model", "--at", "22:00")

    said = f"scheduled to start at {TONIGHT.isoformat()}"
    assert made.code == 0, made.err
    assert f"{desk}: will be used" in made.out  # as it will be at 22:00
    assert f"The run will wait: {said}" in made.out
    assert "): waiting." in made.out
    [summary] = odt("status", "--json").json()
    assert (summary["status"], summary["wait_reason"]) == ("waiting", said)


@pytest.mark.parametrize(
    ("when", "said"), [("2026-01-05 11:00", "has passed"), ("later", "is not a time")]
)
def test_run_at_a_time_that_cannot_be_is_refused(
    odt: Run, desk: str, files: tuple[Path, Path], when: str, said: str
) -> None:
    data, config = files
    assert odt("project", "create", "p", "--data", data, "--config", config).code == 0

    refused = odt("run", "p", "--model", "fake-model", "--at", when)

    assert refused.code == 1 and refused.err.startswith("odt: --at: ") and said in refused.err
    assert odt("status", "--json").json() == []
