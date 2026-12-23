"""The ollama provider against the fake server: DESIGN §8 wire format and
discovery. Synthetic data only; the fake server is the only "machine".
"""

import asyncio
import socket
from typing import Any

import httpx
import pytest

from odt.contracts import MachineInfo, Outcome, ProviderError, Think
from odt.providers.ollama import OllamaProvider
from odt.testing.fake_server import FakeServer, serve

BASE_URL = "http://odt-fake"  # synthetic name; ASGITransport never resolves it


def _provider(
    server: FakeServer, *, host_name: str = "gpu-one", max_concurrency: int = 1
) -> OllamaProvider:
    return OllamaProvider(
        BASE_URL,
        host_name=host_name,
        max_concurrency=max_concurrency,
        transport=httpx.ASGITransport(app=server),
    )


# --- discovery (§8): /api/version, /api/tags, /api/show ----------------------


async def test_probe_one_machine_named_after_the_host(make_request: Any) -> None:
    server = FakeServer(mode="ollama")
    server.version = "9.9.9-fake"
    server.model_tags = ["tag-a", "tag-b"]
    server.context_length = 4096
    provider = _provider(server, host_name="gpu-one", max_concurrency=3)

    machines = await provider.probe()

    assert machines == [
        MachineInfo(
            name="gpu-one",
            healthy=True,
            models=("tag-a", "tag-b"),
            slots=3,  # from the host's max_concurrency, not from Ollama (§8)
            context_length=4096,
            version="9.9.9-fake",
        )
    ]
    # discovery walked exactly the documented endpoints
    assert [(r.method, r.path) for r in server.requests] == [
        ("GET", "/api/version"),
        ("GET", "/api/tags"),
        ("POST", "/api/show"),
        ("POST", "/api/show"),
    ]
    assert server.requests[2].json_body() == {"model": "tag-a"}
    assert server.requests[3].json_body() == {"model": "tag-b"}


async def test_probe_default_slots_is_one() -> None:
    server = FakeServer(mode="ollama")
    provider = _provider(server)  # max_concurrency defaults to 1
    machines = await provider.probe()
    assert machines[0].slots == 1


async def test_probe_without_models_has_no_context_length() -> None:
    server = FakeServer(mode="ollama")
    server.model_tags = []
    server.context_length = None
    provider = _provider(server)
    machines = await provider.probe()
    assert machines[0].models == ()
    assert machines[0].context_length is None
    assert machines[0].version == "0.0.0-fake"


async def test_probe_raises_unreachable_when_the_server_is_down() -> None:
    port = _closed_loopback_port()
    provider = OllamaProvider(f"http://127.0.0.1:{port}", host_name="gpu-one")
    # default transport: nothing listens on that port → connection refused
    with pytest.raises(ProviderError) as excinfo:
        await provider.probe()
    assert excinfo.value.outcome is Outcome.UNREACHABLE


