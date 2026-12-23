"""Image columns (DESIGN §22): one call to an image server per cell. What it
makes is written to files under the data directory; the cell's value is the path
of the first one.

The seed is chosen here, so that it can be recorded and asked for again. A first
attempt takes the seed wanted for the cell (``same_seed``, ``seeds_from``), else
the column's; anything later takes a new one.

With ``check`` (make-and-check) a vision model is then asked about each picture
of a generation until one passes, and a generation with none left is made again.
Which call comes next is read from the cell's votes and its images' verdicts, so
a restart continues where it stopped (I6).

A text column that sends images (``extra["images"]``) is claimed here too: see
:mod:`odt.engine.image_inputs`.
"""

from __future__ import annotations

import secrets
import sqlite3
from functools import partial
from pathlib import Path
from typing import Any

from odt.contracts import ColumnSpec, CompletionResult, Outcome, Think
from odt.db import repo_images
from odt.db.repo_votes import Ballot, Provenance, Vote
from odt.domain import ParsedAnswer, render_prompt
from odt.domain.extra import (
    MAX_SEED,
    Check,
    ExtraError,
    ImageSettings,
    image_inputs_of,
    image_of,
    is_image,
)
from odt.domain.quality import FLAG_LIMIT, VERIFY_SCHEMA
from odt.engine import quality_steps
from odt.engine.image_inputs import ImageInputSteps, Picture, carrying
from odt.engine.runs import IMAGE, max_tokens_for, record_and_context
from odt.engine.steps import (
    Call,
    CellState,
    Continue,
    Decision,
    Done,
    Failed,
    Kept,
    PlainSteps,
    Steps,
)
from odt.ingest import images
from odt.ingest.image_inputs import GENERATED
from odt.providers.sd import generation_body

#: The least an image is waited for: minutes are normal.
IMAGE_TIMEOUT_S = 600.0
CHECK_SYSTEM_TEXT = (
    "You check one generated image. Reply only with JSON that matches the given schema."
)
CHECK_QUESTION = "Does the image pass? Reply with ok true or false and a short reason."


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


def check_messages(made_from: str, check: str) -> tuple[dict[str, str], ...]:
    """The messages of a check call, exactly as DESIGN §22 fixes them;
    ``made_from`` is the prompt the picture was made from."""
    user = "\n\n".join(
        (f"The image was made from: {made_from}", f"Check: {check}", CHECK_QUESTION)
    )
    return ({"role": "system", "content": CHECK_SYSTEM_TEXT}, {"role": "user", "content": user})


def _generation(state: CellState) -> tuple[Vote, list[repo_images.Image]] | None:
    """The latest generation: the vote it left and its pictures."""
    made = [vote for vote in state.votes if vote.role == "answer"]
    if not made:
        return None
    current = [image for image in state.images if image.current]
    for place, image in enumerate(current):
        if image.file == made[-1].value:
            return made[-1], current[place:]
    return None


def _unchecked(state: CellState) -> list[repo_images.Image]:
    """The pictures of the latest generation the check has not judged."""
    found = _generation(state)
    return [image for image in found[1] if image.verdict is None] if found else []


class CheckedImageSteps(ImageSteps):
    """Make-and-check (§22). Every valid answer is a vote: a generation's is its
    first picture, a verdict's ``yes`` or ``no``."""

    multi_call = True

    def __init__(self, check: Check) -> None:
        self.check = check

    def next_call(self, state: CellState) -> Call:
        waiting = _unchecked(state)
        return self._ask(state, waiting[0]) if waiting else super().next_call(state)

    def _ask(self, state: CellState, image: repo_images.Image) -> Call:
        spec = state.spec
        _record, context = record_and_context(
            state.snapshot, state.position, state.input_columns, state.row, state.outputs
        )
        call = Call(
            role="verdict",
            models=self.check.models,
            messages=check_messages(
                str(image.params.get("prompt", "")), render_prompt(self.check.prompt, context)
            ),
            schema=dict(VERIFY_SCHEMA),
            think=spec.think,
            max_tokens=max(max_tokens_for(spec), quality_steps.VERDICT_TOKENS),
            temperature=spec.temperature,
            parse=quality_steps.parse_verdict,
        )
        assert state.data_dir is not None  # the engine gives it
        picture = Picture(spec.name, image.file, GENERATED)
        return carrying(call, state.data_dir, state.project_id, [picture])

    def on_answer(self, state: CellState, call: Call, answer: ParsedAnswer) -> Decision:
        assert answer.value is not None
        if call.role != "verdict":
            return Continue(vote=Ballot("answer", answer.value))
        found = _generation(state)
        assert found is not None  # a verdict is asked of a picture that is there
        made, _pictures = found
        image, *others = _unchecked(state)
        passed = answer.value == "yes"
        reason = answer.explanation or ""
        verdict = Ballot("verdict", answer.value, reason)
        mark = partial(repo_images.judge, image_id=image.id, accepted=passed, reason=reason)
        if passed:
            return Done(image.file, vote=verdict, source=made, also=mark)
        generations = sum(1 for vote in state.votes if vote.role == "answer")
        if others or generations < self.check.max_attempts:
            return Continue(vote=verdict, also=mark)
        flag = f"check failed: {reason}"[:FLAG_LIMIT]
        return Done(image.file, flag=flag, vote=verdict, source=made, also=mark)

    def on_given_up(self, state: CellState, call: Call, error: str) -> Done | Failed:
        found = _generation(state)
        if found is None:  # nothing was made (I1)
            return Failed(error)
        made, pictures = found
        if call.role == "verdict":
            image, flag = _unchecked(state)[0], f"unchecked: {error}"
        else:  # every picture so far was rejected, and no new one can be made
            image = pictures[-1]
            flag = f"check failed: {image.verdict_reason}; no new image: {error}"
        return Done(image.file, flag=flag[:FLAG_LIMIT], source=made)


_IMAGES = ImageSteps()


def steps_for(spec: ColumnSpec) -> Steps | None:
    """The steps of an image column, or of a column that sends images; None for
    any other."""
    if is_image(spec):
        try:
            image = image_of(spec)
        except ExtraError:  # refused when a run starts
            return _IMAGES
        assert image is not None
        return CheckedImageSteps(image.check) if image.check else _IMAGES
    try:
        names: tuple[str, ...] | None = image_inputs_of(spec)
    except ExtraError:  # without the pictures the answer would be made up
        names = None
    if names == ():
        return None
    return ImageInputSteps(quality_steps.steps_for(spec) or PlainSteps(), names)
