"""``CompletionRequest.images`` on the wire (DESIGN §22), and ``/api/embed`` of
the fake server (§23). Synthetic data, no socket."""

from __future__ import annotations

import math
from typing import Any

import httpx
import pytest

from odt.contracts import CompletionRequest
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider
from odt.testing.fake_server import FakeServer

PIXEL = "data:image/png;base64,iVBORw0KGgo="
MESSAGES = (
    {"role": "system", "content": "You label records."},
    {"role": "user", "content": "naïve record"},
)


def _ollama(server: FakeServer) -> OllamaProvider:
    return OllamaProvider(
        "http://odt-fake", host_name="one", transport=httpx.ASGITransport(app=server)
    )


def _router(server: FakeServer) -> RouterProvider:
    return RouterProvider("http://odt-fake", transport=httpx.ASGITransport(app=server))


def _bytes(body: dict[str, Any]) -> bytes:
    return httpx.Request("POST", "http://odt-fake", json=body).content


def _today(request: CompletionRequest) -> dict[str, Any]:
    """The §8 body as it was before images, keys in the order they were sent."""
    return {
        "model": request.model,
        "messages": [dict(message) for message in MESSAGES],
        "max_tokens": 1024,
        "temperature": 0.0,
        "stream": False,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "cell", "strict": True, "schema": request.schema},
        },
        "reasoning_effort": "none",
    }


@pytest.mark.parametrize("mode", ["ollama", "router"])
async def test_without_images_the_body_is_what_it_was_byte_for_byte(
    make_request: Any, mode: str
) -> None:
    server = FakeServer(mode=mode)
    model = "fake-model" if mode == "ollama" else server.backends[0].model
    request = make_request(model=model, messages=MESSAGES)
    provider = _ollama(server) if mode == "ollama" else _router(server)

    await provider.complete(request)

    assert server.requests[-1].body == _bytes(_today(request))


@pytest.mark.parametrize(
    "mode,shaped",
    [("ollama", PIXEL), ("router", {"url": PIXEL})],
)
async def test_images_are_content_parts_of_the_user_message(
    make_request: Any, mode: str, shaped: object
) -> None:
    server = FakeServer(mode=mode)
    model = "fake-model" if mode == "ollama" else server.backends[0].model
    request = make_request(model=model, messages=MESSAGES, images=(PIXEL, PIXEL))
    provider = _ollama(server) if mode == "ollama" else _router(server)

    await provider.complete(request)

    system, user = server.requests[-1].json_body()["messages"]
    assert system == MESSAGES[0]
    picture = {"type": "image_url", "image_url": shaped}
    assert user["content"] == [{"type": "text", "text": "naïve record"}, picture, picture]
    assert request.messages == MESSAGES  # the request is not changed: a retry sends it again


async def _embed(server: FakeServer, body: object) -> httpx.Response:
    transport = httpx.ASGITransport(app=server)
    async with httpx.AsyncClient(transport=transport, base_url="http://odt-fake") as client:
        return await client.post("/api/embed", json=body)


def _near(a: list[float], b: list[float]) -> float:
    return math.sumprod(a, b)


async def test_the_fake_server_embeds() -> None:
    server = FakeServer(mode="ollama")
    texts = ["a torn box", "the box was torn", "sunny weather", ""]

    reply = await _embed(server, {"model": "fake-model", "input": texts})

    assert reply.status_code == 200
    torn, box, weather, empty = reply.json()["embeddings"]
    assert all(math.isclose(_near(v, v), 1.0) for v in (torn, box, weather, empty))
    assert _near(torn, box) > _near(torn, weather)
    one = await _embed(server, {"model": "fake-model", "input": "a torn box"})
    assert one.json()["embeddings"] == [torn]  # the same text, the same vector


@pytest.mark.parametrize(
    "body,status",
    [
        ({"model": "other", "input": ["x"]}, 404),
        ({"model": "fake-model", "input": [1]}, 400),
        ({"model": "fake-model"}, 400),
    ],
)
async def test_the_fake_server_refuses_a_bad_embedding_request(body: object, status: int) -> None:
    assert (await _embed(FakeServer(mode="ollama"), body)).status_code == status


async def test_the_fake_server_can_fail_embeddings_only(make_request: Any) -> None:
    server = FakeServer(mode="ollama")
    server.fail_embeddings, server.fail_status = True, 500

    assert (await _embed(server, {"model": "fake-model", "input": ["x"]})).status_code == 500
    await _ollama(server).complete(make_request())  # chat still answers


async def test_a_router_has_no_embeddings() -> None:
    reply = await _embed(FakeServer(mode="router"), {"model": "fake-model", "input": ["x"]})
    assert reply.status_code == 404
