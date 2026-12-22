"""The effective value of a cell (DESIGN §5).

A review never overwrites ``cells.value``. The effective value follows the
latest review: ``edit`` → the edited value; ``reject`` → empty; ``accept`` or
no review → the stored value. Prompts, exports and the grid use the effective
value; this helper is that rule over plain data, so every layer agrees.
"""


def effective_value(value: str | None, review_action: str | None, review_value: str | None) -> str:
    """The value prompts, exports and the grid show for one cell.

    ``review_action`` is one of the reviews table's actions (``accept``,
    ``edit``, ``reject``), or None when the cell has no review. An ``edit``
    review without a value reads as empty; anything unrecognised reads as
    ``accept`` (the reviews table's CHECK keeps that out of the database).
    """
    if review_action == "edit":
        return review_value if review_value is not None else ""
    if review_action == "reject":
        return ""
    return value if value is not None else ""
