"""Fake Ollama and fake router servers for tests (DESIGN §8, §9).

ONE ASGI app in two modes. Tests never call a real machine (RULES §5.4); every
provider test runs against this module, in process, on a loopback socket or as
a separate process:

- in process:   ``httpx.ASGITransport(app=FakeServer(mode="ollama"))``
- real socket:  ``with serve(FakeServer(mode="router")) as base_url: …``
                (uvicorn in a daemon thread; host is always 127.0.0.1)
- killable:     ``with LoopbackServer(server) as running:`` then
                ``running.kill()`` and ``running.start()`` (same port)
- CLI:          ``python -m odt.testing.fake_server --port 0 --mode router``
                (prints the bound base URL on its first stdout line; ``--help``
                lists the switches; kill the process to kill the machine)

Several machines: run one server per ``ollama`` host; a ``router`` has one per
entry of ``backends``.

Behaviour switches (plain attributes; set them on the instance before the
request, or mutate between requests):

- ``POST /api/embed`` (ollama mode): a unit vector per input, the same text
  giving the same vector and shared words a greater similarity. A model that is
  not in ``model_tags`` answers 404. ``fail_embeddings`` makes it answer
  ``fail_status``.
- ``POST /api/pull`` (ollama mode): the NDJSON a real pull sends, over
  ``pull_seconds``; the model is then listed. ``pull_error`` ends it with an
  error line and ``pull_cut`` ends it before ``success``. ``DELETE
  /api/delete`` removes a listed model. ``pulls`` and ``deletes`` name what was
  asked for; ``tag_info`` adds fields to a tag's ``/api/tags`` entry.
- ``delay_s``: sleep before answering every request (timeout tests).
  ``completion_delay_s`` delays completions only, so health probes stay quick.
- ``fail_nth``: every Nth request fails with ``fail_status`` (default 500) and
  an error body carrying ``fail_code`` and ``failure_message`` when set. The
  count includes discovery requests unless ``fail_completions_only`` is set,
  which counts and fails completions only (a host whose probe works).
- ``invalid_nth``: every Nth completion answers 200 with content that is not
  JSON (outcome ``invalid``, §7).
- ``malformed_body``: answer completions with 200 and an invalid JSON body.
- ``finish_reason``, ``reply_content``, ``thinking_text``, ``thinking_field``,
  ``prompt_tokens``, ``completion_tokens``: the completion payload.
- ``script``: ``script(model, request_body)`` chooses the answer of one
  completion, so that models can disagree or be wrong: a ``str`` is the content,
  a ``dict`` or ``list`` is sent as JSON, None leaves the switches below to it.
  ``model`` is the tag that answers. ``replies`` (model -> content) is the same
  by model alone, and the CLI's ``--reply``.
- ``honour_schema``: answer completions with a minimal JSON instance of the
  request's ``response_format`` schema (T15 and T18 validate answers against
  what they asked for).
- Router mode only: ``omit_backend_header`` / ``omit_model_header`` drop a
  provenance header; ``force_backend`` / ``force_model`` override it.
  ``force_backend`` also bypasses the restriction check — it is the switch
  that produces a disallowed reply on purpose (the I4 tests).
- Restriction headers: the fake router honours ``X-Fleet-Allow`` and
  ``X-Fleet-Models`` — only an eligible backend answers, and when nothing is
  eligible it answers 503 ``no_eligible_backend`` (DESIGN §9). An empty
  header value counts as missing.
- Discovery data: ``version``, ``model_tags``, ``context_length`` (ollama);
  ``backends`` (router — several machines, different models and contexts).

The request log: ``requests`` in memory, in arrival order, with the ``status``
answered (None while unanswered, and for good if the server was killed first).
With ``log_path`` it is also appended to a file, which outlives the process;
``read_request_log`` reads it back.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import json
import logging
import math
import re
import threading
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, Self

import uvicorn

Mode = Literal["ollama", "router"]
Script = Callable[[str, dict[str, Any]], "str | dict[str, Any] | list[Any] | None"]

#: Seconds to wait for the uvicorn thread to bind before giving up.
STARTUP_TIMEOUT_S = 10.0

ASGIReceive = Callable[[], Awaitable[dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True)
class LoggedRequest:
    """One request as it arrived: what to assert on (DESIGN §8, §9)."""

    method: str
    path: str
    headers: dict[str, str]
    body: bytes
    received_at: float = 0.0  # time.time() on arrival
    status: int | None = None  # None: never answered

    def json_body(self) -> Any:
        """The parsed JSON body; raises ValueError when it is not valid JSON."""
        return json.loads(self.body)


@dataclass
class FakeBackend:
    """One router backend: a machine behind the router door (§9)."""

    name: str
    model: str = "fake-model"
    context: int | None = 4096
    batch_slots: int = 1
    version: str = "0.0.0-fake"
    up: bool = True


class FakeServer:
    """The ASGI app: mode "ollama" speaks the §8 wire format, mode "router"
    the §9 contract. Everything a test needs to switch is a public attribute."""

    def __init__(self, mode: Mode = "ollama", *, log_path: Path | str | None = None) -> None:
        if mode not in ("ollama", "router"):
            raise ValueError(f"unknown mode: {mode!r} (expected 'ollama' or 'router')")
        self.mode = mode
        # ollama-mode discovery data
        self.version: str = "0.0.0-fake"
        self.model_tags: list[str] = ["fake-model"]
        self.context_length: int | None = 4096
        # pulling and deleting (ollama mode)
        self.tag_info: dict[str, dict[str, Any]] = {}
        self.pull_seconds: float = 0.0
        self.pull_size: int = 2_000_000_000
        self.pull_error: str | None = None
        self.pull_cut: bool = False
        self.pulls: list[str] = []
        self.deletes: list[str] = []
        #: Tags /api/tags and /api/show mark as served from elsewhere, as cloud models are.
        self.remote_tags: set[str] = set()
        # router-mode discovery data: several machines, different models/contexts
        self.backends: list[FakeBackend] = _default_backends()
        # behaviour switches
        self.delay_s: float = 0.0
        self.completion_delay_s: float = 0.0
        self.fail_nth: int | None = None
        self.fail_completions_only: bool = False
        self.fail_embeddings: bool = False
        self.invalid_nth: int | None = None
        self.fail_status: int = 500
        self.fail_code: str | None = None
        self.failure_message: str = "fake failure"
        self.malformed_body: bool = False
        self.honour_schema: bool = False
        self.script: Script | None = None
        self.replies: dict[str, str] = {}
        self.finish_reason: str = "stop"
        self.reply_content: str = '{"ok": true}'
        self.thinking_text: str | None = None
        self.thinking_field: str = "reasoning"
        self.prompt_tokens: int = 11
        self.completion_tokens: int = 7
        self.omit_backend_header: bool = False
        self.omit_model_header: bool = False
        self.force_backend: str | None = None
        self.force_model: str | None = None
        # the request log
        self.requests: list[LoggedRequest] = []
        self.log_path = None if log_path is None else Path(log_path)
        if self.log_path is not None:
            _end_last_line(self.log_path)
        self._count: int = 0
        self._completions: int = 0

    # -- ASGI entry point -------------------------------------------------

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        assert scope["type"] == "http"
        method = str(scope["method"]).upper()
        path = str(scope["path"])
        headers = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope.get("headers", [])
        }
        body = await _read_body(receive)
        self._count += 1
        is_completion = method == "POST" and path == self._completion_path
        if is_completion:
            self._completions += 1
        entry = LoggedRequest(
            method=method, path=path, headers=headers, body=body, received_at=time.time()
        )
        index = len(self.requests)
        self.requests.append(entry)
        log_id = uuid.uuid4().hex  # unique across restarts that share one file
        self._write_log(_request_record(log_id, entry))
        # decided on arrival, so a slow request keeps its own turn
        fail = self._should_fail(is_completion)
        invalid = (
            is_completion
            and self.invalid_nth is not None
            and self._completions % self.invalid_nth == 0
        )
        delay = self.delay_s + (self.completion_delay_s if is_completion else 0.0)
        if delay > 0:
            await asyncio.sleep(delay)
        if not fail and self.mode == "ollama" and (method, path) == ("POST", "/api/pull"):
            self.requests[index] = replace(entry, status=200)
            self._write_log({"event": "response", "id": log_id, "status": 200})
            await self._pull(body, send)  # streamed, unlike every other reply
            return
        if fail:
            status, response_headers, response_body = _json_response(
                self.fail_status, self._failure_body()
            )
        else:
            status, response_headers, response_body = self._respond(
                method, path, body, headers, invalid=invalid
            )
        # logged before it is sent: a client that has the answer finds it here
        if index < len(self.requests) and self.requests[index] is entry:
            self.requests[index] = replace(entry, status=status)
        self._write_log({"event": "response", "id": log_id, "status": status})
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (name.encode("latin-1"), value.encode("latin-1"))
                    for name, value in response_headers
                ],
            }
        )
        await send({"type": "http.response.body", "body": response_body})

    def _write_log(self, record: dict[str, Any]) -> None:
        if self.log_path is None:
            return
        # opened per line: what is written survives the process being killed
        with self.log_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps(record) + "\n")

    # -- routing -----------------------------------------------------------

    @property
    def _completion_path(self) -> str:
        return "/v1/chat/completions" if self.mode == "ollama" else "/batch/v1/chat/completions"

    def _respond(
        self, method: str, path: str, body: bytes, headers: dict[str, str], *, invalid: bool
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        if method == "POST" and path == self._completion_path:
            return self._completion_response(body, headers, invalid=invalid)
        if self.mode == "ollama":
            return self._respond_ollama(method, path, body)
        return self._respond_router(method, path)

    def _respond_ollama(
        self, method: str, path: str, body: bytes
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        if method == "GET" and path == "/api/version":
            return _json_response(200, {"version": self.version})
        if method == "GET" and path == "/api/tags":
            listed = [
                {"name": t, "model": t} | self.tag_info.get(t, {}) | self._remote(t)
                for t in self.model_tags
            ]
            return _json_response(200, {"models": listed})
        if method == "POST" and path == "/api/show":
            return _json_response(200, self._ollama_show(body))
        if method == "POST" and path == "/api/embed":
            return self._embed_response(body)
        if method == "DELETE" and path == "/api/delete":
            return self._delete_response(body)
        return _not_found(method, path)

    def _respond_router(self, method: str, path: str) -> tuple[int, list[tuple[str, str]], bytes]:
        if method == "GET" and path == "/router/status":
            return _json_response(200, self._router_status())
        return _not_found(method, path)

    # -- payloads ----------------------------------------------------------

    def _should_fail(self, is_completion: bool) -> bool:
        if self.fail_nth is None:
            return False
        if not self.fail_completions_only:
            return self._count % self.fail_nth == 0
        return is_completion and self._completions % self.fail_nth == 0

    def _failure_body(self) -> dict[str, Any]:
        error: dict[str, Any] = {"message": self.failure_message}
        if self.fail_code is not None:
            error["code"] = self.fail_code
        return {"error": error}

    def _ollama_show(self, body: bytes) -> dict[str, Any]:
        """An /api/show reply: context length under a *.context_length key."""
        try:
            request: Any = json.loads(body) if body else {}
        except ValueError:
            request = {}
        name = request.get("model") if isinstance(request, dict) else None
        model_info: dict[str, Any] = {}
        if self.context_length is not None and isinstance(name, str) and name:
            model_info[f"{name}.context_length"] = self.context_length
        reply = {"model_info": model_info, "capabilities": ["completion"]}
        return reply | (self._remote(name) if isinstance(name, str) else {})

    def _remote(self, tag: str) -> dict[str, str]:
        if tag not in self.remote_tags:
            return {}
        return {"remote_host": "https://cloud.invalid", "remote_model": tag}

    def _embed_response(self, body: bytes) -> tuple[int, list[tuple[str, str]], bytes]:
        if self.fail_embeddings:
            return _json_response(self.fail_status, self._failure_body())
        try:
            request: Any = json.loads(body)
            model, given = request["model"], request["input"]
        except (ValueError, TypeError, KeyError):
            return _json_response(400, {"error": "expected model and input"})
        texts = [given] if isinstance(given, str) else given
        if not isinstance(texts, list) or not all(isinstance(text, str) for text in texts):
            return _json_response(400, {"error": "input must be text"})
        if model not in self.model_tags:
            return _json_response(404, {"error": f"model {model!r} not found"})
        return _json_response(200, {"model": model, "embeddings": [_embedding(t) for t in texts]})

    async def _pull(self, body: bytes, send: ASGISend) -> None:
        """A pull as Ollama streams it: one layer, in ten steps."""
        try:
            name = str(json.loads(body)["model"])
        except (ValueError, TypeError, KeyError):
            status, headers, said = _json_response(400, {"error": "model is required"})
        else:
            status, headers, said = 200, [("content-type", "application/x-ndjson")], b""
            self.pulls.append(name)
        encoded = [(key.encode("latin-1"), value.encode("latin-1")) for key, value in headers]
        await send({"type": "http.response.start", "status": status, "headers": encoded})
        if status != 200:
            await send({"type": "http.response.body", "body": said})
            return

        async def line(event: dict[str, Any]) -> None:
            data = (json.dumps(event) + "\n").encode()
            await send({"type": "http.response.body", "body": data, "more_body": True})

        digest = "sha256:" + hashlib.sha256(name.encode("utf-8", "replace")).hexdigest()
        await line({"status": "pulling manifest"})
        for step in range(1, 11):
            await asyncio.sleep(self.pull_seconds / 10)
            layer = {"status": f"pulling {digest[7:19]}", "digest": digest}
            await line(layer | {"total": self.pull_size, "completed": self.pull_size * step // 10})
        if self.pull_error is not None:
            await line({"error": self.pull_error})
        elif not self.pull_cut:
            tag = name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"
            if tag not in self.model_tags:
                self.model_tags.append(tag)
            self.tag_info[tag] = {
                "size": self.pull_size,
                "details": {"family": "fake", "parameter_size": "1B", "quantization_level": "Q4_0"},
            }
            await line({"status": "verifying sha256 digest"})
            await line({"status": "success"})
        await send({"type": "http.response.body", "body": b""})

    def _delete_response(self, body: bytes) -> tuple[int, list[tuple[str, str]], bytes]:
        try:
            name = str(json.loads(body)["model"])
        except (ValueError, TypeError, KeyError):
            return _json_response(400, {"error": "model is required"})
        self.deletes.append(name)
        for tag in (name, f"{name}:latest"):
            if tag in self.model_tags:
                self.model_tags.remove(tag)
                self.tag_info.pop(tag, None)
                return 200, [], b""
        return _json_response(404, {"error": f"model '{name}' not found"})

    def _router_status(self) -> dict[str, Any]:
        return {
            "backends": {
                backend.name: {
                    "up": backend.up,
                    "model": backend.model,
                    "context": backend.context,
                    "batch_slots": backend.batch_slots,
                    "version": backend.version,
                }
                for backend in self.backends
            }
        }

    def _completion_response(
        self, body: bytes, request_headers: dict[str, str], *, invalid: bool
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        if self.malformed_body:
            return 200, [("content-type", "application/json")], b"{not-json"
        try:
            request: Any = json.loads(body) if body else {}
        except ValueError:
            request = {}
        requested_model = request.get("model") if isinstance(request, dict) else None
        headers: list[tuple[str, str]] = [("content-type", "application/json")]
        if self.mode == "router":
            provenance = self._provenance(request_headers)
            if provenance is None:
                # §9: nothing is eligible — the run goes to waiting.
                return _json_response(
                    503,
                    {
                        "error": {
                            "code": "no_eligible_backend",
                            "message": "no backend matches the X-Fleet-Allow / X-Fleet-Models restriction",
                        }
                    },
                )
            backend_name, model_tag = provenance
            if not self.omit_backend_header:
                headers.append(("x-router-backend", backend_name))
            if not self.omit_model_header:
                headers.append(("x-router-model", model_tag))
        answering = dict(headers).get("x-router-model") or str(requested_model or "")
        content = "not json" if invalid else self._reply_content(request, answering)
        message: dict[str, Any] = {"role": "assistant", "content": content}
        if self.thinking_text is not None:
            message[self.thinking_field] = self.thinking_text
        payload = {
            "id": "chatcmpl-fake",
            "object": "chat.completion",
            "model": requested_model if requested_model is not None else "",
            "choices": [{"index": 0, "message": message, "finish_reason": self.finish_reason}],
            "usage": {
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
            },
        }
        return 200, headers, json.dumps(payload).encode()

    def _reply_content(self, request: Any, model: str) -> str:
        """The answer content: what ``script`` or ``replies`` say for ``model``,
        else a minimal instance of the requested schema when ``honour_schema``
        is set, else ``reply_content``."""
        if self.script is not None and isinstance(request, dict):
            said = self.script(model, request)
            if said is not None:
                return said if isinstance(said, str) else json.dumps(said)
        if model in self.replies:
            return self.replies[model]
        if self.honour_schema:
            schema = _requested_schema(request)
            if schema is not None:
                return _content_for_schema(schema)
        return self.reply_content

    def _provenance(self, request_headers: dict[str, str]) -> tuple[str, str] | None:
        """The (X-Router-Backend, X-Router-Model) pair for a router reply.

        Honours the §9 restriction headers: when ``X-Fleet-Allow`` /
        ``X-Fleet-Models`` are present, only an eligible backend answers;
        None means nothing is eligible and the caller answers 503
        ``no_eligible_backend``. ``force_backend`` bypasses the check: it is
        the switch that produces a disallowed reply on purpose (I4 tests).
        """
        if self.force_backend is not None:
            backend_name = self.force_backend
        else:
            eligible = self._eligible_backend(request_headers)
            if eligible is None:
                return None
            backend_name = eligible
        model_tag = self.force_model
        if model_tag is None:
            source = next(
                (backend for backend in self.backends if backend.name == backend_name), None
            )
            if source is None:
                source = next((backend for backend in self.backends if backend.up), None)
            if source is None and self.backends:
                source = self.backends[0]
            model_tag = source.model if source is not None else ""
        return backend_name, model_tag

    def _eligible_backend(self, request_headers: dict[str, str]) -> str | None:
        """The backend name a request may be answered from, or None.

        ``X-Fleet-Allow`` / ``X-Fleet-Models`` (when present) restrict which
        backends are eligible; None means nothing matches — the request is
        impossible (§9: no_eligible_backend). An empty header value counts as
        missing. Without either header every up backend is eligible (and with
        no backends at all the name is "unknown", as before).
        """
        allow = _header_list(request_headers.get("x-fleet-allow"))
        models = _header_list(request_headers.get("x-fleet-models"))
        if allow is None and models is None:
            up = [backend for backend in self.backends if backend.up]
            pool = up or self.backends
            return pool[0].name if pool else "unknown"
        for backend in self.backends:
            if (
                backend.up
                and (allow is None or backend.name in allow)
                and (models is None or backend.model in models)
            ):
                return backend.name
        return None


# -- helpers -----------------------------------------------------------------


#: The size of the fake embedding vectors.
EMBEDDING_SIZE = 64


def _embedding(text: str) -> list[float]:
    """A bag of hashed words as a unit vector."""
    found = [0.0] * EMBEDDING_SIZE
    for word in re.findall(r"\w+", text.lower()) or [""]:
        found[hashlib.sha256(word.encode("utf-8", "replace")).digest()[0] % EMBEDDING_SIZE] += 1.0
    length = math.sqrt(sum(value * value for value in found))
    return [value / length for value in found]


def _default_backends() -> list[FakeBackend]:
    """Two synthetic backends with different models and context lengths."""
    return [
        FakeBackend(name="alpha", model="fake-model-a", context=4096, batch_slots=2),
        FakeBackend(name="beta", model="fake-model-b", context=8192, batch_slots=1),
    ]


def _header_list(value: str | None) -> list[str] | None:
    """A comma-separated header value as a list; None when absent or empty.

    Empty counts as missing (review round 2, finding 3's rule): an empty
    X-Fleet-Allow restricts nothing.
    """
    if value is None:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or None


def _requested_schema(request: Any) -> Any | None:
    """The JSON schema a completion request asks for (None when absent)."""
    if not isinstance(request, dict):
        return None
    response_format = request.get("response_format")
    if not isinstance(response_format, dict):
        return None
    json_schema = response_format.get("json_schema")
    if not isinstance(json_schema, dict):
        return None
    schema = json_schema.get("schema")
    return schema if isinstance(schema, dict) else None


def _content_for_schema(schema: dict[str, Any]) -> str:
    """A minimal synthetic JSON instance of a requested schema (honour_schema).

    Enough for the shapes ODT builds (§7: objects with string/number/boolean
    properties, enums, nested objects, arrays) so tests that validate answers
    get a reply that parses and validates. Anything exotic yields "".
    """
    return json.dumps(_instance_for(schema))


def _instance_for(schema: Any) -> Any:
    """One value instance of a JSON schema fragment: the smallest synthetic
    value that validates (first enum entry, minimum number, empty string)."""
    if not isinstance(schema, dict):
        return ""
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return enum[0]
    schema_type = schema.get("type")
    properties = schema.get("properties")
    if schema_type == "object" or isinstance(properties, dict):
        if isinstance(properties, dict):
            return {name: _instance_for(sub) for name, sub in properties.items()}
        return {}
    if schema_type == "array" or "items" in schema:
        return []
    if schema_type == "boolean":
        return True
    if schema_type in ("number", "integer"):
        minimum = schema.get("minimum")
        if isinstance(minimum, (int, float)) and not isinstance(minimum, bool):
            return minimum
        return 0
    return ""


async def _read_body(receive: ASGIReceive) -> bytes:
    body = bytearray()
    while True:
        message = await receive()
        chunk = message.get("body", b"")
        if chunk:
            body.extend(chunk)
        if not message.get("more_body", False):
            return bytes(body)


def _json_response(status: int, payload: Any) -> tuple[int, list[tuple[str, str]], bytes]:
    return status, [("content-type", "application/json")], json.dumps(payload).encode()


def _not_found(method: str, path: str) -> tuple[int, list[tuple[str, str]], bytes]:
    return _json_response(404, {"error": {"message": f"no route for {method} {path}"}})


# -- the request log file -----------------------------------------------------


def _request_record(log_id: str, entry: LoggedRequest) -> dict[str, Any]:
    return {
        "event": "request",
        "id": log_id,
        "received_at": entry.received_at,
        "method": entry.method,
        "path": entry.path,
        "headers": entry.headers,
        "body": entry.body.decode("utf-8", errors="surrogateescape"),
    }


def _end_last_line(path: Path) -> None:
    """Close a line a killed server left half written, before appending more."""
    if not path.exists():
        return
    with path.open("rb+") as log:
        if log.seek(0, 2) == 0:
            return
        log.seek(-1, 2)
        if log.read(1) != b"\n":
            log.write(b"\n")


def read_request_log(path: Path | str) -> list[LoggedRequest]:
    """The requests a server with ``log_path=path`` received, in arrival order.

    ``status`` is None for a request that was never answered. A line cut short
    by a kill is ignored.
    """
    entries: dict[str, LoggedRequest] = {}
    for line in Path(path).read_text(encoding="utf-8").split("\n")[:-1]:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if record["event"] == "request":
            entries[record["id"]] = LoggedRequest(
                method=record["method"],
                path=record["path"],
                headers=record["headers"],
                body=record["body"].encode("utf-8", errors="surrogateescape"),
                received_at=record["received_at"],
            )
        elif record["id"] in entries:
            entries[record["id"]] = replace(entries[record["id"]], status=record["status"])
    return list(entries.values())


# -- running for real (loopback only) -------------------------------------------


class LoopbackServer:
    """A FakeServer under uvicorn in a daemon thread, which can be killed.

    ``start`` binds 127.0.0.1; ``port`` 0 lets the OS pick a free port (RULES
    §5.5) and every later ``start`` takes that same port again, so a killed
    machine comes back at its old address. ``kill`` drops every connection
    without a reply, as a killed process does; ``stop`` lets requests in flight
    finish first. The FakeServer, with its switches and log, lives through both.
    """

    def __init__(self, server: FakeServer, *, host: str = "127.0.0.1", port: int = 0) -> None:
        self.server = server
        self.host = host
        self.port = port
        self._uvicorn: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def start(self) -> str:
        """Listen (again) and return the base URL."""
        if self._thread is not None:
            raise RuntimeError("fake server is already running")
        config = uvicorn.Config(self.server, host=self.host, port=self.port, log_level="warning")
        uvicorn_server = uvicorn.Server(config)

        async def _serve() -> None:
            self._loop = asyncio.get_running_loop()
            await uvicorn_server.serve()

        def _run() -> None:
            # uvicorn logs why it cannot listen, then exits: the loop below reports it
            with contextlib.suppress(SystemExit):
                asyncio.run(_serve())

        thread = threading.Thread(target=_run, name="odt-fake-server", daemon=True)
        thread.start()
        deadline = time.monotonic() + STARTUP_TIMEOUT_S
        while not (uvicorn_server.started and uvicorn_server.servers):
            if not thread.is_alive() or time.monotonic() >= deadline:
                uvicorn_server.should_exit = True
                thread.join(timeout=STARTUP_TIMEOUT_S)
                raise RuntimeError(f"fake server did not start on port {self.port}")
            time.sleep(0.005)
        self._uvicorn = uvicorn_server
        self._thread = thread
        self.port = _bound_port(uvicorn_server)
        return self.base_url

    def stop(self) -> None:
        """Shut down, answering what is in flight. A no-op when not running."""
        if self._uvicorn is None or self._thread is None:
            return
        self._uvicorn.should_exit = True
        self._thread.join(timeout=STARTUP_TIMEOUT_S)
        self._uvicorn = self._thread = self._loop = None

    def kill(self) -> None:
        """Go away at once: no reply to anything in flight. Returns when gone."""
        uvicorn_server, thread, loop = self._uvicorn, self._thread, self._loop
        if uvicorn_server is None or thread is None or loop is None:
            return

        def _drop() -> None:
            uvicorn_server.should_exit = True
            uvicorn_server.force_exit = True
            for listener in uvicorn_server.servers:
                listener.close()
            for connection in list(uvicorn_server.server_state.connections):
                connection.transport.abort()
            for task in list(uvicorn_server.server_state.tasks):
                task.cancel()

        # uvicorn would report each cancelled request as an application error
        errors = logging.getLogger("uvicorn.error")
        was_disabled, errors.disabled = errors.disabled, True
        try:
            loop.call_soon_threadsafe(_drop)
            thread.join(timeout=STARTUP_TIMEOUT_S)
        finally:
            errors.disabled = was_disabled
        self._uvicorn = self._thread = self._loop = None

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.stop()


@contextlib.contextmanager
def serve(server: FakeServer, *, host: str = "127.0.0.1", port: int = 0) -> Iterator[str]:
    """Run ``server`` on a loopback socket; yield its base URL (LoopbackServer)."""
    with LoopbackServer(server, host=host, port=port) as running:
        yield running.base_url


def _bound_port(uvicorn_server: uvicorn.Server) -> int:
    """The port the uvicorn thread actually bound (0 means OS-assigned)."""
    sockets = uvicorn_server.servers[0].sockets
    if not sockets:
        raise RuntimeError("fake server has no listening socket")
    return int(sockets[0].getsockname()[1])


# -- the command line -----------------------------------------------------------


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def _reply(spec: str) -> tuple[str, str]:
    """``MODEL=CONTENT``, split at the first ``=``."""
    model, separator, content = spec.partition("=")
    if not separator or not model:
        raise argparse.ArgumentTypeError(f"expected MODEL=CONTENT, got {spec!r}")
    return model, content


def _backend(spec: str) -> dict[str, Any]:
    """``name=N[,model=TAG][,context=N][,slots=N]`` → FakeBackend arguments."""
    keys = {"name": "name", "model": "model", "context": "context", "slots": "batch_slots"}
    fields: dict[str, Any] = {}
    for part in spec.split(","):
        key, separator, value = part.partition("=")
        if not separator or key not in keys or not value:
            raise argparse.ArgumentTypeError(
                f"expected name=N[,model=TAG][,context=N][,slots=N], got {spec!r}"
            )
        fields[keys[key]] = int(value) if key in ("context", "slots") else value
    if "name" not in fields:
        raise argparse.ArgumentTypeError(f"a backend needs a name: {spec!r}")
    return fields


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m odt.testing.fake_server",
        description="Fake Ollama / fleet-router server for tests (DESIGN §8, §9). Loopback only.",
    )
    add = parser.add_argument
    add("--port", type=int, default=0, help="port on 127.0.0.1 (0: the OS picks a free one)")
    add("--mode", choices=("ollama", "router"), default="ollama", help="which contract to emulate")
    add("--log-file", help="append the request log here (see read_request_log)")
    add(
        "--model",
        action="append",
        help="model tag served; repeatable for ollama. Router: the tag of the default backends",
    )
    add("--context", type=_positive, help="context length (ollama, and the default backends)")
    add(
        "--backend",
        action="append",
        type=_backend,
        metavar="name=N[,model=TAG][,context=N][,slots=N]",
        help="router: one machine; repeat for several (default: alpha and beta)",
    )
    add("--honour-schema", action="store_true", help="answer to match the requested schema")
    add(
        "--reply",
        action="append",
        type=_reply,
        metavar="MODEL=CONTENT",
        help="what one model answers, whatever it is asked; repeatable",
    )
    add("--delay", type=float, default=0.0, help="seconds before each completion is answered")
    add("--fail-nth", type=_positive, help="fail every Nth completion (discovery is unaffected)")
    add("--fail-status", type=int, default=500, help="HTTP status of those failures")
    add("--fail-code", help="error.code of those failures, e.g. no_capacity")
    add("--invalid-nth", type=_positive, help="every Nth completion answers with invalid JSON")
    add("--finish-reason", default="stop", help="finish_reason of completions, e.g. length")
    add("--omit-provenance", action="store_true", help="router: leave out both reply headers")
    add("--pull-seconds", type=float, default=0.0, help="ollama: seconds each pull takes")
    return parser


def build_server(args: argparse.Namespace) -> FakeServer:
    """The FakeServer the command-line arguments describe."""
    server = FakeServer(mode=args.mode, log_path=args.log_file)
    if args.model:
        if args.mode == "router" and len(args.model) > 1:
            raise ValueError("a router backend runs one model: use --backend for several")
        server.model_tags = list(args.model)
        for backend in server.backends:
            backend.model = args.model[0]
    if args.context is not None:
        server.context_length = args.context
        for backend in server.backends:
            backend.context = args.context
    if args.backend:
        unnamed: dict[str, Any] = {}
        if args.model:
            unnamed["model"] = args.model[0]
        if args.context is not None:
            unnamed["context"] = args.context
        server.backends = [FakeBackend(**{**unnamed, **fields}) for fields in args.backend]
    server.honour_schema = args.honour_schema
    server.replies = dict(args.reply or ())
    server.completion_delay_s = args.delay
    server.fail_nth = args.fail_nth
    server.fail_completions_only = True
    server.fail_status = args.fail_status
    server.fail_code = args.fail_code
    server.invalid_nth = args.invalid_nth
    server.finish_reason = args.finish_reason
    server.omit_backend_header = server.omit_model_header = args.omit_provenance
    server.pull_seconds = args.pull_seconds
    return server


def main(argv: list[str] | None = None) -> int:
    """CLI entry: ``python -m odt.testing.fake_server --port N --mode MODE``.

    Binds 127.0.0.1 only and prints the base URL on the first stdout line, so a
    test can parse it (``--port 0`` = OS-assigned free port).
    """
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        server = build_server(args)
    except ValueError as exc:
        parser.error(str(exc))
    with serve(server, port=args.port) as base_url:
        print(base_url, flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
