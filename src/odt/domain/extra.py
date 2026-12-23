"""The settings kept in ``ColumnSpec.extra`` (DESIGN §22, §23, §24).

``quality`` (§20) is read by :mod:`odt.domain.quality`. Here are the others:
``image`` and ``images`` (§22), ``retrieval`` (§23), and what the v1 import
stored for a column: ``ImageParams``, ``RetrievalConfig``, ``NodeX``,
``NodeY``, and for the columns of an image project ``ImageNaming`` and
``ImageFormat``. A key of this design wins over the v1 one.

Pure: a spec goes in, settings come out, or :class:`ExtraError` says why not.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from typing import Any

from odt.contracts import AnswerType, ColumnSpec

#: A seed is what a 32-bit generator takes.
MAX_SEED = 2**32 - 1
_FORMATS = {"png": "png", "jpg": "jpg", "jpeg": "jpg"}
_IMAGE_KEYS = (
    "model",
    "negative_prompt",
    "width",
    "height",
    "steps",
    "guidance",
    "seed",
    "num_images",
    "loras",
    "scheduler",
    "name_from",
    "format",
    "check",
)
#: v1 kept a model hub token beside the image settings. None is stored (§22).
_TOKEN = "hf_token"
_CHECK_KEYS = ("models", "prompt", "max_attempts")
#: The most generations one cell of a checked column may take.
MAX_CHECK_ATTEMPTS = 20


class ExtraError(ValueError):
    """A setting that cannot be used. The message names the key."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(f"{field}: {message}")
        self.field = field


@dataclass(frozen=True)
class Lora:
    id: str
    scale: float = 1.0


@dataclass(frozen=True)
class Check:
    """Make-and-check (§22): vision models judge each image the column makes."""

    models: tuple[str, ...]
    """Tags treated as the same model."""
    prompt: str
    max_attempts: int = 3
    """Generations at most: after the last, the cell keeps its image, flagged."""


@dataclass(frozen=True)
class ImageSettings:
    """One image column (§22). ``model`` is empty while none is chosen."""

    model: str = ""
    negative_prompt: str = ""
    width: int = 512
    height: int = 512
    steps: int = 30
    guidance: float = 7.5
    seed: int | None = None
    num_images: int = 1
    loras: tuple[Lora, ...] = ()
    scheduler: str = "default"
    name_from: str | None = None
    format: str = "png"
    check: Check | None = None


@dataclass(frozen=True)
class Retrieval:
    """§23."""

    top_k: int = 3
    options_from: str | None = None


def is_image(spec: ColumnSpec) -> bool:
    """Whether the column makes images. v1 knew one by its ``ImageParams``."""
    return spec.extra.get("image") is not None or bool(
        str(spec.extra.get("ImageParams") or "").strip()
    )


def holds_token(spec: ColumnSpec) -> bool:
    """Whether the column's image settings carry a model hub token."""
    image = spec.extra.get("image")
    if isinstance(image, Mapping) and _TOKEN in image:
        return True
    params = spec.extra.get("ImageParams")
    return _TOKEN in str(params or "") or _TOKEN in _json_object(params)


def without_token(params: str) -> str:
    """v1's ``ImageParams`` without its token; unchanged when it names none.
    Text that cannot be read is dropped whole."""
    found = dict(_json_object(params))
    if _TOKEN not in params and _TOKEN not in found:
        return params
    found.pop(_TOKEN, None)
    return json.dumps(found)


