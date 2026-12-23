"""The processes of an end-to-end test: fake machines and the ``odt`` command.

Everything is a real process on loopback, so that ``SIGKILL`` means what it
means in production: no handler runs, nothing is flushed, no lease is given
back. Only processes started here are ever signalled.
"""

from __future__ import annotations

import json
import os
import re
import select
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

from e2e_machine import answer_for

from odt.testing import LoggedRequest, read_request_log

_MACHINE_SCRIPT = Path(__file__).with_name("e2e_machine.py")
_COMPLETIONS = ("/v1/chat/completions", "/batch/v1/chat/completions")
_ROW = re.compile(r"synthetic note (\d+)")
_TASK = re.compile(r"^Task: (.*)$", re.MULTILINE)
_START_S = 20.0


@dataclass
class Machine:
    """One fake host process. ``backends`` non-empty makes it a router."""

    name: str
    log: Path
    delay_s: float
    backends: dict[str, int] = field(default_factory=dict)
    port: int = 0
    process: subprocess.Popen[str] | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def machines(self) -> tuple[str, ...]:
        """The names ODT records answers under."""
        return tuple(self.backends) or (self.name,)

    def start(self) -> None:
        """Listen, on the same port as last time."""
        command = [sys.executable, str(_MACHINE_SCRIPT), "--name", self.name]
        command += ["--port", str(self.port), "--log-file", str(self.log)]
        command += ["--delay", str(self.delay_s)]
        for name, slots in self.backends.items():
            command += ["--backend", f"{name}:{slots}"]
        self.process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
        assert self.process.stdout is not None
        ready, _, _ = select.select([self.process.stdout], [], [], _START_S)
        line = self.process.stdout.readline() if ready else ""
        assert line.startswith("http://"), f"fake machine {self.name} did not start"
        self.port = int(line.rsplit(":", 1)[1])

    def kill(self) -> None:
        if self.process is not None:
            self.process.kill()
            self.process.wait(10)
            if self.process.stdout is not None:
                self.process.stdout.close()
            self.process = None

    def completions(self) -> list[LoggedRequest]:
        if not self.log.exists():
            return []
        return [r for r in read_request_log(self.log) if r.path in _COMPLETIONS]


@dataclass(frozen=True)
class Asked:
    """One completion request, read back from a machine's log."""

    server: str
    row: int
    column: str
    prompt: str
    received_at: float
    status: int | None
    answers: dict[str, str]  # answer -> the machine that would have given it


class World:
    """A data directory, its fake machines and the processes working on them."""

    def __init__(self, root: Path, tasks: dict[str, str]) -> None:
        self.root = root
        self.data_dir = root / "data"
        self.tasks = {prompt: column for column, prompt in tasks.items()}
        self.machines: dict[str, Machine] = {}
        self.engine: subprocess.Popen[bytes] | None = None
        self.cut_short: list[float] = []  # when each request without a whole body came
        self._engines = 0
        self.env = {**os.environ, "ODT_DATA_DIR": str(self.data_dir)}
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
            self.env.pop(name, None)
            self.env.pop(name.lower(), None)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.kill_engine()
        for machine in self.machines.values():
            machine.kill()

    def add_machine(
        self, name: str, *, delay_s: float = 0.0, backends: dict[str, int] | None = None
    ) -> Machine:
        machine = Machine(name, self.root / f"{name}.log", delay_s, backends or {})
        machine.start()
        self.machines[name] = machine
        return machine

    def odt(self, *args: object, timeout: float = 120.0) -> str:
        """Run one command as a person would; it must succeed."""
        command = [sys.executable, "-m", "odt.cli", *map(str, args)]
        done = subprocess.run(
            command, env=self.env, capture_output=True, text=True, timeout=timeout
        )
        assert done.returncode == 0, f"odt {args[0]} failed: {done.stderr[-2000:]}"
        return done.stdout

    def odt_json(self, *args: object) -> Any:
        return json.loads(self.odt(*args, "--json"))

    def start_engine(self) -> None:
        self._engines += 1
        with (self.root / f"engine-{self._engines}.log").open("wb") as log:
            self.engine = subprocess.Popen(
                [sys.executable, "-m", "odt.cli", "engine"], env=self.env, stderr=log
            )

    def kill_engine(self) -> None:
        """SIGKILL: the engine gets no chance to tidy up."""
        if self.engine is not None:
            self.engine.kill()
            self.engine.wait(10)
            self.engine = None

    def stop_engine(self) -> int:
        """SIGTERM, as a service manager would: the exit code."""
        assert self.engine is not None
        self.engine.terminate()
        code = self.engine.wait(30)
        self.engine = None
        return code

    def engine_logs(self) -> str:
        return "".join(p.read_text() for p in sorted(self.root.glob("engine-*.log")))

    def wait_for(
        self, condition: Callable[[], object], what: str, *, timeout: float = 90.0
    ) -> None:
        deadline = time.monotonic() + timeout
        while not condition():
            assert self.engine is None or self.engine.poll() is None, (
                f"the engine died while waiting for {what}: {self.engine_logs()[-3000:]}"
            )
            assert time.monotonic() < deadline, f"timed out waiting for {what}"
            time.sleep(0.05)

    def asked(self) -> list[Asked]:
        """Every completion request any machine received whole. One whose sender
        was killed while sending it asks about no cell: see ``cut_short``."""
        found: list[Asked] = []
        self.cut_short = []
        for server in self.machines.values():
            for request in server.completions():
                try:
                    prompt = request.json_body()["messages"][1]["content"]
                except ValueError:
                    self.cut_short.append(request.received_at)
                    continue
                row, task = _ROW.search(prompt), _TASK.search(prompt)
                assert row and task, "a request that is no cell of this run"
                found.append(
                    Asked(
                        server=server.name,
                        row=int(row.group(1)),
                        column=self.tasks[task.group(1)],
                        prompt=prompt,
                        received_at=request.received_at,
                        status=request.status,
                        answers={answer_for(m, prompt): m for m in server.machines},
                    )
                )
        found.sort(key=lambda asked: asked.received_at)
        return found
