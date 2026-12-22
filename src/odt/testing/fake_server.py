"""Fake Ollama and fake router servers for tests (DESIGN §8, §9).

ONE ASGI app in two modes. Tests never call a real machine (RULES §5.4); every
provider test runs against this module, in process or on a loopback socket:

- in process:   ``httpx.ASGITransport(app=FakeServer(mode="ollama"))``
- real socket:  ``with serve(FakeServer(mode="router")) as base_url: …``
                (uvicorn in a daemon thread; host is always 127.0.0.1)
- CLI:          ``python -m odt.testing.fake_server --port 0 --mode router``
                (prints the bound base URL on its first stdout line)

Behaviour switches (plain attributes; set them on the instance before the
request, or mutate between requests):

- ``delay_s``: sleep before answering every request (timeout tests).
- ``fail_nth``: every Nth request fails with ``fail_status`` (default 500) and
  an error body carrying ``fail_code`` and ``failure_message`` when set. The
  count includes discovery requests, so plan probe + completion calls together.
- ``malformed_body``: answer completions with 200 and an invalid JSON body.
- ``finish_reason``, ``reply_content``, ``thinking_text``, ``thinking_field``,
  ``prompt_tokens``, ``completion_tokens``: the completion payload.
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
- ``requests``: the request log (method, path, headers, body) to assert on.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any, Literal

import uvicorn

Mode = Literal["ollama", "router"]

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

    def __init__(self, mode: Mode = "ollama") -> None:
        if mode not in ("ollama", "router"):
            raise ValueError(f"unknown mode: {mode!r} (expected 'ollama' or 'router')")
        self.mode = mode
        # ollama-mode discovery data
        self.version: str = "0.0.0-fake"
        self.model_tags: list[str] = ["fake-model"]
        self.context_length: int | None = 4096
        # router-mode discovery data: several machines, different models/contexts
        self.backends: list[FakeBackend] = _default_backends()
        # behaviour switches
        self.delay_s: float = 0.0
        self.fail_nth: int | None = None
        self.fail_status: int = 500
        self.fail_code: str | None = None
        self.failure_message: str = "fake failure"
        self.malformed_body: bool = False
        self.honour_schema: bool = False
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
        self._count: int = 0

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
        self.requests.append(LoggedRequest(method=method, path=path, headers=headers, body=body))
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        status, response_headers, response_body = self._respond(method, path, body, headers)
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

    # -- routing -----------------------------------------------------------

    def _respond(
        self, method: str, path: str, body: bytes, headers: dict[str, str]
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        if self._should_fail():
            return _json_response(self.fail_status, self._failure_body())
        if self.mode == "ollama":
            return self._respond_ollama(method, path, body, headers)
        return self._respond_router(method, path, body, headers)

    def _respond_ollama(
        self, method: str, path: str, body: bytes, headers: dict[str, str]
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        if method == "GET" and path == "/api/version":
            return _json_response(200, {"version": self.version})
        if method == "GET" and path == "/api/tags":
            return _json_response(
                200, {"models": [{"name": tag, "model": tag} for tag in self.model_tags]}
            )
        if method == "POST" and path == "/api/show":
            return _json_response(200, self._ollama_show(body))
        if method == "POST" and path == "/v1/chat/completions":
            return self._completion_response(body, headers)
        return _not_found(method, path)

    def _respond_router(
        self, method: str, path: str, body: bytes, headers: dict[str, str]
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        if method == "GET" and path == "/router/status":
            return _json_response(200, self._router_status())
        if method == "POST" and path == "/batch/v1/chat/completions":
            return self._completion_response(body, headers)
        return _not_found(method, path)

    # -- payloads ----------------------------------------------------------

    def _should_fail(self) -> bool:
        return self.fail_nth is not None and self._count % self.fail_nth == 0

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
        return {"model_info": model_info, "capabilities": ["completion"]}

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
        self, body: bytes, request_headers: dict[str, str]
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
        message: dict[str, Any] = {"role": "assistant", "content": self._reply_content(request)}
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

    def _reply_content(self, request: Any) -> str:
        """The answer content: ``reply_content``, or a minimal instance of the
        requested schema when ``honour_schema`` is set."""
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


# -- running for real (loopback only) -------------------------------------------


@contextlib.contextmanager
def serve(server: FakeServer, *, host: str = "127.0.0.1", port: int = 0) -> Iterator[str]:
    """Run ``server`` under uvicorn in a daemon thread; yield its base URL.

    The host defaults to 127.0.0.1 and ``port`` 0 lets the OS pick a free port
    (RULES §5.5: never occupy a taken port). The bound base URL is
    ``http://host:port``.
    """
    config = uvicorn.Config(server, host=host, port=port, log_level="warning")
    uvicorn_server = uvicorn.Server(config)
    thread = threading.Thread(target=uvicorn_server.run, name="odt-fake-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        if uvicorn_server.started and uvicorn_server.servers:
            break
        time.sleep(0.005)
    else:
        uvicorn_server.should_exit = True
        thread.join(timeout=STARTUP_TIMEOUT_S)
        raise RuntimeError("fake server did not start in time")
    try:
        yield f"http://{host}:{_bound_port(uvicorn_server)}"
    finally:
        uvicorn_server.should_exit = True
        thread.join(timeout=STARTUP_TIMEOUT_S)


def _bound_port(uvicorn_server: uvicorn.Server) -> int:
    """The port the uvicorn thread actually bound (0 means OS-assigned)."""
    sockets = uvicorn_server.servers[0].sockets
    if not sockets:
        raise RuntimeError("fake server has no listening socket")
    return int(sockets[0].getsockname()[1])


def main(argv: list[str] | None = None) -> int:
    """CLI entry: ``python -m odt.testing.fake_server --port N --mode MODE``.

    Binds 127.0.0.1 only and prints the base URL on the first stdout line, so a
    test can parse it (``--port 0`` = OS-assigned free port).
    """
    parser = argparse.ArgumentParser(
        prog="python -m odt.testing.fake_server",
        description="Fake Ollama / fleet-router server for tests (DESIGN §8, §9). Loopback only.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="TCP port to bind on 127.0.0.1 (0: the OS picks a free port)",
    )
    parser.add_argument(
        "--mode",
        choices=("ollama", "router"),
        default="ollama",
        help="which contract to emulate",
    )
    args = parser.parse_args(argv)
    server = FakeServer(mode=args.mode)
    with serve(server, port=args.port) as base_url:
        print(base_url, flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
