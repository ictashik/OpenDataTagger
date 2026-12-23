"""Image columns (DESIGN §22): one call to an image server per cell. What it
makes is written to files under the data directory; the cell's value is the path
of the first one.

The seed is chosen here, so that it can be recorded and asked for again. A first
attempt takes the seed wanted for the cell (``same_seed``, ``seeds_from``), else
the column's; anything later takes a new one.
"""

from __future__ import annotations

import secrets
import sqlite3
from functools import partial
from pathlib import Path
from typing import Any

from odt.contracts import ColumnSpec, CompletionResult, Outcome, Think
from odt.db import repo_images
from odt.db.repo_votes import Provenance
from odt.domain import ParsedAnswer
from odt.domain.extra import MAX_SEED, ImageSettings, image_of, is_image
from odt.engine.runs import IMAGE
from odt.engine.steps import Call, CellState, Kept, PlainSteps, Steps
from odt.ingest import images
from odt.providers.sd import generation_body

#: The least an image is waited for: minutes are normal.
IMAGE_TIMEOUT_S = 600.0


def seed_for(state: CellState, image: ImageSettings) -> int:
    first = state.tries == 0 and not state.votes
    if first and state.seed is not None:
        return state.seed
    if first and image.seed is not None:
        return image.seed
    return secrets.randbelow(MAX_SEED + 1)


def parameters_of(image: ImageSettings, seed: int) -> dict[str, Any]:
    """The generation settings, under sd_server's names."""
    return {
        "negative_prompt": image.negative_prompt,
        "width": image.width,
        "height": image.height,
        "steps": image.steps,
        "guidance_scale": image.guidance,
        "seed": seed,
        "num_images": image.num_images,
        "loras": [{"id": lora.id, "scale": lora.scale} for lora in image.loras],
        "scheduler": image.scheduler,
    }


def parse_generation(result: CompletionResult) -> ParsedAnswer:
    """A reply with no usable image is invalid. The value is set once the files
    are written."""
    try:
        images.read_reply(result.text)
    except ValueError as error:
        return ParsedAnswer(Outcome.INVALID, None, None, f"invalid: {error}")
    return ParsedAnswer(Outcome.OK, "", None, "")


def keep_images(
    result: CompletionResult,
    data_dir: Path,
    project_id: str,
    *,
    sent: dict[str, Any],
    extension: str,
) -> Kept:
    """Write the reply's images; each gets an ``images`` row when its cell is
    stored. ``sent`` is the request as it went out."""
    reply = images.read_reply(result.text)
    made = reply.images[: sent["num_images"]]
    seed = sent["seed"] if reply.seed is None else reply.seed
    stored = images.store(data_dir, project_id, made, extension)

    def record(conn: sqlite3.Connection, cell_id: int, by: Provenance) -> None:
        for image_id, file in stored:
            repo_images.add(
                conn,
                image_id=image_id,
                cell_id=cell_id,
                file=file,
                seed=seed,
                params=sent,
                machine_id=by.machine_id,
                machine_name=by.machine_name,
                served_model=by.served_model,
                elapsed_ms=by.elapsed_ms,
            )

    def discard() -> None:
        images.remove(data_dir, [file for _, file in stored])

    return Kept(stored[0][1], record, discard)


class ImageSteps(PlainSteps):
    """One call whose answer is a set of files."""

    def next_call(self, state: CellState) -> Call:
        image = image_of(state.spec)
        assert image is not None  # steps_for claims image columns only
        prompt = state.prompt()
        parameters = parameters_of(image, seed_for(state, image))
        return Call(
            role="answer",
            models=(image.model,),
            messages=prompt.messages,
            schema=parameters,
            think=Think.OFF,
            max_tokens=0,
            temperature=0.0,
            parse=parse_generation,
            kind=IMAGE,
            timeout_s=IMAGE_TIMEOUT_S,
            keep=partial(
                keep_images,
                sent=generation_body(image.model, prompt.messages[-1]["content"], parameters),
                extension=image.format,
            ),
        )


_IMAGES = ImageSteps()


def steps_for(spec: ColumnSpec) -> Steps | None:
    return _IMAGES if is_image(spec) else None