def image_of(spec: ColumnSpec) -> ImageSettings | None:
    """The image settings of a column, None for a column that makes text."""
    if not is_image(spec):
        return None
    if spec.type is not AnswerType.TEXT:  # its value is the path of a file
        raise ExtraError("image", "an image column is of type text")
    raw = spec.extra.get("image")
    if raw is not None:
        if not isinstance(raw, Mapping):
            raise ExtraError("image", "must be an object")
        for key in raw:
            if key not in _IMAGE_KEYS:
                raise ExtraError(f"image.{key}", f"not a key here; use {', '.join(_IMAGE_KEYS)}")
        return _image(raw, "image")
    found = dict(_json_object(spec.extra.get("ImageParams")))
    # v1 once had a single LoRA, and kept the naming column and format on the project.
    if not found.get("loras") and found.get("lora"):
        found["loras"] = [{"id": found["lora"], "scale": found.get("lora_scale")}]
    found["name_from"] = spec.extra.get("ImageNaming")
    found["format"] = spec.extra.get("ImageFormat")
    return _image({k: v for k, v in found.items() if k in _IMAGE_KEYS}, "ImageParams")


def with_image_model(spec: ColumnSpec, model: str) -> ColumnSpec:
    """The image column making one picture per cell with ``model``: what an
    arena's contender runs (§21). ``check`` is left out, so that a model's first
    picture is the one compared; every other setting stays as it is."""
    raw = spec.extra.get("image")
    if raw is None:  # a column the v1 import made
        found = image_of(spec)
        assert found is not None  # asked of image columns only
        raw = asdict(found)
    settings = {**raw, "model": model, "num_images": 1}
    settings.pop("check", None)
    return replace(spec, extra={**spec.extra, "image": settings})


def _image(raw: Mapping[str, Any], field: str) -> ImageSettings:
    # v1 wrote every number as text, and an empty one for "the default".
    given = {key: value for key, value in raw.items() if value is not None and value != ""}
    base = ImageSettings()
    seed = _whole(given, "seed", field, -1, -1, MAX_SEED)
    found = str(given.get("format", base.format)).strip().lower()
    if found not in _FORMATS:
        raise ExtraError(f"{field}.format", "must be png or jpg")
    name_from = str(given.get("name_from", "")).strip()
    return ImageSettings(
        model=_text(given, "model", field, "").strip(),
        negative_prompt=_text(given, "negative_prompt", field, ""),
        width=_whole(given, "width", field, base.width, 64, 4096),
        height=_whole(given, "height", field, base.height, 64, 4096),
        steps=_whole(given, "steps", field, base.steps, 1, 500),
        guidance=_number(given.get("guidance", base.guidance), f"{field}.guidance", 0, 100),
        seed=None if seed < 0 else seed,
        num_images=_whole(given, "num_images", field, 1, 1, 16),
        loras=_loras(given.get("loras", []), f"{field}.loras"),
        scheduler=_text(given, "scheduler", field, base.scheduler).strip() or base.scheduler,
        name_from=name_from or None,
        format=_FORMATS[found],
        check=_check(given.get("check"), f"{field}.check"),
    )


def _check(raw: Any, field: str) -> Check | None:
    """``check``; None when the column has none (an empty object counts)."""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ExtraError(field, "must be an object")
    if not raw:
        return None
    for key in raw:
        if key not in _CHECK_KEYS:
            raise ExtraError(f"{field}.{key}", f"not a key here; use {', '.join(_CHECK_KEYS)}")
    models = raw.get("models")
    if (
        not isinstance(models, (list, tuple))
        or not models
        or not all(isinstance(tag, str) and tag.strip() for tag in models)
    ):
        raise ExtraError(f"{field}.models", "must be a list of model tags, at least one")
    prompt = raw.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ExtraError(f"{field}.prompt", "must say what to check")
    given = {key: value for key, value in raw.items() if value is not None}
    return Check(
        tuple(dict.fromkeys(tag.strip() for tag in models)),
        prompt,
        _whole(given, "max_attempts", field, Check.max_attempts, 1, MAX_CHECK_ATTEMPTS),
    )


def _text(given: Mapping[str, Any], key: str, field: str, default: str) -> str:
    value = given.get(key, default)
    if not isinstance(value, str):
        raise ExtraError(f"{field}.{key}", "must be text")
    return value


