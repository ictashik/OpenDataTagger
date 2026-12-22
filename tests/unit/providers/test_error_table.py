"""One test per row of the DESIGN §8 error table, for both providers:

| failure                       | outcome             |
|-------------------------------|---------------------|
| connection refused/reset/DNS   | unreachable         |
| no reply within timeout_s      | timeout             |
| HTTP 503 code no_capacity     | no_capacity         |
| HTTP 503 code no_eligible_*   | no_eligible_machine |
| other 4xx                     | bad_request         |
| other 5xx                     | server_error        |
| finish_reason "length"         | passed through      |
| long error message             | truncated to 500    |

The timeout rows run against a real loopback socket (httpx does not enforce
timeouts over ASGITransport); everything else is in process.
"""

import asyncio
import socket
from typing import Any

import httpx
import pytest

from odt.contracts import CompletionRequest, Outcome, ProviderError, Think
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider
from odt.testing.fake_server import FakeServer, serve

KINDS = ("ollama", "router")


def _make_provider(kind: str, base_url: str, **kwargs: Any):
    """Build the provider under test for a kind; in-process unless told otherwise."""
    transport = kwargs.pop("transport", None)
    if kind == "ollama":
        return OllamaProvider(base_url, host_name="gpu-one", transport=transport, **kwargs)
    return RouterProvider(base_url, transport=transport, **kwargs)


def _server(kind: str) -> FakeServer:
    return FakeServer(mode="ollama" if kind == "ollama" else "router")


@pytest.fixture(params=KINDS)
def kind(request: pytest.FixtureRequest) -> str:
    return str(request.param)


def _closed_loopback_port() -> int:
    """A loopback port the OS just handed back: connecting to it is refused."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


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


def _transport(server: FakeServer) -> httpx.ASGITransport:
    return httpx.ASGITransport(app=server)


# --- row: connection refused / reset / DNS failure → unreachable --------------


async def test_error_table_unreachable(kind: str) -> None:
    provider = _make_provider(kind, f"http://127.0.0.1:{_closed_loopback_port()}")
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.UNREACHABLE
    assert len(str(excinfo.value)) <= 500


# --- rows: no reply within timeout_s → timeout --------------------------------
# These need a real socket: httpx 0.29 does not enforce timeouts over ASGITransport.


def test_error_table_timeout(kind: str) -> None:
    server = _server(kind)
    server.delay_s = 0.5
    with serve(server) as base_url:
        provider = _make_provider(kind, base_url)
        with pytest.raises(ProviderError) as excinfo:
            asyncio.run(provider.complete(_request(timeout_s=0.05)))
        assert excinfo.value.outcome is Outcome.TIMEOUT


def test_error_table_timeout_probe(kind: str) -> None:
    server = _server(kind)
    server.delay_s = 0.5
    with serve(server) as base_url:
        provider = _make_provider(kind, base_url, probe_timeout_s=0.05)
        with pytest.raises(ProviderError) as excinfo:
            asyncio.run(provider.probe())
        assert excinfo.value.outcome is Outcome.TIMEOUT


# --- rows: HTTP 503 with a §9 code → that outcome ------------------------------


@pytest.mark.parametrize(
    ("code", "outcome"),
    [("no_capacity", Outcome.NO_CAPACITY), ("no_eligible_backend", Outcome.NO_ELIGIBLE_MACHINE)],
)
async def test_error_table_503_with_code(kind: str, code: str, outcome: Outcome) -> None:
    server = _server(kind)
    server.fail_nth = 1
    server.fail_status = 503
    server.fail_code = code
    provider = _make_provider(kind, "http://odt-fake", transport=_transport(server))
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is outcome


async def test_error_table_503_without_a_known_code_is_server_error(kind: str) -> None:
    server = _server(kind)
    server.fail_nth = 1
    server.fail_status = 503
    server.fail_code = "some_other_code"
    provider = _make_provider(kind, "http://odt-fake", transport=_transport(server))
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.SERVER_ERROR


# --- row: other 4xx → bad_request --------------------------------------------


async def test_error_table_bad_request(kind: str) -> None:
    server = _server(kind)
    server.fail_nth = 1
    server.fail_status = 400
    provider = _make_provider(kind, "http://odt-fake", transport=_transport(server))
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.BAD_REQUEST


# --- row: other 5xx → server_error -------------------------------------------


async def test_error_table_server_error(kind: str) -> None:
    server = _server(kind)
    server.fail_nth = 1
    server.fail_status = 500
    provider = _make_provider(kind, "http://odt-fake", transport=_transport(server))
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.SERVER_ERROR


async def test_error_table_malformed_200_body_is_server_error(kind: str) -> None:
    server = _server(kind)
    server.malformed_body = True
    provider = _make_provider(kind, "http://odt-fake", transport=_transport(server))
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.SERVER_ERROR


# --- row: finish_reason "length" is passed through, never hidden ----------------


async def test_error_table_finish_reason_length(kind: str) -> None:
    server = _server(kind)
    server.finish_reason = "length"
    provider = _make_provider(kind, "http://odt-fake", transport=_transport(server))
    result = await provider.complete(_request())
    assert result.finish_reason == "length"


# --- row: the message is kept, truncated to 500 characters ----------------------


async def test_error_table_message_truncated_to_500(kind: str) -> None:
    server = _server(kind)
    server.fail_nth = 1
    server.fail_status = 422
    server.failure_message = "M" * 5000
    provider = _make_provider(kind, "http://odt-fake", transport=_transport(server))
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.BAD_REQUEST
    assert len(str(excinfo.value)) <= 500
    assert "M" * 400 in str(excinfo.value)  # the message is kept, not dropped
