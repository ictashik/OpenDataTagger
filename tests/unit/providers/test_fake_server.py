"""The fake server itself: its switches, its request log, its CLI entry point.

Everything here is synthetic and loopback-only (RULES §5.4, §5.5): in-process
via ASGITransport, and one subprocess test that boots the __main__ entry on an
OS-assigned port.
"""

import subprocess
import sys

import httpx
import pytest

from odt.contracts import CompletionRequest, Outcome, ProviderError, Think
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider
from odt.testing.fake_server import FakeServer, LoggedRequest, serve


def _client(server: FakeServer) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://odt-fake")


def _request() -> CompletionRequest:
    return CompletionRequest(
        model="fake-model",
        messages=({"role": "user", "content": "hello"},),
        schema={"type": "object"},
        think=Think.OFF,
        max_tokens=1024,
        temperature=0.0,
        timeout_s=5.0,
    )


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