def _number(value: Any, field: str, low: float, high: float) -> float:
    if isinstance(value, str):
        try:
            value = float(value.strip())
        except ValueError:
            raise ExtraError(field, "must be a number") from None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ExtraError(field, "must be a number")
    if not math.isfinite(value) or not low <= value <= high:
        raise ExtraError(field, f"must be from {low:g} to {high:g}")
    return float(value)


def _whole(
    given: Mapping[str, Any], key: str, field: str, default: int, low: int, high: int
) -> int:
    value = given.get(key, default)
    if isinstance(value, str):
        value = value.strip()
        if value.removeprefix("-").isdecimal():
            value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ExtraError(f"{field}.{key}", f"must be a whole number from {low} to {high}")
    return value


def _loras(value: Any, field: str) -> tuple[Lora, ...]:
    if not isinstance(value, (list, tuple)):
        raise ExtraError(field, "must be a list")
    found: list[Lora] = []
    for place, item in enumerate(value):
        name = item.get("id") if isinstance(item, Mapping) else None
        if not isinstance(name, str) or not name.strip():
            raise ExtraError(f"{field}[{place}]", "needs an id")
        scale = item.get("scale")
        if scale is None or scale == "":
            scale = 1.0
        found.append(Lora(name.strip(), _number(scale, f"{field}[{place}].scale", -10, 10)))
    return tuple(found)


def _json_object(value: Any) -> Mapping[str, Any]:
    """A v1 config cell that holds JSON; {} when it holds nothing usable."""
    if isinstance(value, Mapping):
        return value
    try:
        found = json.loads(str(value or "{}"))
    except (ValueError, RecursionError):
        return {}
    return found if isinstance(found, dict) else {}


def image_inputs_of(spec: ColumnSpec) -> tuple[str, ...]:
    """The image columns whose images go with this column's call (§22)."""
    raw = spec.extra.get("images")
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)) or not all(isinstance(n, str) and n for n in raw):
        raise ExtraError("images", "must be a list of column names")
    return tuple(dict.fromkeys(raw))


def images_waited_for(spec: ColumnSpec) -> tuple[str, ...]:
    """The names :func:`image_inputs_of` adds to what a column depends on. None
    for an image column, which sends no images, nor for a setting that cannot
    be read, which starting a run refuses."""
    if is_image(spec):
        return ()
    try:
        return image_inputs_of(spec)
    except ExtraError:
        return ()


def retrieval_of(spec: ColumnSpec) -> Retrieval | None:
    """§23. None for a column that looks nothing up."""
    raw = spec.extra.get("retrieval")
    if raw is None:
        old = _json_object(spec.extra.get("RetrievalConfig"))
        if not old.get("enabled"):
            return None
        try:
            top_k = max(1, int(old.get("top_k") or 3))
        except (TypeError, ValueError, OverflowError):
            top_k = 3
        return Retrieval(top_k=min(top_k, 100))
    if not isinstance(raw, Mapping):
        raise ExtraError("retrieval", "must be an object")
    for key in raw:
        if key not in ("top_k", "options_from"):
            raise ExtraError(f"retrieval.{key}", "not a key here; use top_k, options_from")
    options_from = raw.get("options_from")
    if options_from is not None and (not isinstance(options_from, str) or not options_from):
        raise ExtraError("retrieval.options_from", "must name a column of a reference CSV")
    return Retrieval(
        top_k=_whole(raw, "top_k", "retrieval", 3, 1, 100), options_from=options_from
    )


def position_of(spec: ColumnSpec) -> tuple[float, float] | None:
    """Where v1's graph view had the column, to start from (§24)."""
    try:
        x, y = float(spec.extra["NodeX"]), float(spec.extra["NodeY"])
    except (KeyError, TypeError, ValueError):
        return None
    return (x, y) if math.isfinite(x) and math.isfinite(y) else None
