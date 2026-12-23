"""Context resolution and column dependencies (DESIGN §6–§7).

The context of a cell decides which ``{Column}`` placeholders in its prompt
are filled. Rules (DESIGN §7):

* ``None`` — the project's context columns plus all earlier outputs (with
  ``context_columns`` unset, every input column: the v1 behaviour);
* ``()`` — none: the v1 ``__NONE__`` sentinel;
* a non-empty list — exactly those columns (any input or earlier output); if
  nothing in the list is available, fall back to the ``None`` rule.

A column depends on earlier output columns only (by position): those in its
resolved context, plus ``condition.field`` when that names an earlier output
(DESIGN §6). Input columns are always present, so they are never dependencies.
"""

from collections.abc import Collection, Sequence

from odt.contracts import ColumnSpec
from odt.domain.extra import images_waited_for


def _available(input_columns: Sequence[str], earlier_outputs: Sequence[str]) -> list[str]:
    """Every column a cell can see, in order: inputs in file order, then
    earlier outputs by position. Duplicates collapse to the first occurrence."""
    seen: set[str] = set()
    ordered: list[str] = []
    for name in (*input_columns, *earlier_outputs):
        if name not in seen:
            seen.add(name)
            ordered.append(name)
    return ordered


def _null_rule(
    project_context: Sequence[str] | None,
    input_columns: Sequence[str],
    earlier_outputs: Sequence[str],
) -> tuple[str, ...]:
    """The ``None`` rule: the project's context columns (all input columns
    when the project leaves it unset) plus every earlier output, in available
    order."""
    wanted = set(project_context) if project_context is not None else set(input_columns)
    earlier = set(earlier_outputs)
    return tuple(
        name
        for name in _available(input_columns, earlier_outputs)
        if name in wanted or name in earlier
    )


def resolve_context(
    spec_context: tuple[str, ...] | None,
    project_context: tuple[str, ...] | None,
    input_columns: Sequence[str],
    earlier_outputs: Sequence[str],
) -> tuple[str, ...]:
    """The column names a cell may substitute into its prompt (DESIGN §7).

    ``spec_context`` is ``ColumnSpec.context``; ``project_context`` is the
    project's ``context_columns`` (``None``: every input column);
    ``input_columns`` are the dataset's input columns in file order;
    ``earlier_outputs`` are the output columns before this one, by position.
    """
    if spec_context is None:
        return _null_rule(project_context, input_columns, earlier_outputs)
    if not spec_context:
        return ()
    wanted = set(spec_context)
    matched = tuple(name for name in _available(input_columns, earlier_outputs) if name in wanted)
    if not matched:
        # A non-empty list that matches nothing falls back to the None rule.
        return _null_rule(project_context, input_columns, earlier_outputs)
    return matched


def column_dependencies(
    spec_context: tuple[str, ...] | None,
    project_context: tuple[str, ...] | None,
    input_columns: Sequence[str],
    earlier_outputs: Sequence[str],
    condition_field: str = "",
    image_inputs: Sequence[str] = (),
) -> tuple[str, ...]:
    """The earlier output columns this cell must wait for (DESIGN §6).

    Earlier output columns in the resolved context, plus ``condition_field``
    when it names an earlier output, and the earlier outputs among
    ``image_inputs``, whose images go with the call (§22). A condition field or
    image input naming an input column or a later output column is not a
    dependency here: input columns are always present, and depending on a later
    column would be a cycle.
    """
    resolved = set(resolve_context(spec_context, project_context, input_columns, earlier_outputs))
    earlier = set(earlier_outputs)
    seen: set[str] = set()
    deps: list[str] = []
    for name in earlier_outputs:
        if name in resolved and name not in seen:
            seen.add(name)
            deps.append(name)
    for name in (condition_field.strip(), *image_inputs):
        if name in earlier and name not in seen:
            seen.add(name)
            deps.append(name)
    return tuple(deps)


def columns_needed(
    specs: Sequence[ColumnSpec],
    project_context: tuple[str, ...] | None,
    input_columns: Sequence[str],
    wanted: Collection[int],
) -> dict[int, tuple[int, ...]]:
    """What a run of the columns at ``wanted`` takes (DESIGN §6).

    ``specs`` are every output column, by position. The answer holds the wanted
    positions and those of every column they depend on, directly or through
    another, in order. Each is mapped to the positions among them that depend
    on it directly.
    """
    names = [spec.name for spec in specs]
    needed_by: dict[int, list[int]] = {place: [] for place in wanted}
    for place in reversed(range(len(specs))):  # dependencies point backwards
        if place not in needed_by:
            continue
        spec = specs[place]
        for name in column_dependencies(
            spec.context,
            project_context,
            input_columns,
            names[:place],
            spec.condition.field if spec.condition is not None else "",
            images_waited_for(spec),
        ):
            needed_by.setdefault(names.index(name), []).append(place)
    return {place: tuple(sorted(needed_by[place])) for place in sorted(needed_by)}
