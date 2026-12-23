"""Fixtures for the CLI tests: a temporary data directory, a fake Ollama on
loopback and synthetic files."""

from __future__ import annotations

import json
import socket
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from odt.cli import main
from odt.testing import FakeServer, LoopbackServer

DATA = "id,note\n1,the parcel arrived early\n2,the box was torn\n3,nothing to report\n"
CONFIG = "OutputColumn,PromptTemplate\nmood,Say the mood of the note\n"


@dataclass
class Result:
    code: int
    out: str
    err: str

    def json(self) -> Any:
        return json.loads(self.out)


Run = Callable[..., Result]


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "data"
    monkeypatch.setenv("ODT_DATA_DIR", str(path))
    return path


@pytest.fixture
def odt(data_dir: Path, capsys: pytest.CaptureFixture[str]) -> Run:
    def run(*argv: object) -> Result:
        capsys.readouterr()
        code = main([str(item) for item in argv])
        captured = capsys.readouterr()
        return Result(code, captured.out, captured.err)

    return run


@pytest.fixture
def fake() -> FakeServer:
    server = FakeServer(mode="ollama")
    server.honour_schema = True
    return server


@pytest.fixture
def url(fake: FakeServer) -> Iterator[str]:
    with LoopbackServer(fake) as running:
        yield running.base_url


@pytest.fixture
def dead_url() -> Iterator[str]:
    """A loopback port that is held but not listening."""
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        yield f"http://127.0.0.1:{held.getsockname()[1]}"


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    data, config = tmp_path / "notes.csv", tmp_path / "config.csv"
    data.write_text(DATA, encoding="utf-8")
    config.write_text(CONFIG, encoding="utf-8")
    return data, config
