"""The fake server itself: its switches, its request log, its CLI entry point.

Everything here is synthetic and loopback-only (RULES §5.4, §5.5): in-process
via ASGITransport, and one subprocess test that boots the __main__ entry on an
OS-assigned port.
"""

import json
import subprocess
import sys
from typing import Any

import httpx
import jsonschema
import pytest

from odt.contracts import CompletionRequest, Outcome, ProviderError, Think
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider
from odt.testing.fake_server import FakeServer, LoggedRequest, serve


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
