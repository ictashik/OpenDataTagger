"""The fake server itself: its switches, its request log, its CLI entry point.

Everything here is synthetic and loopback-only (RULES §5.4, §5.5): in-process
via ASGITransport, and one subprocess test that boots the __main__ entry on an
OS-assigned port.
"""

import asyncio
import json
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import pytest

from odt.contracts import CompletionRequest, Outcome, ProviderError, Think
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider
from odt.testing.fake_server import (
    FakeServer,
    LoggedRequest,
    LoopbackServer,
    read_request_log,
    serve,
)


def _client(server: FakeServer) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://odt-fake")


def _request(**overrides: Any) -> CompletionRequest:
    fields: dict[str, Any] = {
        "model": "fake-model",
        "messages": ({"role": "user", "content": "hello"},),
        "schema": {"type": "object"},
        "think": Think.OFF,
        "max_tokens": 1024,
        "temperature": 0.0,
        "timeout_s": 5.0,
    }
    fields.update(overrides)
    return CompletionRequest(**fields)


# --- mode validation ---------------------------------------------------------


def test_unknown_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown mode"):
        FakeServer(mode="mystery")


# --- the request log ---------------------------------------------------------


async def test_request_log_records_method_path_headers_and_body() -> None:
    server = FakeServer(mode="router")
    provider = RouterProvider("http://odt-fake", transport=httpx.ASGITransport(app=server))
    request = CompletionRequest(
        model="fake-model",
        messages=({"role": "user", "content": "hello"},),
        schema={"type": "object"},
        think=Think.OFF,
        max_tokens=1024,
        temperature=0.0,
        timeout_s=5.0,
        allow_machines=("alpha",),
    )
    await provider.complete(request)

    assert len(server.requests) == 1
    logged: LoggedRequest = server.requests[0]
    assert logged.method == "POST"
    assert logged.path == "/batch/v1/chat/completions"
    assert logged.headers["x-fleet-allow"] == "alpha"
    assert logged.json_body()["model"] == "fake-model"


# --- fail every Nth request --------------------------------------------------


async def test_fail_every_nth_request() -> None:
    server = FakeServer(mode="ollama")
    server.fail_nth = 2
    server.fail_status = 500
    provider = OllamaProvider(
        "http://odt-fake", host_name="gpu-one", transport=httpx.ASGITransport(app=server)
    )

    outcomes = []
    for _ in range(4):
        try:
            await provider.complete(_request())
            outcomes.append("ok")
        except ProviderError as exc:
            outcomes.append(exc.outcome.value)
    # requests 2 and 4 fail; 1 and 3 succeed
    assert outcomes == ["ok", Outcome.SERVER_ERROR.value, "ok", Outcome.SERVER_ERROR.value]


async def test_fail_code_lands_in_the_error_body() -> None:
    server = FakeServer(mode="router")
    server.fail_nth = 1
    server.fail_status = 503
    server.fail_code = "no_capacity"
    async with _client(server) as client:
        response = await client.post("/batch/v1/chat/completions", json={})
    assert response.status_code == 503
    assert response.json() == {"error": {"code": "no_capacity", "message": "fake failure"}}


# --- discovery endpoints -----------------------------------------------------


async def test_ollama_discovery_endpoints() -> None:
    server = FakeServer(mode="ollama")
    server.version = "9.9.9-fake"
    server.model_tags = ["tag-a"]
    async with _client(server) as client:
        assert (await client.get("/api/version")).json() == {"version": "9.9.9-fake"}
        assert (await client.get("/api/tags")).json() == {
            "models": [{"name": "tag-a", "model": "tag-a"}]
        }
        show = (await client.post("/api/show", json={"model": "tag-a"})).json()
        assert show["model_info"] == {"tag-a.context_length": 4096}


async def test_router_status_lists_the_backends() -> None:
    server = FakeServer(mode="router")
    async with _client(server) as client:
        status = (await client.get("/router/status")).json()
    assert set(status["backends"]) == {"alpha", "beta"}
    assert status["backends"]["alpha"]["model"] == "fake-model-a"
    assert status["backends"]["beta"]["context"] == 8192


async def test_unknown_path_is_404() -> None:
    server = FakeServer(mode="router")
    async with _client(server) as client:
        response = await client.get("/v1/chat/completions")  # the interactive path: never served
    assert response.status_code == 404


# --- the fake router honours the fleet restriction headers (review round 2) -----


