"""What an output column must look like before it is saved."""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import HTTPException
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for

from odt.contracts import AnswerType, ColumnSpec
from odt.domain.extra import (
    ExtraError,
    holds_token,
    image_inputs_of,
    image_of,
    images_waited_for,
    is_image,
    retrieval_of,
)
from odt.domain.quality import QualityError, quality_of


def _invalid(message: str) -> HTTPException:
    return HTTPException(422, message)


def check_spec(spec: ColumnSpec) -> None:
    """The rules a column's own settings must satisfy."""
    if spec.name != spec.name.strip() or not spec.name:
        raise _invalid("a column name cannot be blank or start or end with a space")
    if not spec.prompt.strip():
        raise _invalid("the column needs a prompt")
    try:
        lookup = retrieval_of(spec)
    except ExtraError as error:
        raise _invalid(str(error)) from error
    options_from = None if lookup is None else lookup.options_from
    if options_from is not None:
        if spec.type is not AnswerType.CATEGORY:
            raise _invalid("retrieval.options_from is for a category column")
        if spec.options:
            raise _invalid("give options or retrieval.options_from, not both")
    elif spec.type is AnswerType.CATEGORY:
        if not spec.options or any(not option.strip() for option in spec.options):
            raise _invalid("a category column needs options, none of them blank")
        if len(set(spec.options)) != len(spec.options):
            raise _invalid("two options are the same")
    if spec.minimum is not None and spec.maximum is not None and spec.minimum > spec.maximum:
        raise _invalid("minimum is above maximum")
    if spec.type is AnswerType.JSON:
        if spec.json_schema is None:
            raise _invalid("a json column needs a json_schema")
        try:
            validator_for(spec.json_schema).check_schema(spec.json_schema)
        except SchemaError as error:
            raise _invalid(f"json_schema is not a valid schema: {error.message[:300]}") from error
        except Exception as error:  # a "$schema" that is not a string, say
            raise _invalid("json_schema is not a valid schema") from error
    try:
        quality_of(spec)
    except QualityError as error:
        raise _invalid(str(error)) from error
    if spec.extra.get("retrieval") is not None and is_image(spec):
        raise _invalid("an image column cannot look things up")
    if holds_token(spec):
        raise _invalid(
            "a model hub token is not kept in a column: give it to the image server instead"
        )
    try:
        if spec.extra.get("image") is not None:  # v1's ImageParams are checked at run start
            image_of(spec)
        if image_inputs_of(spec) and is_image(spec):
            raise _invalid("an image column sends no images")
    except ExtraError as error:
        raise _invalid(str(error)) from error


def check_image_inputs(
    spec: ColumnSpec, others: Sequence[str], input_columns: Sequence[str]
) -> None:
    """An image of a column that does not exist would fail every row. Which of
    them hold images, and come earlier, is checked when a run starts."""
    for name in images_waited_for(spec):
        if name == spec.name or (name not in others and name not in input_columns):
            raise _invalid(f"images names {name!r}, which is not another column")


def check_name(name: str, others: Sequence[str], input_columns: Sequence[str]) -> None:
    """Prompts, records and exports know columns by name, so it must be unique."""
    if name in others:
        raise HTTPException(409, f"another output column is already called {name!r}")
    if name in input_columns:
        raise HTTPException(409, f"the data already has a column called {name!r}")


def check_condition(spec: ColumnSpec, others: Sequence[str], input_columns: Sequence[str]) -> None:
    """A condition on a column that does not exist would skip every row."""
    condition = spec.condition
    if condition is None:
        return
    field = condition.field.strip()
    if field == spec.name:
        raise _invalid("a condition cannot look at its own column")
    if field not in others and field not in input_columns:
        raise _invalid(f"the condition names {field!r}, which is not a column")
