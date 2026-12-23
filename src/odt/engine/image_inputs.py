"""The images a call sends (DESIGN §22).

A text column with ``extra["images"]`` sends the images of those columns with
every call it makes, whatever its quality settings: the image an earlier image
column shows for the row, or one imported with the data. A row that has none for
a named column is not asked about: an answer about a picture the model never saw
would be a made-up one.

A value is only ever matched against the names ODT gives its own files
(:mod:`odt.ingest.image_inputs`): whatever else a row holds is never opened. The
files are read when the call is sent, so they go only where the call may (I4).
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from odt.contracts import Outcome, ProviderError
from odt.domain import ParsedAnswer
from odt.domain.extra import is_image
from odt.engine.steps import Call, CellState, Decision, Done, Failed, Steps
from odt.ingest.image_inputs import (
    GENERATED,
    IMPORTED,
    data_uri,
    is_stored_name,
    stored_file,
)


@dataclass(frozen=True)
class Picture:
    """One image a call sends."""

    column: str
    file: str
    """Its name as ODT stored it, relative to the data directory."""
    folder: str


def carrying(call: Call, data_dir: Path, project_id: str, pictures: Sequence[Picture]) -> Call:
    """``call`` with a ``prepare`` that reads these files into its ``images``."""
    return replace(call, prepare=partial(_attach, call, data_dir, project_id, tuple(pictures)))


async def _attach(
    call: Call, data_dir: Path, project_id: str, pictures: tuple[Picture, ...]
) -> Call:
    if call.prepare is not None:  # a request of its own comes first
        call = await call.prepare()
    found = await asyncio.to_thread(_read, data_dir, project_id, pictures)
    return replace(call, images=(*call.images, *found), prepare=None)


def _read(data_dir: Path, project_id: str, pictures: tuple[Picture, ...]) -> list[str]:
    found: list[str] = []
    for picture in pictures:
        path = stored_file(data_dir, project_id, picture.file, picture.folder)
        try:
            if path is None:
                raise OSError("no such file")
            found.append(data_uri(path))
        except OSError as error:
            raise ProviderError(
                Outcome.BAD_REQUEST, f"the image of column {picture.column!r} cannot be read"
            ) from error
    return found


def picture_of(state: CellState, name: str) -> Picture | None:
    """The image column ``name`` has for this row; None when it has none."""
    for column_id, _, spec in state.snapshot.columns[: state.position]:
        if spec.name != name:
            continue
        cell = state.outputs.get(column_id)
        answered = cell is not None and (
            cell.status in ("done", "skipped") or cell.review == "edit"
        )
        value = (cell.effective_value or "") if cell is not None and answered else ""
        folder = GENERATED if is_image(spec) else ""  # an answer in words names no file
        break
    else:
        value = state.row.get(name, "") if name in state.input_columns else ""
        folder = IMPORTED
    if not folder or not is_stored_name(value, state.project_id, folder):
        return None
    return Picture(name, value, folder)


class ImageInputSteps:
    """A column whose calls send images: the steps of the column it is, with the
    images on every call."""

    def __init__(self, inner: Steps, names: tuple[str, ...] | None) -> None:
        self.inner = inner
        #: None: the setting cannot be read.
        self.names = names
        self.multi_call = inner.multi_call

    def next_call(self, state: CellState) -> Call:
        call = self.inner.next_call(state)
        if self.names is None:
            return replace(call, refused="the column's images setting cannot be read")
        pictures: list[Picture] = []
        for name in self.names:
            found = picture_of(state, name)
            if found is None:
                return replace(call, refused=f"column {name!r} has no image for this row")
            pictures.append(found)
        assert state.data_dir is not None  # the engine gives it
        return carrying(call, state.data_dir, state.project_id, pictures)

    def on_answer(self, state: CellState, call: Call, answer: ParsedAnswer) -> Decision:
        return self.inner.on_answer(state, call, answer)

    def on_invalid(self, state: CellState, call: Call, error: str) -> Decision | None:
        return self.inner.on_invalid(state, call, error)

    def on_given_up(self, state: CellState, call: Call, error: str) -> Done | Failed:
        return self.inner.on_given_up(state, call, error)
