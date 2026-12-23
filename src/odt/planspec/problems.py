"""What is wrong with a plan, and where."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

#: How much of a message is kept: they can quote values from the plan.
_MESSAGE_LIMIT = 300


@dataclass(frozen=True)
class Problem:
    """One thing wrong: ``pointer`` is a JSON pointer into the plan ("" is the
    whole plan), ``message`` says what, ``fix`` how to put it right."""

    pointer: str
    message: str
    fix: str

    def __post_init__(self) -> None:
        if len(self.message) > _MESSAGE_LIMIT:
            object.__setattr__(self, "message", self.message[:_MESSAGE_LIMIT] + "…")


class PlanError(ValueError):
    """A plan that cannot be used; ``problems`` says why."""

    def __init__(self, problems: Sequence[Problem]) -> None:
        self.problems = tuple(problems)
        super().__init__("; ".join(f"{p.pointer or '/'}: {p.message}" for p in self.problems))


class PathRefused(PlanError):
    """A path that may not be used. ``reason`` says why without quoting it, for
    a path that came from the data, not from the plan."""

    def __init__(self, at: str, given: str, reason: str, fix: str) -> None:
        super().__init__([Problem(at, f"{given!r} {reason}", fix)])
        self.reason = reason


def pointer(*parts: str | int) -> str:
    """A JSON pointer (RFC 6901)."""
    return "".join("/" + str(part).replace("~", "~0").replace("/", "~1") for part in parts)


def fail(at: str, message: str, fix: str) -> PlanError:
    return PlanError([Problem(at, message, fix)])
