"""The DESIGN §10 outcome table, one test per row, in ``odt.engine.retry``.

Synthetic data only. Each test fails if ``apply_outcome`` changes behaviour.
"""

import pytest

from odt.contracts import Outcome
from odt.engine.retry import (
    BAD_REQUEST_PAUSE_AT,
    FIRST_BACKOFF_S,
    MAX_BACKOFF_S,
    CellStatus,
    apply_outcome,
    no_capacity_backoff_s,
)

MAX_TRIES = 3


# --- row: ok ----------------------------------------------------------------


def test_ok_row_marks_the_cell_done_and_counts_the_try():
    decision = apply_outcome(Outcome.OK, tries=0, max_tries=MAX_TRIES, machine_id="g1")
    assert decision.tries == 1
    assert decision.cell_status is CellStatus.DONE
    # No side effects at all.
    assert decision.avoid_machine_id is None
    assert decision.mark_unhealthy is None
    assert decision.backoff_s is None
    assert not decision.pause_run
    assert not decision.run_waiting


# --- row: invalid, timeout, server_error --------------------------------------


@pytest.mark.parametrize(
    "outcome", [Outcome.INVALID, Outcome.TIMEOUT, Outcome.SERVER_ERROR]
)
def test_retryable_failure_row_retries_then_fails_at_max_tries(outcome: Outcome):
    # First try: still pending, the failed machine is avoided.
    decision = apply_outcome(outcome, tries=0, max_tries=MAX_TRIES, machine_id="g1")
    assert decision.tries == 1
    assert decision.cell_status is CellStatus.PENDING
    assert decision.avoid_machine_id == "g1"
    # No other side effects.
    assert decision.mark_unhealthy is None
    assert decision.backoff_s is None
    assert not decision.pause_run
    assert not decision.run_waiting

    # At max_tries the cell fails.
    decision = apply_outcome(outcome, tries=2, max_tries=MAX_TRIES, machine_id="g1")
    assert decision.tries == 3
    assert decision.cell_status is CellStatus.FAILED


@pytest.mark.parametrize("outcome", [Outcome.INVALID, Outcome.TIMEOUT, Outcome.SERVER_ERROR])
def test_retryable_failure_without_a_known_machine_has_nothing_to_avoid(outcome: Outcome):
    decision = apply_outcome(outcome, tries=0, max_tries=MAX_TRIES, machine_id=None)
    assert decision.avoid_machine_id is None


# --- row: bad_request ---------------------------------------------------------


def test_bad_request_row_fails_the_cell_without_touching_tries_until_max():
    decision = apply_outcome(Outcome.BAD_REQUEST, tries=0, max_tries=MAX_TRIES)
    assert decision.tries == 1
    assert decision.cell_status is CellStatus.FAILED
    # A bad request is the cell's own fault: no machine avoidance, no pause yet.
    assert decision.avoid_machine_id is None
    assert not decision.pause_run


def test_bad_request_three_different_cells_in_a_row_pause_the_run():
    # The streak is the caller's counter; the policy reacts to it.
    for streak in (1, 2):
        decision = apply_outcome(
            Outcome.BAD_REQUEST, tries=0, max_tries=MAX_TRIES, bad_request_streak=streak
        )
        assert not decision.pause_run
        assert decision.pause_message is None

    assert BAD_REQUEST_PAUSE_AT == 3
    for streak in (3, 4):
        decision = apply_outcome(
            Outcome.BAD_REQUEST, tries=0, max_tries=MAX_TRIES, bad_request_streak=streak
        )
        assert decision.pause_run
        assert decision.pause_message  # a message the operator can read


# --- row: unreachable ----------------------------------------------------------


def test_unreachable_row_leaves_tries_unchanged_and_marks_the_machine_unhealthy():
    decision = apply_outcome(Outcome.UNREACHABLE, tries=2, max_tries=MAX_TRIES, machine_id="g1")
    # The machine never saw the work: tries unchanged, cell stays pending.
    assert decision.tries == 2
    assert decision.cell_status is CellStatus.PENDING
    assert decision.mark_unhealthy == "g1"
    # No back-off, no pause, no waiting.
    assert decision.backoff_s is None
    assert not decision.pause_run
    assert not decision.run_waiting


def test_unreachable_without_a_known_machine_still_retries():
    decision = apply_outcome(Outcome.UNREACHABLE, tries=0, max_tries=MAX_TRIES)
    assert decision.tries == 0
    assert decision.cell_status is CellStatus.PENDING
    assert decision.mark_unhealthy is None


# --- row: no_capacity -----------------------------------------------------------


def test_no_capacity_row_leaves_tries_unchanged_and_backs_off_the_target():
    decision = apply_outcome(Outcome.NO_CAPACITY, tries=2, max_tries=MAX_TRIES)
    # The work was never taken: tries unchanged, cell stays pending.
    assert decision.tries == 2
    assert decision.cell_status is CellStatus.PENDING
    # First back-off for that target is 2 s, as data.
    assert decision.backoff_s == FIRST_BACKOFF_S
    assert not decision.pause_run
    assert not decision.run_waiting


def test_no_capacity_backoff_doubles_to_30_s_and_stays_there():
    assert [no_capacity_backoff_s(n) for n in range(1, 8)] == [2.0, 4.0, 8.0, 16.0, 30.0, 30.0, 30.0]
    # The decision carries the caller's occurrence count through.
    assert apply_outcome(Outcome.NO_CAPACITY, 0, MAX_TRIES, backoff_occurrences=3).backoff_s == 8.0
    assert MAX_BACKOFF_S == 30.0


def test_no_capacity_backoff_rejects_an_empty_history():
    with pytest.raises(ValueError):
        no_capacity_backoff_s(0)


# --- row: no_eligible_machine ----------------------------------------------------


def test_no_eligible_machine_row_puts_the_run_in_waiting():
    decision = apply_outcome(Outcome.NO_ELIGIBLE_MACHINE, tries=2, max_tries=MAX_TRIES)
    # Nothing could take the work: tries unchanged, cell pending, run waits.
    assert decision.tries == 2
    assert decision.cell_status is CellStatus.PENDING
    assert decision.run_waiting
    assert decision.wait_reason  # a reason a person can act on
    assert not decision.pause_run
    assert decision.backoff_s is None


# --- row: invalid, cut off ---------------------------------------------------


def test_a_cut_off_reply_is_given_up_at_once_and_blames_no_machine():
    decision = apply_outcome(
        Outcome.INVALID, tries=0, max_tries=MAX_TRIES, machine_id="g1", cut_off=True
    )
    assert (decision.tries, decision.cell_status) == (1, CellStatus.FAILED)
    assert decision.avoid_machine_id is None
    assert not decision.pause_run
