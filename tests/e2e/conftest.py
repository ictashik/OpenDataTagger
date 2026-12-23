"""Fixtures of the end-to-end tests. Synthetic data only, loopback only."""

from __future__ import annotations

from pathlib import Path

import pytest
from e2e_world import World

#: Output columns: name and prompt. Each sees the answers of those before it.
TASKS = {
    "topic": "Name the topic of the note.",
    "tone": "Name the tone of the note.",
    "gist": "Say the gist of the note in a few words.",
}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    with World(tmp_path, TASKS) as found:
        monkeypatch.setenv("ODT_DATA_DIR", str(found.data_dir))
        yield found