async def test_fake_router_answers_only_from_an_allowed_backend(make_request: Any) -> None:
    # Review round 2: the fake router ignored X-Fleet-Allow — allow only beta
    # and it answered from alpha. T15's tests need it to honour both headers.
    server = FakeServer(mode="router")
    provider = RouterProvider("http://odt-fake", transport=httpx.ASGITransport(app=server))

    result = await provider.complete(make_request(allow_machines=("beta",)))

    assert result.served_by == "beta"


async def test_fake_router_honours_x_fleet_models(make_request: Any) -> None:
    server = FakeServer(mode="router")
    provider = RouterProvider("http://odt-fake", transport=httpx.ASGITransport(app=server))

    # only the model fake-model-b is allowed, and only beta runs it
    result = await provider.complete(make_request(allow_models=("fake-model-b",)))

    assert result.served_by == "beta"
    assert result.model == "fake-model-b"


async def test_fake_router_no_eligible_backend_when_nothing_matches(make_request: Any) -> None:
    server = FakeServer(mode="router")
    provider = RouterProvider("http://odt-fake", transport=httpx.ASGITransport(app=server))

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(make_request(allow_machines=("ghost",)))

    assert excinfo.value.outcome is Outcome.NO_ELIGIBLE_MACHINE


async def test_fake_router_no_eligible_backend_when_the_lists_contradict(
    make_request: Any,
) -> None:
    # alpha is allowed but fake-model-b is the only allowed model: nothing
    # matches both, and the router must say so (§9: no_eligible_backend).
    server = FakeServer(mode="router")
    provider = RouterProvider("http://odt-fake", transport=httpx.ASGITransport(app=server))

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(
            make_request(allow_machines=("alpha",), allow_models=("fake-model-b",))
        )

    assert excinfo.value.outcome is Outcome.NO_ELIGIBLE_MACHINE


async def test_fake_router_treats_an_empty_allow_header_as_missing() -> None:
    # Empty is missing (review round 2, finding 3's rule): an empty
    # X-Fleet-Allow restricts nothing, so any up backend may answer.
    server = FakeServer(mode="router")
    async with _client(server) as client:
        response = await client.post(
            "/batch/v1/chat/completions",
            json={"model": "fake-model"},
            headers={"X-Fleet-Allow": ""},
        )
    assert response.status_code == 200


# --- honour_schema: answer according to the requested schema --------------------


async def test_honour_schema_answers_a_reply_matching_the_schema() -> None:
    server = FakeServer(mode="ollama")
    server.honour_schema = True
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "answer": {"type": "string", "enum": ["yes", "no"]},
            "count": {"type": "number", "minimum": 3},
            "flag": {"type": "boolean"},
        },
        "required": ["answer", "count", "flag"],
        "additionalProperties": False,
    }
    provider = OllamaProvider(
        "http://odt-fake", host_name="gpu-one", transport=httpx.ASGITransport(app=server)
    )

    result = await provider.complete(_request(schema=schema))

    instance = json.loads(result.text)
    jsonschema.validate(instance=instance, schema=schema)  # raises when wrong
    assert instance["answer"] == "yes"  # the first enum value
    assert instance["count"] == 3  # the schema's minimum


async def test_honour_schema_handles_nested_object_and_array_shapes() -> None:
    server = FakeServer(mode="router")
    server.honour_schema = True
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "answer": {
                "type": "object",
                "properties": {"inner": {"type": "string"}},
                "required": ["inner"],
                "additionalProperties": False,
            },
            "list": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["answer"],
        "additionalProperties": False,
    }
    provider = RouterProvider("http://odt-fake", transport=httpx.ASGITransport(app=server))

    result = await provider.complete(_request(schema=schema))

    instance = json.loads(result.text)
    jsonschema.validate(instance=instance, schema=schema)  # raises when wrong
    assert instance["answer"]["inner"] == ""  # a string, per the schema


# --- the serve() helper and the __main__ entry point -----------------------------


def test_serve_binds_an_os_assigned_loopback_port() -> None:
    server = FakeServer(mode="ollama")
    with serve(server) as base_url:
        assert base_url.startswith("http://127.0.0.1:")
        response = httpx.get(f"{base_url}/api/version")
        assert response.status_code == 200


