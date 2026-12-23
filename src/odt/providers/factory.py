"""Build the Provider for a host record (DESIGN §4 layout, hosts.kind §5).

Kept dependency-free on purpose: providers do not import the database. The
caller (T15) reads the host row and passes its fields here.
"""

from __future__ import annotations

from odt.contracts import Provider
from odt.providers.ollama import OllamaProvider
from odt.providers.router import RouterProvider
from odt.providers.sd import SdProvider


def make_provider(
    kind: str,
    base_url: str,
    *,
    name: str = "",
    max_concurrency: int = 1,
) -> Provider:
    """Return the Provider for a host kind: ``ollama``, ``router`` or ``sd``.

    ``name`` is the host's name (hosts.name): an ollama host's single machine
    is named after it, and so is an sd host's. ``max_concurrency`` is such a
    host's slot count from its settings JSON (neither server reports
    parallelism, DESIGN §8, §22).
    """
    if kind == "ollama":
        return OllamaProvider(base_url, host_name=name, max_concurrency=max_concurrency)
    if kind == "router":
        return RouterProvider(base_url)
    if kind == "sd":
        return SdProvider(base_url, host_name=name, max_concurrency=max_concurrency)
    raise ValueError(f"unknown host kind: {kind!r} (expected 'ollama', 'router' or 'sd')")
