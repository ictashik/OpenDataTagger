"""One fake machine host as a process of its own, for the end-to-end tests.

``odt.testing.fake_server`` with one change: the answer is a function of the
machine that gives it and of the prompt, so that every stored value can be
traced back to the one request that produced it. A router takes turns among
the machines it is allowed to use, and both kinds log to a file, which
survives the process being killed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import threading
from pathlib import Path
from typing import Any

from odt.testing import FakeBackend, FakeServer, serve

MODEL = "fake-model"


def answer_for(machine: str, prompt: str) -> str:
    """The one value ``machine`` gives for ``prompt`` (the user message)."""
    digest = hashlib.sha256(f"{machine}\n{prompt}".encode()).hexdigest()
    return f"v-{digest[:24]}"


def explanation_for(answer: str) -> str:
    return f"because {answer}"


class TracedServer(FakeServer):
    """A FakeServer whose answers say which machine saw which prompt."""

    def __init__(self, name: str, *, log_path: Path, backends: list[FakeBackend]) -> None:
        super().__init__("router" if backends else "ollama", log_path=log_path)
        self.model_tags = [MODEL]
        if backends:
            self.backends = backends
        self._answering = name
        self._turn = 0

    def _provenance(self, request_headers: dict[str, str]) -> tuple[str, str] | None:
        allowed = [
            name.strip() for name in request_headers.get("x-fleet-allow", "").split(",") if name
        ]
        eligible = [b for b in self.backends if b.up and (not allowed or b.name in allowed)]
        if not eligible:
            return None
        self._turn += 1
        backend = eligible[self._turn % len(eligible)]
        self._answering = backend.name  # no await before the reply is built
        return backend.name, backend.model

    def _reply_content(self, request: Any, *_: str) -> str:  # a model tag follows in later versions
        if "messages" not in request:  # its sender died before the whole body arrived
            return ""
        answer = answer_for(self._answering, request["messages"][1]["content"])
        reply = {"answer": answer}
        schema = request["response_format"]["json_schema"]["schema"]
        if "explanation" in schema["properties"]:
            reply["explanation"] = explanation_for(answer)
        return json.dumps(reply)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", required=True, help="the host name (an ollama's machine name)")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--log-file", type=Path, required=True)
    parser.add_argument("--delay", type=float, default=0.0, help="seconds per completion")
    parser.add_argument(
        "--backend", action="append", default=[], metavar="NAME:SLOTS", help="makes it a router"
    )
    args = parser.parse_args()
    backends = [
        FakeBackend(name=name, model=MODEL, context=8192, batch_slots=int(slots))
        for name, slots in (item.split(":") for item in args.backend)
    ]
    server = TracedServer(args.name, log_path=args.log_file, backends=backends)
    server.completion_delay_s = args.delay
    with serve(server, port=args.port) as base_url:
        print(base_url, flush=True)
        threading.Event().wait()


if __name__ == "__main__":
    main()
