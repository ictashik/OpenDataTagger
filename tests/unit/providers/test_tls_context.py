"""No request builds its own TLS context: that reads the whole CA bundle on the
event loop, and capped the engine at about a quarter of what it can do."""

import ssl
from typing import Any

import pytest

from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider
from odt.testing.fake_server import FakeServer, serve


@pytest.mark.parametrize("kind", ["ollama", "router"])
async def test_requests_share_one_tls_context(
    kind: str, make_request: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = FakeServer(mode=kind)
    with serve(server) as url:
        if kind == "ollama":
            provider: Any = OllamaProvider(url, host_name="gpu-one")
        else:
            provider = RouterProvider(url)
        request = make_request(model=server.backends[0].model if kind == "router" else "fake-model")
        await provider.probe()  # the shared context may be built here, once

        built: list[object] = []
        load = ssl.SSLContext.load_verify_locations

        def counting(self: ssl.SSLContext, *args: Any, **kwargs: Any) -> None:
            built.append(self)
            load(self, *args, **kwargs)

        monkeypatch.setattr(ssl.SSLContext, "load_verify_locations", counting)
        await provider.probe()
        for _ in range(3):
            await provider.complete(request)

    assert built == [], f"{len(built)} TLS contexts were built for 4 calls"
