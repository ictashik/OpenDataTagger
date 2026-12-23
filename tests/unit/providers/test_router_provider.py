"""The router provider against the fake server: DESIGN §9 contract. Synthetic
data only; the fake server is the only "machine".
"""

import asyncio
from typing import Any

import httpx
import pytest

from odt.contracts import CompletionRequest, Outcome, ProviderError, Think
from odt.providers.router import RouterProvider
from odt.testing.fake_server import FakeBackend, FakeServer, serve

BASE_URL = "http://odt-fake"  # synthetic name; ASGITransport never resolves it


def _provider(server: FakeServer) -> RouterProvider:
    return RouterProvider(BASE_URL, transport=httpx.ASGITransport(app=server))


# --- discovery (§9): GET /router/status -------------------------------------


async def test_probe_one_machine_per_backend() -> None:
    server = FakeServer(mode="router")
    server.backends = [
        FakeBackend(
            name="alpha", model="fake-model-a", context=4096, batch_slots=2, version="1-fake"
        ),
        FakeBackend(name="beta", model="fake-model-b", context=8192, batch_slots=1, up=False),
    ]
    provider = _provider(server)

    machines = await provider.probe()

    assert [(m.method, m.path) for m in server.requests] == [("GET", "/router/status")]
    assert [
        (machine.name, machine.healthy, machine.models, machine.slots, machine.context_length)
        for machine in machines
    ] == [
        ("alpha", True, ("fake-model-a",), 2, 4096),
        ("beta", False, ("fake-model-b",), 1, 8192),  # up=false → unhealthy
    ]
    assert machines[0].version == "1-fake"
    assert machines[1].version == "0.0.0-fake"


async def test_probe_of_a_router_without_backends() -> None:
    server = FakeServer(mode="router")
    server.backends = []
    provider = _provider(server)
    assert await provider.probe() == []


# --- completions (§9): batch path, provenance headers --------------------------


async def test_completion_uses_the_batch_path(make_request: Any) -> None:
    server = FakeServer(mode="router")
    provider = _provider(server)

    await provider.complete(make_request())

    assert [(r.method, r.path) for r in server.requests] == [("POST", "/batch/v1/chat/completions")]


async def test_completion_request_body_is_the_wire_format(make_request: Any) -> None:
    server = FakeServer(mode="router")
    provider = _provider(server)

    await provider.complete(make_request(think=Think.LOW))

    body = server.requests[0].json_body()
    assert body["model"] == "fake-model"
    assert body["messages"] == [{"role": "user", "content": "hello"}]
    assert body["max_tokens"] == 1024
    assert body["temperature"] == 0.0
    assert body["stream"] is False
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["reasoning_effort"] == "low"


async def test_served_by_and_model_come_from_the_provenance_headers(make_request: Any) -> None:
    server = FakeServer(mode="router")
    server.force_backend = "gamma"
    server.force_model = "tag-gamma"
    provider = _provider(server)

    result = await provider.complete(make_request())

    assert result.served_by == "gamma"
    assert result.model == "tag-gamma"
    assert result.text == server.reply_content
    assert result.finish_reason == "stop"


async def test_default_provenance_names_the_first_up_backend(make_request: Any) -> None:
    server = FakeServer(mode="router")
    provider = _provider(server)

    result = await provider.complete(make_request())

    assert result.served_by == "alpha"  # first up backend of the defaults
    assert result.model == "fake-model-a"


def test_row_data_does_not_go_through_a_proxy_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Review round 2: a proxy variable in the environment must not route row
    # data through the proxy — the providers set trust_env=False. The provider
    # talks to the real (loopback) server directly; the proxy hears nothing.
    proxy = FakeServer(mode="router")
    with serve(proxy) as proxy_url:
        with serve(FakeServer(mode="router")) as direct_url:
            # the environment's own NO_PROXY must not excuse the loopback host
            monkeypatch.delenv("no_proxy", raising=False)
            monkeypatch.delenv("NO_PROXY", raising=False)
            monkeypatch.setenv("http_proxy", proxy_url)
            monkeypatch.setenv("HTTP_PROXY", proxy_url)
            provider = RouterProvider(direct_url)

            result = asyncio.run(provider.complete(_request()))

    assert result.text == '{"ok": true}'  # the fake server's default answer
    assert proxy.requests == []  # nothing travelled through the proxy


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


# --- provenance is mandatory: an answer of unknown origin is not accepted -------


@pytest.mark.parametrize(
    ("omit_backend", "omit_model"),
    [(True, False), (False, True), (True, True)],
)
async def test_reply_without_provenance_headers_raises_server_error(
    make_request: Any, omit_backend: bool, omit_model: bool
) -> None:
    server = FakeServer(mode="router")
    server.omit_backend_header = omit_backend
    server.omit_model_header = omit_model
    provider = _provider(server)

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(make_request())

    assert excinfo.value.outcome is Outcome.SERVER_ERROR
    message = str(excinfo.value)
    # the error names exactly the headers that were missing
    assert ("X-Router-Backend" in message) is omit_backend
    assert ("X-Router-Model" in message) is omit_model


@pytest.mark.parametrize(
    ("empty_backend", "empty_model"),
    [(True, False), (False, True), (True, True)],
)
async def test_reply_with_an_empty_provenance_header_is_no_provenance(
    make_request: Any, empty_backend: bool, empty_model: bool
) -> None:
    # Review round 2, finding 3: an empty header value is no provenance at
    # all — I3 must not credit the answer to machine ''. Empty is missing.
    server = FakeServer(mode="router")
    server.force_backend = "" if empty_backend else "alpha"
    server.force_model = "" if empty_model else "fake-model-a"
    provider = _provider(server)

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(make_request())

    assert excinfo.value.outcome is Outcome.SERVER_ERROR
    message = str(excinfo.value)
    # the error names exactly the headers that were empty
    assert ("X-Router-Backend" in message) is empty_backend
    assert ("X-Router-Model" in message) is empty_model


@pytest.mark.parametrize(
    "fields",
    [{"model": "big:cloud"}, {"allow_models": ("fake-model", "big:cloud")}],
)
async def test_i4_a_router_is_not_asked_for_a_cloud_tag(
    make_request: Any, monkeypatch: pytest.MonkeyPatch, fields: dict[str, Any]
) -> None:
    monkeypatch.delenv("ODT_ALLOW_CLOUD_MODELS", raising=False)
    server = FakeServer(mode="router")

    with pytest.raises(ProviderError, match="Ollama's cloud"):
        await _provider(server).complete(make_request(**fields))

    assert server.requests == []
