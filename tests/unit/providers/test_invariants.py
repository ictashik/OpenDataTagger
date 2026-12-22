"""Invariant tests: I4 (a row's data is only sent to machines its project
allows) and I8 (through a shared router, batch work only ever uses the batch
path). Invariant tests are named test_iN_… (docs/v2/DESIGN.md §2).
"""

from typing import Any

import httpx
import pytest

from odt.contracts import Outcome, ProviderError
from odt.providers.ollama import OllamaProvider
from odt.providers.router import DisallowedBackendError, RouterProvider
from odt.testing.fake_server import FakeServer

BASE_URL = "http://odt-fake"  # synthetic name; ASGITransport never resolves it


def _router(server: FakeServer) -> RouterProvider:
    return RouterProvider(BASE_URL, transport=httpx.ASGITransport(app=server))


def _ollama(server: FakeServer) -> OllamaProvider:
    return OllamaProvider(BASE_URL, host_name="gpu-one", transport=httpx.ASGITransport(app=server))


# --- I4: the allow headers travel with the request; a disallowed reply raises ---


async def test_i4_router_provider_sends_the_allow_headers(make_request: Any) -> None:
    server = FakeServer(mode="router")
    provider = _router(server)

    await provider.complete(
        make_request(
            allow_machines=("alpha", "beta"), allow_models=("fake-model-a", "fake-model-b")
        )
    )

    headers = server.requests[0].headers
    assert headers["x-fleet-allow"] == "alpha,beta"
    assert headers["x-fleet-models"] == "fake-model-a,fake-model-b"


async def test_i4_router_provider_sends_no_allow_headers_without_a_list(make_request: Any) -> None:
    server = FakeServer(mode="router")
    provider = _router(server)

    await provider.complete(make_request())  # allow_machines / allow_models are None

    headers = server.requests[0].headers
    assert "x-fleet-allow" not in headers
    assert "x-fleet-models" not in headers


async def test_i4_ollama_provider_sends_no_fleet_headers(make_request: Any) -> None:
    # An ollama host is one machine the project already chose; there is nothing
    # to restrict at the door, so no fleet headers travel with the request.
    server = FakeServer(mode="ollama")
    provider = _ollama(server)

    await provider.complete(make_request())

    headers = server.requests[0].headers
    assert "x-fleet-allow" not in headers
    assert "x-fleet-models" not in headers


async def test_i4_reply_naming_a_disallowed_machine_raises(make_request: Any) -> None:
    server = FakeServer(mode="router")
    server.force_backend = "ghost"  # the door answers with a machine nobody allowed
    provider = _router(server)

    with pytest.raises(DisallowedBackendError) as excinfo:
        await provider.complete(make_request(allow_machines=("alpha", "beta")))

    assert excinfo.value.backend == "ghost"
    assert excinfo.value.allowed == ("alpha", "beta")
    # it is still a ProviderError, so generic handlers catch it
    assert isinstance(excinfo.value, Exception)
    assert excinfo.value.outcome is Outcome.SERVER_ERROR


async def test_i4_reply_naming_an_allowed_machine_is_accepted(make_request: Any) -> None:
    server = FakeServer(mode="router")
    server.force_backend = "beta"
    provider = _router(server)

    result = await provider.complete(make_request(allow_machines=("alpha", "beta")))

    assert result.served_by == "beta"


async def test_i4_reply_without_an_allow_list_is_not_machine_checked(make_request: Any) -> None:
    # No X-Fleet-Allow on the request means the project placed no machine
    # restriction; the provider must not invent one.
    server = FakeServer(mode="router")
    server.force_backend = "ghost"
    provider = _router(server)

    result = await provider.complete(make_request(allow_machines=None))

    assert result.served_by == "ghost"


async def test_i4_empty_allow_list_is_refused_before_sending(make_request: Any) -> None:
    # Review round 2, finding 4 (I4): allow_machines=() means no machine is
    # allowed. Row data must not travel at all — not with an empty
    # X-Fleet-Allow for the fleet to reject only afterwards.
    server = FakeServer(mode="router")
    provider = _router(server)

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(make_request(allow_machines=()))

    assert excinfo.value.outcome is Outcome.NO_ELIGIBLE_MACHINE
    assert server.requests == []  # refused before anything was sent


async def test_i4_empty_allow_models_is_refused_before_sending(make_request: Any) -> None:
    # The same refusal for the model list: allow_models=() allows no model to
    # answer, so no row data is sent.
    server = FakeServer(mode="router")
    provider = _router(server)

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(make_request(allow_models=()))

    assert excinfo.value.outcome is Outcome.NO_ELIGIBLE_MACHINE
    assert server.requests == []  # refused before anything was sent


# --- I8: a router host is only ever called on /batch/v1/… -----------------------


async def test_i8_router_host_is_only_ever_called_on_the_batch_path(make_request: Any) -> None:
    server = FakeServer(mode="router")
    provider = _router(server)

    await provider.probe()
    await provider.complete(make_request())
    await provider.complete(make_request())

    routes = {(r.method, r.path) for r in server.requests}
    # discovery is the documented status GET; all work is on the batch path
    assert routes == {
        ("GET", "/router/status"),
        ("POST", "/batch/v1/chat/completions"),
    }
    assert not any(r.path.startswith("/v1/") for r in server.requests)


async def test_i8_an_ollama_host_uses_the_plain_v1_path(make_request: Any) -> None:
    # The contrast that keeps the I8 test honest: an ollama host (not behind a
    # shared router) is called on /v1/chat/completions.
    server = FakeServer(mode="ollama")
    provider = _ollama(server)

    await provider.complete(make_request())

    assert [(r.method, r.path) for r in server.requests] == [("POST", "/v1/chat/completions")]
