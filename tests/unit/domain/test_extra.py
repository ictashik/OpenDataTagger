"""The settings kept in ``ColumnSpec.extra`` (DESIGN §22, §23, §24), what the
v1 import stored among them, and the two questions of the schedule (§24; the rest
is in test_schedule.py). Synthetic."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from odt.contracts import AnswerType, ColumnSpec
from odt.domain.extra import (
    Check,
    ExtraError,
    ImageSettings,
    Lora,
    Retrieval,
    image_inputs_of,
    image_of,
    is_image,
    position_of,
    retrieval_of,
)
from odt.domain.schedule import machine_closed, not_started

#: As v1's column editor wrote it: every number as text, -1 for a random seed.
V1_PARAMS = {
    "model": "example/picture-model",
    "loras": [{"id": "example/style", "scale": 0.8}],
    "scheduler": "euler",
    "style_preset": "photo",
    "negative_prompt": "blurry",
    "width": "768",
    "height": "512",
    "steps": "20",
    "guidance": "6.5",
    "seed": "-1",
    "num_images": "4",
}


def column(**extra: Any) -> ColumnSpec:
    return ColumnSpec(name="picture", prompt="A {thing}", explain=False, extra=extra)


def test_a_plain_column_has_no_settings() -> None:
    spec = column()
    assert not is_image(spec)
    assert image_of(spec) is None and retrieval_of(spec) is None and position_of(spec) is None
    assert image_inputs_of(spec) == ()


def test_v1_image_parameters_are_read() -> None:
    spec = column(ImageParams=json.dumps(V1_PARAMS), ImageNaming="thing", ImageFormat="jpg")

    assert is_image(spec)
    assert image_of(spec) == ImageSettings(
        model="example/picture-model",
        negative_prompt="blurry",
        width=768,
        height=512,
        steps=20,
        guidance=6.5,
        seed=None,
        num_images=4,
        loras=(Lora("example/style", 0.8),),
        scheduler="euler",
        name_from="thing",
        format="jpg",
    )


def test_v1_image_parameters_left_empty_or_in_the_old_form() -> None:
    old = {"model": "m", "lora": "example/style", "lora_scale": "", "width": "", "seed": "7"}
    found = image_of(column(ImageParams=json.dumps(old)))
    assert found is not None
    assert (found.width, found.seed, found.format, found.name_from) == (512, 7, "png", None)
    assert found.loras == (Lora("example/style", 1.0),)


@pytest.mark.parametrize("junk", ["not json", "[1]", "{}"])
def test_v1_parameters_that_say_nothing_leave_no_model(junk: str) -> None:
    found = image_of(column(ImageParams=junk))
    assert found is not None and found.model == ""


def test_the_key_of_this_design_wins_over_v1() -> None:
    spec = column(image={"model": "new", "format": "jpeg"}, ImageParams=json.dumps(V1_PARAMS))
    found = image_of(spec)
    assert found is not None
    assert (found.model, found.format, found.width, found.seed) == ("new", "jpg", 512, None)


def test_every_key_of_an_image_column() -> None:
    raw = {
        "model": "m",
        "negative_prompt": "n",
        "width": 640,
        "height": 384,
        "steps": 12,
        "guidance": 0,
        "seed": 4294967295,
        "num_images": 2,
        "loras": [{"id": "l", "scale": 0.5}],
        "scheduler": "ddim",
        "name_from": "thing",
        "format": "png",
        "check": {"models": ["see:1b"], "prompt": "Is it a thing?", "max_attempts": 3},
    }
    found = image_of(column(image=raw))
    assert found is not None
    assert (found.seed, found.guidance) == (4294967295, 0.0)
    assert found.check == Check(("see:1b",), "Is it a thing?", 3)


def test_a_check_takes_three_attempts_unless_it_says_and_none_when_empty() -> None:
    given = {"models": [" see:1b ", "see:1b"], "prompt": "Is it a thing?"}
    found = image_of(column(image={"check": given}))
    assert found is not None and found.check == Check(("see:1b",), "Is it a thing?", 3)
    for none in ({}, None, ""):
        found = image_of(column(image={"check": none}))
        assert found is not None and found.check is None


_CHECK = {"models": ["see:1b"], "prompt": "Is it a thing?"}


def test_image_inputs_are_named_once_each() -> None:
    assert image_inputs_of(column(images=["a", "b", "a"])) == ("a", "b")


@pytest.mark.parametrize(
    "raw,field",
    [
        ("a model", "image"),
        ({"modle": "m"}, "image.modle"),
        ({"width": 10}, "image.width"),
        ({"width": "wide"}, "image.width"),
        ({"steps": True}, "image.steps"),
        ({"seed": "²"}, "image.seed"),
        ({"num_images": 0}, "image.num_images"),
        ({"guidance": "nan"}, "image.guidance"),
        ({"loras": "one"}, "image.loras"),
        ({"loras": [{"scale": 1}]}, "image.loras[0]"),
        ({"loras": [{"id": "l", "scale": "x"}]}, "image.loras[0].scale"),
        ({"format": "gif"}, "image.format"),
        ({"model": 3}, "image.model"),
        ({"check": "yes"}, "image.check"),
        ({"check": {"model": "m"}}, "image.check.model"),
        ({"check": {"prompt": "p"}}, "image.check.models"),
        ({"check": _CHECK | {"models": "see:1b"}}, "image.check.models"),
        ({"check": _CHECK | {"models": [" "]}}, "image.check.models"),
        ({"check": _CHECK | {"prompt": " "}}, "image.check.prompt"),
        ({"check": _CHECK | {"max_attempts": 0}}, "image.check.max_attempts"),
        ({"check": _CHECK | {"max_attempts": 21}}, "image.check.max_attempts"),
    ],
)
def test_a_bad_image_setting_names_its_key(raw: object, field: str) -> None:
    with pytest.raises(ExtraError) as refused:
        image_of(column(image=raw))
    assert refused.value.field == field


def test_an_image_column_is_of_type_text() -> None:
    spec = ColumnSpec(name="p", prompt="x", type=AnswerType.BOOL, extra={"image": {}})
    with pytest.raises(ExtraError, match="type text"):
        image_of(spec)


def test_image_inputs() -> None:
    assert image_inputs_of(column(images=["picture"])) == ("picture",)
    for bad in ("picture", [""], [1]):
        with pytest.raises(ExtraError, match="column names"):
            image_inputs_of(column(images=bad))


def test_retrieval() -> None:
    assert retrieval_of(column(retrieval={})) == Retrieval(3, None)
    assert retrieval_of(column(retrieval={"top_k": 20, "options_from": "code"})) == Retrieval(
        20, "code"
    )
    for bad in ([], {"top_k": 0}, {"topk": 2}, {"options_from": ""}):
        with pytest.raises(ExtraError, match="retrieval"):
            retrieval_of(column(retrieval=bad))


@pytest.mark.parametrize(
    "stored,expected",
    [
        ('{"enabled": true, "top_k": 7}', Retrieval(7)),
        ('{"enabled": true}', Retrieval(3)),
        ('{"enabled": true, "top_k": 0}', Retrieval(3)),
        ('{"enabled": true, "top_k": -2}', Retrieval(1)),
        ('{"enabled": true, "top_k": "many"}', Retrieval(3)),
        ('{"enabled": false, "top_k": 7}', None),
        ("not json", None),
    ],
)
def test_v1_retrieval_settings_are_read(stored: str, expected: Retrieval | None) -> None:
    assert retrieval_of(column(RetrievalConfig=stored)) == expected


def test_v1_node_positions_are_read() -> None:
    assert position_of(column(NodeX="120.5", NodeY="-40")) == (120.5, -40.0)
    for extra in ({"NodeX": "1"}, {"NodeX": "", "NodeY": "2"}, {"NodeX": "inf", "NodeY": "2"}):
        assert position_of(column(**extra)) is None


def test_a_machine_is_closed_outside_its_hours() -> None:
    noon = datetime(2026, 1, 2, 12, tzinfo=timezone.utc)
    hours = '[{"from": "22:00", "to": "07:00"}]'
    assert machine_closed(None, noon, timezone.utc) is None
    assert machine_closed(hours, noon.replace(hour=23), timezone.utc) is None
    said = "outside its hours until 2026-01-02T22:00+00:00"
    assert machine_closed(hours, noon, timezone.utc) == said


def test_a_run_waits_for_its_start_time() -> None:
    start = datetime(2026, 1, 2, 22, tzinfo=timezone(timedelta(hours=2)))
    stored = start.isoformat()
    assert not_started(None, start) is None
    assert not_started(stored, start - timedelta(seconds=1)) == f"scheduled to start at {stored}"
    assert not_started(stored, start.astimezone(timezone.utc)) is None
