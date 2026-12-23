"""The effective value of a cell (DESIGN §5).

Synthetic data only.
"""

from odt.domain.values import effective_value


def test_no_review_uses_the_stored_value() -> None:
    assert effective_value("yes", None, None) == "yes"


def test_accept_review_uses_the_stored_value() -> None:
    # An accept never overwrites cells.value, so the review's own value is ignored.
    assert effective_value("yes", "accept", "something else") == "yes"


def test_edit_review_uses_the_edited_value() -> None:
    assert effective_value("yes", "edit", "no") == "no"


def test_edit_review_without_a_value_is_empty() -> None:
    assert effective_value("yes", "edit", None) == ""


def test_reject_review_is_empty() -> None:
    assert effective_value("yes", "reject", "ignored") == ""


def test_missing_stored_value_is_empty() -> None:
    assert effective_value(None, None, None) == ""
    assert effective_value(None, "accept", None) == ""
