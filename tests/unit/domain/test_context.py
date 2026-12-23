"""Context resolution and column dependencies (DESIGN §6–§7).

Covers the three context rules — ``None`` (project context columns plus all
earlier outputs), ``()`` (the v1 ``__NONE__`` equivalent) and a list
(exactly those, with the unmatched-list fallback) — and the dependency rule
of DESIGN §6. Synthetic data only.
"""

from odt.contracts import ColumnSpec, Condition
from odt.domain.context import column_dependencies, columns_needed, resolve_context

INPUTS = ("question", "notes")
EARLIER = ("first", "second")


# --- resolve_context ------------------------------------------------------


def test_null_rule_without_project_context_is_inputs_plus_earlier_outputs() -> None:
    # The v1 behaviour: context unset means every input column is reachable.
    assert resolve_context(None, None, INPUTS, EARLIER) == ("question", "notes", "first", "second")


def test_null_rule_with_project_context_keeps_earlier_outputs() -> None:
    assert resolve_context(None, ("notes",), INPUTS, EARLIER) == ("notes", "first", "second")


def test_null_rule_ignores_project_context_names_that_match_nothing() -> None:
    # Only the earlier-output half of the null rule survives.
    assert resolve_context(None, ("ghost",), INPUTS, EARLIER) == ("first", "second")


def test_empty_context_is_none_the_none_symbol_equivalent() -> None:
    # v1's NO_CONTEXT_COLUMNS ('__NONE__') became the empty list in v2:
    # the user deliberately chose zero context columns.
    assert resolve_context((), None, INPUTS, EARLIER) == ()
    assert resolve_context((), ("notes",), INPUTS, EARLIER) == ()


def test_list_context_is_exactly_those_that_exist() -> None:
    assert resolve_context(("notes", "first"), None, INPUTS, EARLIER) == ("notes", "first")


def test_list_context_filters_names_that_match_nothing() -> None:
    # A non-empty list that matches at least one name is used as given.
    assert resolve_context(("notes", "ghost"), None, INPUTS, EARLIER) == ("notes",)


def test_unmatched_list_falls_back_to_the_null_rule() -> None:
    assert resolve_context(("ghost", "phantom"), None, INPUTS, EARLIER) == (
        "question",
        "notes",
        "first",
        "second",
    )


def test_unmatched_list_falls_back_with_project_context() -> None:
    assert resolve_context(("ghost",), ("notes",), INPUTS, EARLIER) == ("notes", "first", "second")


def test_names_in_both_inputs_and_earlier_outputs_collapse() -> None:
    assert resolve_context(("shared",), None, ("shared",), ("shared", "other")) == ("shared",)


def test_no_inputs_at_all() -> None:
    assert resolve_context(None, None, (), EARLIER) == ("first", "second")
    assert resolve_context(None, ("notes",), (), EARLIER) == ("first", "second")


# --- column_dependencies --------------------------------------------------


def test_dependencies_null_rule_are_all_earlier_outputs() -> None:
    # With context: null that is every earlier column (v1 behaviour).
    assert column_dependencies(None, None, INPUTS, EARLIER) == ("first", "second")
    assert column_dependencies(None, ("notes",), INPUTS, EARLIER) == ("first", "second")


def test_dependencies_follow_the_resolved_context() -> None:
    assert column_dependencies(("first",), None, INPUTS, EARLIER) == ("first",)
    assert column_dependencies(("notes",), None, INPUTS, EARLIER) == ()


def test_dependencies_use_the_unmatched_list_fallback() -> None:
    assert column_dependencies(("ghost",), None, INPUTS, EARLIER) == ("first", "second")


def test_condition_field_on_an_earlier_output_is_a_dependency() -> None:
    assert column_dependencies((), None, INPUTS, EARLIER, "second") == ("second",)


def test_condition_field_on_an_input_column_is_not_a_dependency() -> None:
    # Input columns are always present: there is no cell to wait for.
    assert column_dependencies((), None, INPUTS, EARLIER, "question") == ()


def test_condition_field_on_a_later_output_is_not_a_dependency() -> None:
    # 'second' is an earlier output of this cell here; a field naming a column
    # after this one is not in earlier_outputs, so it cannot become one.
    assert column_dependencies((), None, INPUTS, ("first",), "second") == ()


def test_condition_field_is_not_duplicated() -> None:
    assert column_dependencies(("first",), None, INPUTS, EARLIER, "first") == ("first",)


def test_empty_condition_field_adds_nothing() -> None:
    assert column_dependencies(("first",), None, INPUTS, EARLIER, "") == ("first",)
    assert column_dependencies(("first",), None, INPUTS, EARLIER, "   ") == ("first",)


# --- columns_needed -------------------------------------------------------


def test_columns_needed_follows_dependencies_and_says_who_needs_each() -> None:
    specs = [
        ColumnSpec("flag", "p", context=("question",)),
        ColumnSpec("picture", "p", context=("question",)),
        ColumnSpec("aside", "p", context=()),
        ColumnSpec(
            "reason",
            "p",
            context=("question",),
            condition=Condition("flag", "==", "yes"),
            extra={"images": ["picture"]},
        ),
        ColumnSpec("end", "p", context=("reason", "flag")),
    ]
    assert columns_needed(specs, None, INPUTS, {4}) == {0: (3, 4), 1: (3,), 3: (4,), 4: ()}
    assert columns_needed(specs, None, INPUTS, {2, 0}) == {0: (), 2: ()}
    assert columns_needed(specs, None, INPUTS, set()) == {}