def _closed_loopback_port() -> int:
    """A loopback port the OS just handed back: connecting to it is refused."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_probe_survives_one_model_failing_api_show() -> None:
    # Review round 2: one model failing /api/show must not fail the whole
    # probe. fail_nth=3 fails the third request — the first /api/show (the
    # version and tags discovery requests come first).
    server = FakeServer(mode="ollama")
    server.model_tags = ["tag-a", "tag-b"]
    server.fail_nth = 3
    server.fail_status = 500
    provider = _provider(server)

    machines = asyncio.run(provider.probe())  # must not raise

    assert machines[0].models == ("tag-a", "tag-b")  # the tag survives
    assert machines[0].context_length == 4096  # from the model that answered


def test_row_data_does_not_go_through_a_proxy_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, make_request: Any
) -> None:
    # Review round 2: a proxy variable in the environment must not route row
    # data through the proxy — the providers set trust_env=False.
    proxy = FakeServer(mode="ollama")
    with serve(proxy) as proxy_url:
        with serve(FakeServer(mode="ollama")) as direct_url:
            # the environment's own NO_PROXY must not excuse the loopback host
            monkeypatch.delenv("no_proxy", raising=False)
            monkeypatch.delenv("NO_PROXY", raising=False)
            monkeypatch.setenv("http_proxy", proxy_url)
            monkeypatch.setenv("HTTP_PROXY", proxy_url)
            provider = OllamaProvider(direct_url, host_name="gpu-one")

            result = asyncio.run(provider.complete(make_request()))

    assert result.text == '{"ok": true}'  # the fake server's default answer
    assert proxy.requests == []  # nothing travelled through the proxy


# --- completions (§8 wire format) -------------------------------------------


@pytest.mark.parametrize(
    ("think", "effort"),
    [(Think.OFF, "none"), (Think.LOW, "low"), (Think.MEDIUM, "medium"), (Think.HIGH, "high")],
)
async def test_completion_request_body_is_the_wire_format(
    make_request: Any, think: Think, effort: str
) -> None:
    server = FakeServer(mode="ollama")
    provider = _provider(server)

    await provider.complete(make_request(think=think))

    assert len(server.requests) == 1
    logged = server.requests[0]
    assert logged.method == "POST"
    assert logged.path == "/v1/chat/completions"
    body = logged.json_body()
    assert body["model"] == "fake-model"
    assert body["messages"] == [{"role": "user", "content": "hello"}]
    assert body["max_tokens"] == 1024  # sent, per §8
    assert body["temperature"] == 0.0
    assert body["stream"] is False
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "cell", "strict": True, "schema": make_request().schema},
    }
    assert body["reasoning_effort"] == effort


async def test_completion_result_fields(make_request: Any) -> None:
    server = FakeServer(mode="ollama")
    server.reply_content = '{"ok": true}'
    server.finish_reason = "stop"
    server.prompt_tokens = 11
    server.completion_tokens = 7
    provider = _provider(server, host_name="gpu-one")

    result = await provider.complete(make_request())

    assert result.text == '{"ok": true}'
    assert result.prompt_tokens == 11
    assert result.completion_tokens == 7
    assert result.served_by == "gpu-one"  # an ollama host is one machine, named after it
    assert result.model == "fake-model"  # the tag that answered (echoed by the server)
    assert result.finish_reason == "stop"
    assert result.elapsed_ms >= 0
    assert result.thinking_chars == 0
    assert result.thinking == ""


async def test_thinking_text_is_counted_not_answered(make_request: Any) -> None:
    server = FakeServer(mode="ollama")
    server.thinking_text = "x" * 42
    provider = _provider(server)

    result = await provider.complete(make_request())

    assert result.thinking_chars == 42
    assert result.thinking == "x" * 42
    assert result.text == server.reply_content  # the thinking stays out of the answer


async def test_thinking_falls_back_to_reasoning_content_field(make_request: Any) -> None:
    server = FakeServer(mode="ollama")
    server.thinking_text = "y" * 5
    server.thinking_field = "reasoning_content"
    provider = _provider(server)

    result = await provider.complete(make_request())

    assert result.thinking_chars == 5
    assert result.thinking == "y" * 5


async def test_long_thinking_is_cut_and_its_whole_length_kept(make_request: Any) -> None:
    server = FakeServer(mode="ollama")
    server.thinking_text = "a" * 16_384 + "b" * 100
    provider = _provider(server)

    result = await provider.complete(make_request())

    assert result.thinking == "a" * 16_384
    assert result.thinking_chars == 16_484


async def test_half_a_surrogate_pair_in_thinking_can_still_be_stored(make_request: Any) -> None:
    server = FakeServer(mode="ollama")
    server.thinking_text = "before \ud800 after \U0001f600"
    provider = _provider(server)

    result = await provider.complete(make_request())

    assert result.thinking == "before \ufffd after \U0001f600"
    assert result.thinking_chars == len(result.thinking)
    result.thinking.encode("utf-8")  # raises if it cannot be stored


async def test_finish_reason_length_is_passed_through(make_request: Any) -> None:
    server = FakeServer(mode="ollama")
    server.finish_reason = "length"
    provider = _provider(server)

    result = await provider.complete(make_request())

    assert result.finish_reason == "length"  # the engine/parser decides what it means


async def test_i4_a_cloud_tag_is_not_sent(
    make_request: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ODT_ALLOW_CLOUD_MODELS", raising=False)
    server = FakeServer(mode="ollama")

    with pytest.raises(ProviderError, match="Ollama's cloud") as refused:
        await _provider(server).complete(make_request(model="big:120b-cloud"))

    assert refused.value.outcome is Outcome.NO_ELIGIBLE_MACHINE
    assert server.requests == []
