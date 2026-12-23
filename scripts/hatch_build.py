"""Puts the built web app into the wheel, as ``odt/web`` (T27).

An editable install (``uv sync``) serves ``web/dist`` where it is. A wheel
without the web app would answer no page, so building one is refused.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


class WebAppHook(BuildHookInterface):  # type: ignore[type-arg]
    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if version == "editable":
            return
        dist = Path(self.root) / "web" / "dist"
        if not (dist / "index.html").is_file():
            raise RuntimeError("the web app is not built: run `make dist`")
        build_data["force_include"][str(dist)] = "odt/web"
