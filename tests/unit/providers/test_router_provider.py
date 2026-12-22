"""The router provider against the fake server: DESIGN §9 contract. Synthetic
data only; the fake server is the only "machine".
"""

from typing import Any

import httpx
import pytest

from odt.contracts import Outcome, ProviderError, Think
from odt.providers.router import RouterProvider
from odt.testing.fake_server import FakeBackend, FakeServer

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