@pytest.mark.parametrize(
    ("mode", "path"),
    [("ollama", "/api/version"), ("router", "/router/status")],
)
def test_main_entry_accepts_port_and_mode(mode: str, path: str) -> None:
    process = subprocess.Popen(
        [sys.executable, "-m", "odt.testing.fake_server", "--port", "0", "--mode", mode],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout is not None
        base_url = process.stdout.readline().strip()
        assert base_url.startswith("http://127.0.0.1:"), f"unexpected stdout: {base_url!r}"
        response = httpx.get(f"{base_url}{path}")
        assert response.status_code == 200
    finally:
        process.terminate()
        process.wait(timeout=10)


# --- helpers for the tests below ----------------------------------------------


def _wait_until(condition: Callable[[], object], timeout_s: float = 10.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < deadline, "timed out waiting"
        time.sleep(0.005)


def _outcome(base_url: str, **overrides: Any) -> str:
    """One completion on an ollama host: "ok", or the outcome it failed with."""
    provider = OllamaProvider(base_url, host_name="gpu-one")
    try:
        asyncio.run(provider.complete(_request(**overrides)))
    except ProviderError as exc:
        return exc.outcome.value
    return "ok"


def _in_flight(base_url: str, **overrides: Any) -> tuple[threading.Thread, list[str]]:
    seen: list[str] = []
    thread = threading.Thread(
        target=lambda: seen.append(_outcome(base_url, **overrides)), daemon=True
    )
    thread.start()
    return thread, seen


@contextmanager
def _cli(*args: str) -> Iterator[tuple["subprocess.Popen[str]", str]]:
    """The fake server as its own process: (process, base URL)."""
    process = subprocess.Popen(
        [sys.executable, "-m", "odt.testing.fake_server", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    try:
        assert process.stdout is not None
        base_url = process.stdout.readline().strip()
        assert base_url.startswith("http://127.0.0.1:"), f"unexpected stdout: {base_url!r}"
        yield process, base_url
    finally:
        process.kill()
        process.wait(timeout=10)
        if process.stdout is not None:
            process.stdout.close()


# --- kill and restart ----------------------------------------------------------


def test_kill_drops_the_request_in_flight_and_start_brings_the_machine_back() -> None:
    server = FakeServer(mode="ollama")
    server.completion_delay_s = 30.0
    with LoopbackServer(server) as running:
        base_url = running.base_url
        thread, seen = _in_flight(base_url, timeout_s=20.0)
        _wait_until(lambda: server.requests)

        running.kill()
        thread.join(timeout=10)

        assert seen == ["unreachable"]  # not "ok" and not "server_error"
        assert _outcome(base_url) == "unreachable"  # nothing listens meanwhile

        server.completion_delay_s = 0.0
        assert running.start() == base_url  # the same port again
        assert _outcome(base_url) == "ok"

    assert [entry.status for entry in server.requests] == [None, 200]


def test_stop_answers_the_request_in_flight() -> None:
    server = FakeServer(mode="ollama")
    server.completion_delay_s = 0.3
    with LoopbackServer(server) as running:
        thread, seen = _in_flight(running.base_url)
        _wait_until(lambda: server.requests)
    thread.join(timeout=10)
    assert seen == ["ok"]


def test_starting_on_a_taken_port_fails_at_once() -> None:
    with LoopbackServer(FakeServer()) as running:
        with pytest.raises(RuntimeError, match="already running"):
            running.start()
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="did not start"):
            LoopbackServer(FakeServer(), port=running.port).start()
        assert time.monotonic() - started < 5


def test_a_killed_process_keeps_its_log_and_returns_on_the_same_port(tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    with _cli("--log-file", str(log), "--delay", "30") as (process, base_url):
        thread, seen = _in_flight(base_url, timeout_s=20.0)
        _wait_until(lambda: log.exists() and read_request_log(log))
        process.kill()
        thread.join(timeout=10)
    assert seen == ["unreachable"]

    port = base_url.rsplit(":", 1)[1]
    with _cli("--log-file", str(log), "--port", port) as (_, again):
        assert again == base_url
        assert _outcome(again) == "ok"

    entries = read_request_log(log)
    assert [(entry.path, entry.status) for entry in entries] == [
        ("/v1/chat/completions", None),
        ("/v1/chat/completions", 200),
    ]
    assert entries[0].json_body()["messages"] == [{"role": "user", "content": "hello"}]


# --- the request log -----------------------------------------------------------


async def test_the_log_file_holds_what_the_memory_log_holds(tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    server = FakeServer(mode="router", log_path=log)
    provider = RouterProvider("http://odt-fake", transport=httpx.ASGITransport(app=server))

    await provider.probe()
    await provider.complete(_request(allow_machines=("beta",)))

    assert read_request_log(log) == server.requests
    assert [entry.status for entry in server.requests] == [200, 200]
    assert server.requests[1].headers["x-fleet-allow"] == "beta"
    assert server.requests[0].received_at <= server.requests[1].received_at


async def test_a_line_cut_short_by_a_kill_is_ignored(tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    server = FakeServer(log_path=log)
    async with _client(server) as client:
        await client.get("/api/version")
    with log.open("a", encoding="utf-8") as handle:
        handle.write('{"event": "requ')

    assert read_request_log(log) == server.requests

    # the server that comes back appends after it, not onto it
    again = FakeServer(log_path=log)
    async with _client(again) as client:
        await client.get("/api/tags")

    assert read_request_log(log) == server.requests + again.requests


# --- switches that leave the health probe alone ---------------------------------


async def test_fail_completions_only_leaves_discovery_working() -> None:
    server = FakeServer(mode="ollama")
    server.fail_nth = 1
    server.fail_status = 400
    server.fail_completions_only = True
    provider = OllamaProvider(
        "http://odt-fake", host_name="gpu-one", transport=httpx.ASGITransport(app=server)
    )

    for _ in range(3):
        assert (await provider.probe())[0].models == ("fake-model",)
        with pytest.raises(ProviderError) as excinfo:
            await provider.complete(_request())
        assert excinfo.value.outcome is Outcome.BAD_REQUEST


def test_completion_delay_does_not_slow_the_probe() -> None:
    server = FakeServer(mode="ollama")
    server.completion_delay_s = 1.0
    with serve(server) as base_url:
        provider = OllamaProvider(base_url, host_name="gpu-one", probe_timeout_s=0.5)
        assert asyncio.run(provider.probe())[0].healthy
        assert _outcome(base_url, timeout_s=0.05) == "timeout"


async def test_every_nth_completion_is_not_json() -> None:
    server = FakeServer(mode="ollama")
    server.invalid_nth = 2
    provider = OllamaProvider(
        "http://odt-fake", host_name="gpu-one", transport=httpx.ASGITransport(app=server)
    )

    texts = []
    for _ in range(4):
        await provider.probe()  # discovery is not counted
        texts.append((await provider.complete(_request())).text)

    assert texts == [server.reply_content, "not json", server.reply_content, "not json"]


# --- the command line can switch everything a separate process needs -------------


def test_cli_router_with_its_own_machines() -> None:
    with _cli(
        "--mode",
        "router",
        "--honour-schema",
        "--model",
        "tag:1",
        "--context",
        "2048",
        "--backend",
        "name=one,slots=3",
        "--backend",
        "name=two,model=other:2,context=512",
    ) as (_, base_url):
        provider = RouterProvider(base_url)
        machines = asyncio.run(provider.probe())
        result = asyncio.run(
            provider.complete(
                _request(
                    schema={
                        "type": "object",
                        "properties": {"answer": {"type": "string", "enum": ["yes", "no"]}},
                    },
                    allow_machines=("two",),
                )
            )
        )

    assert [(m.name, m.models, m.slots, m.context_length) for m in machines] == [
        ("one", ("tag:1",), 3, 2048),
        ("two", ("other:2",), 1, 512),
    ]
    assert (result.served_by, result.model) == ("two", "other:2")
    assert json.loads(result.text) == {"answer": "yes"}


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["--fail-nth", "1", "--fail-status", "503", "--fail-code", "no_capacity"], "no_capacity"),
        (["--fail-nth", "1", "--fail-status", "400"], "bad_request"),
    ],
)
def test_cli_failures_apply_to_completions_only(args: list[str], expected: str) -> None:
    with _cli(*args) as (_, base_url):
        asyncio.run(OllamaProvider(base_url, host_name="gpu-one").probe())  # unaffected
        assert _outcome(base_url) == expected


def test_cli_payload_switches() -> None:
    with _cli(
        "--invalid-nth", "1", "--finish-reason", "length", "--model", "a", "--model", "b"
    ) as (
        _,
        base_url,
    ):
        provider = OllamaProvider(base_url, host_name="gpu-one")
        assert asyncio.run(provider.probe())[0].models == ("a", "b")
        result = asyncio.run(provider.complete(_request()))
    assert (result.text, result.finish_reason) == ("not json", "length")


def test_cli_can_leave_out_the_provenance_headers() -> None:
    with _cli("--mode", "router", "--omit-provenance") as (_, base_url):
        with pytest.raises(ProviderError, match="X-Router-Backend, X-Router-Model"):
            asyncio.run(RouterProvider(base_url).complete(_request()))


@pytest.mark.parametrize(
    "args",
    [
        ["--backend", "model=a"],
        ["--backend", "name=a,colour=red"],
        ["--fail-nth", "0"],
        ["--mode", "router", "--model", "a", "--model", "b"],
    ],
)
def test_cli_refuses_arguments_it_cannot_honour(args: list[str]) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "odt.testing.fake_server", *args],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert done.returncode == 2
    assert done.stdout == ""
