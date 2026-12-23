"""Retry policy: the DESIGN §10 outcome table, as pure data.

``apply_outcome`` turns one attempt outcome into the cell's new status and the
side effects the caller (the dispatcher, T15) must apply. Nothing here sleeps,
reads a clock or touches I/O: back-off timing is returned as seconds so the
caller can schedule it however it likes.

The table (DESIGN §10)
----------------------
============================  =======  ==========================  ==================================
outcome                     tries      cell                        side effects
============================  =======  ==========================  ==================================
ok                          +1         done                        —
invalid, timeout,            +1         pending, or failed at        avoid that machine
server_error                              max_tries
invalid, cut off (§7)       +1         failed: the same request     —
                                       would be cut off again
bad_request                 +1         failed                        3 different cells in a row
                                                                       → pause the run
unreachable                 unchanged  pending                         machine unhealthy until a
                                                                       probe succeeds
no_capacity                 unchanged  pending                         back off that target, 2 s
                                                                       doubling to 30 s
no_eligible_machine         unchanged  pending                         run → waiting
============================  =======  ==========================  ==================================

Two counters the caller owns and passes in, because they describe history this
module must not keep:

``bad_request_streak``
    How many *different* cells in a row have just ended in ``bad_request``,
    counting this one. The caller deduplicates by cell id. When it reaches
    :data:`BAD_REQUEST_PAUSE_AT`, the decision asks for a run pause.
``backoff_occurrences``
    Which consecutive ``no_capacity`` this is for that target, counting from 1.
    The caller resets it to 0 whenever the target produces any other outcome.
    :func:`no_capacity_backoff_s` turns it into the delay: 2 s, 4 s, 8 s,
    16 s, capped at 30 s.
"""

from dataclasses import dataclass
from enum import StrEnum

from odt.contracts import Outcome

#: First back-off after a ``no_capacity`` outcome, in seconds (§10).
FIRST_BACKOFF_S = 2.0
#: Upper bound of the doubling back-off, in seconds (§10).
MAX_BACKOFF_S = 30.0
#: Different cells in a row with ``bad_request`` that pause the run (§10).
BAD_REQUEST_PAUSE_AT = 3


class CellStatus(StrEnum):
    """Cell statuses this policy produces (a subset of the DB CHECK list)."""

    DONE = "done"
    PENDING = "pending"
    FAILED = "failed"


@dataclass(frozen=True)
class RetryDecision:
    """What one outcome means for the cell, the machine and the run.

    Every field is data: the caller stores the cell status and tries, records
    the avoidance and the unhealthy machine, schedules the back-off, pauses the
    run or moves it to ``waiting``. A field left at its default means "nothing
    to do for this side effect".
    """

    tries: int
    """The cell's new ``tries`` value."""

    cell_status: CellStatus
    """The cell's new status."""

    avoid_machine_id: str | None = None
    """Machine to add to this cell's ``avoid`` list for future planning."""

    mark_unhealthy: str | None = None
    """Machine to mark unhealthy until a probe succeeds."""

    backoff_s: float | None = None
    """Seconds to back off the target that returned ``no_capacity``."""

    pause_run: bool = False
    """Whether to pause the run (3 different cells in a row bad_request)."""

    pause_message: str | None = None
    """The message to show with the pause."""

    run_waiting: bool = False
    """Whether to move the run to ``waiting``."""

    wait_reason: str | None = None
    """The reason a person can act on, for a run in ``waiting``."""


def apply_outcome(
    outcome: Outcome,
    tries: int,
    max_tries: int,
    *,
    machine_id: str | None = None,
    bad_request_streak: int = 0,
    backoff_occurrences: int = 1,
    cut_off: bool = False,
) -> RetryDecision:
    """Map one attempt outcome to a :class:`RetryDecision`, per DESIGN §10.

    ``tries`` is the cell's tries value *before* this attempt. ``machine_id``
    is the machine the attempt went to, when the caller knows it; pass ``None``
    when it does not (the side effects that name a machine are then omitted).
    ``bad_request_streak`` and ``backoff_occurrences`` are the caller-owned
    counters explained in the module docstring. ``cut_off``: the invalid reply
    stopped at the token limit (§7).
    """
    if outcome is Outcome.OK:
        return RetryDecision(tries=tries + 1, cell_status=CellStatus.DONE)

    if outcome is Outcome.BAD_REQUEST:
        pause = bad_request_streak >= BAD_REQUEST_PAUSE_AT
        return RetryDecision(
            tries=tries + 1,
            cell_status=CellStatus.FAILED,
            pause_run=pause,
            pause_message=(
                f"{BAD_REQUEST_PAUSE_AT} cells in a row were rejected as bad_request; "
                "check the prompt and schema before resuming"
                if pause
                else None
            ),
        )

    if outcome is Outcome.UNREACHABLE:
        return RetryDecision(
            tries=tries,  # unchanged: the machine never saw the work
            cell_status=CellStatus.PENDING,
            mark_unhealthy=machine_id,
        )

    if outcome is Outcome.NO_CAPACITY:
        return RetryDecision(
            tries=tries,  # unchanged: the work was never taken
            cell_status=CellStatus.PENDING,
            backoff_s=no_capacity_backoff_s(backoff_occurrences),
        )

    if outcome is Outcome.NO_ELIGIBLE_MACHINE:
        return RetryDecision(
            tries=tries,  # unchanged: nothing could take the work
            cell_status=CellStatus.PENDING,
            run_waiting=True,
            wait_reason=(
                "no eligible machine: no target has a free slot for the cells' "
                "models and allowed machines"
            ),
        )

    # A cut-off reply: the run's settings are frozen, so asking again sends the
    # same request. Given up at once; the machine did nothing wrong.
    if outcome is Outcome.INVALID and cut_off:
        return RetryDecision(tries=tries + 1, cell_status=CellStatus.FAILED)

    # Outcome.INVALID, Outcome.TIMEOUT, Outcome.SERVER_ERROR: the work was
    # taken and failed. Tries grow; the cell retries while tries remain.
    new_tries = tries + 1
    status = CellStatus.FAILED if new_tries >= max_tries else CellStatus.PENDING
    return RetryDecision(
        tries=new_tries,
        cell_status=status,
        avoid_machine_id=machine_id,
    )


def no_capacity_backoff_s(occurrences: int) -> float:
    """The delay after the ``occurrences``-th consecutive ``no_capacity``.

    2 s for the first, doubling per consecutive occurrence, capped at
    :data:`MAX_BACKOFF_S`: 2, 4, 8, 16, 30, 30, …
    """
    if occurrences < 1:
        raise ValueError("occurrences must be at least 1")
    return min(FIRST_BACKOFF_S * 2 ** (occurrences - 1), MAX_BACKOFF_S)
