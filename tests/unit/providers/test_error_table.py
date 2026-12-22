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

Plus the review round-2 transport findings: every httpx failure becomes a
ProviderError (a server that reads then closes — a killed Ollama — raises
RemoteProtocolError; a base URL without a scheme raises UnsupportedProtocol),
and a connect timeout maps to unreachable, with a short connect timeout kept
separate from timeout_s (§10 leaves tries unchanged for unreachable).

The timeout rows run against a real loopback socket (httpx does not enforce
timeouts over ASGITransport); everything else is in process.
"""

import asyncio
import contextlib
import socket
import threading
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from odt.contracts import CompletionRequest, Outcome, ProviderError, Think
from odt.providers._http import client_timeout
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider
from odt.testing.fake_server import FakeServer, LoopbackServer, serve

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


# --- review round 2, finding 1: EVERY httpx failure becomes a ProviderError -----


class _RaisingTransport(httpx.AsyncBaseTransport):
    """A transport that raises one fixed exception: what a killed server, a
    misconfigured URL or a proxy failure looks like from below httpx."""

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raise self._exc

    async def aclose(self) -> None:
        return None


@pytest.mark.parametrize(
    ("exc", "outcome"),
    [
        # finding 2: a connect timeout means the machine was not reached at all
        (httpx.ConnectTimeout("connect timed out"), Outcome.UNREACHABLE),
        # the reply deadline expired: that is a timeout (§8 table)
        (httpx.ReadTimeout("read timed out"), Outcome.TIMEOUT),
        (httpx.WriteTimeout("write timed out"), Outcome.TIMEOUT),
        (httpx.PoolTimeout("pool timed out"), Outcome.TIMEOUT),
        # finding 1: a server that reads the request then closes (a killed
        # Ollama) raises RemoteProtocolError; a disconnect is unreachable
        (httpx.RemoteProtocolError("Server disconnected without sending a response"), Outcome.UNREACHABLE),
        (httpx.LocalProtocolError("bad request line"), Outcome.UNREACHABLE),
        # finding 1: a base URL without http:// raises UnsupportedProtocol
        (httpx.UnsupportedProtocol("Protocol 'odt-fake' is not a real or valid protocol"), Outcome.UNREACHABLE),
        (httpx.ProxyError("proxy refused the connection"), Outcome.UNREACHABLE),
        (httpx.ConnectError("connection refused"), Outcome.UNREACHABLE),
        (httpx.ReadError("socket closed"), Outcome.UNREACHABLE),
    ],
)
async def test_every_httpx_failure_is_a_provider_error(
    kind: str, exc: Exception, outcome: Outcome
) -> None:
    provider = _make_provider(kind, "http://odt-fake", transport=_RaisingTransport(exc))
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is outcome
    assert len(str(excinfo.value)) <= 500


async def test_base_url_without_a_scheme_raises_provider_error(kind: str) -> None:
    # finding 1: a base URL without http:// must not leak a raw httpx error.
    provider = _make_provider(kind, "odt-fake:8080")
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.UNREACHABLE


def test_server_closing_after_the_request_is_unreachable(kind: str) -> None:
    # finding 1, the real failure mode: a killed server reads the request,
    # then closes the connection without answering.
    with _server_closing_without_a_reply() as base_url:
        provider = _make_provider(kind, base_url)
        with pytest.raises(ProviderError) as excinfo:
            asyncio.run(provider.complete(_request()))
        assert excinfo.value.outcome is Outcome.UNREACHABLE


@contextlib.contextmanager
def _server_closing_without_a_reply() -> Iterator[str]:
    """A loopback server that reads one request fully, then closes the
    connection without answering — what a killed Ollama does."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def _serve_one() -> None:
        try:
            conn, _peer = listener.accept()
        except OSError:
            return
        with conn:
            try:
                conn.settimeout(10)
                _drain_request(conn)
            except OSError:
                pass

    thread = threading.Thread(target=_serve_one, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        listener.close()
        thread.join(timeout=5)


def _drain_request(conn: socket.socket) -> None:
    """Read the request fully (headers, then the Content-Length body) so the
    close afterwards is a clean FIN rather than a reset."""
    buf = bytearray()
    while b"\r\n\r\n" not in buf:
        chunk = conn.recv(65536)
        if not chunk:
            return
        buf.extend(chunk)
    head, _, rest = bytes(buf).partition(b"\r\n\r\n")
    content_length = 0
    for line in head.split(b"\r\n"):
        name, sep, value = line.partition(b":")
        if sep and name.strip().lower() == b"content-length":
            content_length = int(value.strip() or b"0")
    body = bytearray(rest)
    while len(body) < content_length:
        chunk = conn.recv(65536)
        if not chunk:
            return
        body.extend(chunk)


# --- review round 2, finding 2: the connect timeout is short and separate --------


def test_connect_timeout_is_separate_from_the_reply_deadline() -> None:
    spec = client_timeout(30.0, 5.0)
    assert spec.connect == 5.0  # short, its own knob
    assert spec.read == 30.0  # timeout_s still governs the reply
    assert spec.write == 30.0
    assert spec.pool == 30.0


@pytest.mark.parametrize("kind", KINDS)
def test_complete_client_uses_the_configured_connect_timeout(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    # finding 2: the provider builds its client with the short connect timeout,
    # separate from the request's timeout_s.
    seen: list[httpx.Timeout] = []
    real_client = httpx.AsyncClient

    def _factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        seen.append(kwargs["timeout"])
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _factory)
    server = _server(kind)
    provider = _make_provider(
        kind, "http://odt-fake", transport=_transport(server), connect_timeout_s=2.5
    )
    asyncio.run(provider.complete(_request(timeout_s=30.0)))
    assert seen, "no client was built"
    assert seen[0].connect == 2.5
    assert seen[0].read == 30.0


@pytest.mark.parametrize("kind", KINDS)
def test_probe_client_uses_the_configured_connect_timeout(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    seen: list[httpx.Timeout] = []
    real_client = httpx.AsyncClient

    def _factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        seen.append(kwargs["timeout"])
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", _factory)
    server = _server(kind)
    provider = _make_provider(
        kind,
        "http://odt-fake",
        transport=_transport(server),
        probe_timeout_s=7.0,
        connect_timeout_s=2.5,
    )
    asyncio.run(provider.probe())
    assert seen, "no client was built"
    assert seen[0].connect == 2.5
    assert seen[0].read == 7.0


# --- nothing escapes as a raw exception, whatever is wrong ----------------------


async def test_a_port_that_cannot_exist_is_unreachable(kind: str) -> None:
    # A typo in a host URL: the socket layer raises an ExceptionGroup here.
    provider = _make_provider(kind, "http://127.0.0.1:99999")
    for call in (provider.complete(_request()), provider.probe()):
        with pytest.raises(ProviderError) as excinfo:
            await call
        assert excinfo.value.outcome is Outcome.UNREACHABLE


@pytest.mark.parametrize(
    "overrides",
    [
        {"messages": ({"role": "user", "content": "half a pair \ud800"},)},
        {"temperature": float("nan")},
        {"schema": {"type": "object", "default": object()}},
    ],
    ids=["unpaired-surrogate", "nan", "not-json"],
)
async def test_a_request_that_cannot_be_encoded_is_bad_request(
    kind: str, overrides: dict[str, Any]
) -> None:
    server = _server(kind)
    provider = _make_provider(kind, "http://odt-fake", transport=_transport(server))
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request(**overrides))
    assert excinfo.value.outcome is Outcome.BAD_REQUEST
    assert server.requests == []


async def test_an_undecodable_reply_is_server_error(kind: str) -> None:
    # The machine answered: unreachable would leave tries unchanged for ever.
    provider = _make_provider(
        kind, "http://odt-fake", transport=_RaisingTransport(httpx.DecodingError("bad gzip"))
    )
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.SERVER_ERROR


@pytest.mark.parametrize("status", [200, 503])
async def test_an_absurdly_nested_reply_is_server_error(kind: str, status: int) -> None:
    body = b"[" * 200_000
    provider = _make_provider(
        kind,
        "http://odt-fake",
        transport=httpx.MockTransport(lambda request: httpx.Response(status, content=body)),
    )
    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(_request())
    assert excinfo.value.outcome is Outcome.SERVER_ERROR


async def test_cancelling_a_request_is_not_turned_into_a_provider_error(kind: str) -> None:
    # A stopped run cancels work in flight (§6); that must stay a cancellation,
    # not become an outcome that is recorded against the cell.
    server = _server(kind)
    server.completion_delay_s = 30.0
    with LoopbackServer(server) as running:
        task = asyncio.create_task(_make_provider(kind, running.base_url).complete(_request()))
        while not server.requests:
            await asyncio.sleep(0.005)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        running.kill()  # do not wait out the delay
