"""Operator configuration.

There is none in files: the data directory is ``ODT_DATA_DIR``
(``odt.engine.default_data_dir``, DESIGN §15) and hosts are rows of the
database (``odt host add``). Keep site-specific values out of this module and
out of the repository (invariant I7).

Also here, for every layer to share: which model tags would send rows off this
computer (I4, DESIGN §15). Ollama serves some tags from its cloud through the
local server, so a loopback address says nothing about where a row goes.
"""

from __future__ import annotations

import os
from collections.abc import Iterable

#: ``1`` on an ODT process lets it use cloud tags. Nothing else turns them on.
ALLOW_CLOUD_ENV = "ODT_ALLOW_CLOUD_MODELS"


def is_cloud_model(tag: str) -> bool:
    """A tag Ollama serves from its cloud, whatever address the host has."""
    return tag.strip().casefold().endswith(("-cloud", ":cloud"))


def cloud_models_allowed() -> bool:
    return os.environ.get(ALLOW_CLOUD_ENV, "").strip() == "1"


def permitted_models(tags: Iterable[str]) -> tuple[str, ...]:
    """``tags`` without those this process must not send a row to."""
    allowed = cloud_models_allowed()
    return tuple(tag for tag in tags if allowed or not is_cloud_model(tag))


def cloud_refusal(tag: str) -> str:
    """Why a cloud tag is refused, and what a person can do."""
    return (
        f"{tag!r} runs in Ollama's cloud, so rows sent to it leave this computer; name a"
        f" local model (a person can allow cloud models by starting ODT with {ALLOW_CLOUD_ENV}=1)"
    )
