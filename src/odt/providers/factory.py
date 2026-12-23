"""Build the Provider for a host record (DESIGN §4 layout, hosts.kind §5).

Kept dependency-free on purpose: providers do not import the database. The
caller (T15) reads the host row and passes its fields here.
"""

from __future__ import annotations

from odt.contracts import Provider
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider


def make_provider(
    kind: str,
    base_url: str,
    *,
    name: str = "",
    max_concurrency: int = 1,
) -> Provider:
    """Return the Provider for a host kind: ``ollama`` or ``router``.

    ``name`` is the host's name (hosts.name): an ollama host's single machine
    is named after it. ``max_concurrency`` is the ollama host's slot count from
    its settings JSON (Ollama does not report parallelism, DESIGN §8).
    """
    if kind == "ollama":
        return OllamaProvider(base_url, host_name=name, max_concurrency=max_concurrency)
    if kind == "router":
        return RouterProvider(base_url)
    raise ValueError(f"unknown host kind: {kind!r} (expected 'ollama' or 'router')")
