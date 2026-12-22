"""The factory: make_provider(kind, …) builds the provider a host record asks
for (DESIGN §4 layout, hosts.kind §5). Synthetic URLs only.
"""

import pytest

from odt.contracts import Provider
from odt.providers.factory import make_provider
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider


def test_make_provider_ollama() -> None:
    provider = make_provider("ollama", "http://odt-fake", name="gpu-one", max_concurrency=2)
    assert isinstance(provider, OllamaProvider)
    assert provider.host_name == "gpu-one"


def test_make_provider_router() -> None:
    provider = make_provider("router", "http://odt-fake")
    assert isinstance(provider, RouterProvider)


def test_make_provider_unknown_kind_raises() -> None:
    with pytest.raises(ValueError, match="unknown host kind"):
        make_provider("mystery", "http://odt-fake")


def test_make_provider_satisfies_the_provider_protocol() -> None:
    # Structural compatibility with the Provider protocol is checked by mypy
    # (src/odt is strict, and make_provider is annotated -> Provider). At
    # runtime this keeps the assignment honest.
    providers: list[Provider] = [
        make_provider("ollama", "http://odt-fake", name="gpu-one"),
        make_provider("router", "http://odt-fake"),
    ]
    assert [type(p).__name__ for p in providers] == ["OllamaProvider", "RouterProvider"]
