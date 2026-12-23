"""Stand-ins for what T41 brings, for tests only: steps that make image calls
and a provider for an ``sd`` host. No image server, no real images."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from types import SimpleNamespace

from odt.contracts import (
    ColumnSpec,
    CompletionRequest,
    CompletionResult,
    MachineInfo,
    Outcome,
    Provider,
    Think,
)
from odt.db import repo_fleet
from odt.db.repo_votes import Provenance
from odt.domain import ParsedAnswer
from odt.domain.extra import image_of
from odt.engine import steps
from odt.engine.health import make_host_provider
from odt.engine.steps import Call, CellState, Kept, PlainSteps, Steps

#: A name that reads like an Ollama cloud tag: to an image server it is one more model.
PICTURES = "example/pictures-cloud"


def picture(name: str = "picture", prompt: str = "A picture of {note}") -> ColumnSpec:
    return ColumnSpec(name=name, prompt=prompt, explain=False, extra={"image": {"model": PICTURES}})


class ImageSteps(PlainSteps):
    """One image call; the file is kept beside the database."""

    def __init__(self, *, fail: str = "") -> None:
        self.fail = fail  # "keep" or "record"
        self.discarded: list[Path] = []

    def next_call(self, state: CellState) -> Call:
        image = image_of(state.spec)
        assert image is not None
        return Call(
            role="answer",
            models=(image.model,),
            messages=state.prompt().messages,
            schema={},
            think=Think.OFF,
            max_tokens=0,
            temperature=0.0,
            parse=lambda result: ParsedAnswer(Outcome.OK, result.text, None, ""),
            kind="image",
            timeout_s=600.0,
            keep=self._keep,
        )

    def _keep(self, result: CompletionResult, data_dir: Path, project_id: str) -> Kept:
        if self.fail == "keep":
            raise OSError("synthetic: the disk is full")
        folder = data_dir / "files" / project_id / "images"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{len(list(folder.iterdir()))}.png"
        path.write_bytes(b"synthetic")
        relative = path.relative_to(data_dir).as_posix()

        def record(conn: sqlite3.Connection, cell_id: int, by: Provenance) -> None:
            if self.fail == "record":
                raise ValueError("synthetic: cannot record")
            conn.execute(
                "INSERT INTO images (id, cell_id, file, seed, params, machine_id, machine_name,"
                " served_model, elapsed_ms, created_at)"
                " VALUES (?, ?, ?, 1, '{}', ?, ?, ?, ?, '2026-01-01T00:00:00')",
                (path.stem, cell_id, relative, by.machine_id, by.machine_name,
                 by.served_model, by.elapsed_ms),
            )  # fmt: skip

        def discard() -> None:
            self.discarded.append(path)
            path.unlink()

        return Kept(relative, record, discard)


def install(monkeypatch: object, made: ImageSteps) -> None:
    """Make ``made`` claim every image column, as a module ``*_steps`` would."""
    real = steps._extensions()

    def steps_for(spec: ColumnSpec) -> Steps | None:
        return made if image_of(spec) is not None else None

    module = SimpleNamespace(steps_for=steps_for)
    monkeypatch.setattr(steps, "_extensions", lambda: (module, *real))  # type: ignore[attr-defined]


class ImageProvider:
    """Stands for one image server."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.requests: list[CompletionRequest] = []
        self.cancels = 0
        self.delay_s = 0.0

    async def probe(self) -> list[MachineInfo]:
        return [MachineInfo(self.name, True, (PICTURES,), 1, None, "0")]

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        self.requests.append(request)
        await asyncio.sleep(self.delay_s)
        return CompletionResult("x", 0, 0, 0, 5, self.name, request.model, "stop")

    async def cancel(self) -> None:
        self.cancels += 1


class ImageServers:
    """The ``sd`` hosts of a test, and the factory that answers for them."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.providers: dict[str, ImageProvider] = {}

    def add(self, name: str, *, trusted: bool = True) -> ImageProvider:
        """An ``sd`` host, its machine recorded as a probe would."""
        host = repo_fleet.add_host(self.conn, name, "sd", "http://127.0.0.1:9")
        provider = self.providers[name] = ImageProvider(name)
        info = MachineInfo(name, True, (PICTURES,), 1, None, "0")
        [machine] = repo_fleet.record_machines(self.conn, host.id, [info])
        repo_fleet.set_trusted(self.conn, machine.id, trusted)
        return provider

    def factory(self, host: repo_fleet.Host) -> Provider:
        return self.providers[host.name] if host.kind == "sd" else make_host_provider(host)
