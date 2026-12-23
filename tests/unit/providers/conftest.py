"""Shared fixtures for the provider tests: synthetic data only, never a real
machine (RULES §5.4). In-process runs use httpx.ASGITransport; the timeout row
of the §8 error table needs a real loopback socket because httpx does not
enforce timeouts over ASGITransport — see tests/unit/providers/test_error_table.py.
"""

from typing import Any

import pytest

from odt.contracts import CompletionRequest, Think
from odt.testing.fake_server import FakeServer

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
    "additionalProperties": False,
}


@pytest.fixture
def make_request():
    """Factory for CompletionRequest with synthetic defaults."""

    def _make(**overrides: Any) -> CompletionRequest:
        fields: dict[str, Any] = {
            "model": "fake-model",
            "messages": ({"role": "user", "content": "hello"},),
            "schema": SCHEMA,
            "think": Think.OFF,
            "max_tokens": 1024,
            "temperature": 0.0,
            "timeout_s": 5.0,
        }
        fields.update(overrides)
        return CompletionRequest(**fields)

    return _make


@pytest.fixture
def ollama_server() -> FakeServer:
    return FakeServer(mode="ollama")


@pytest.fixture
def router_server() -> FakeServer:
    return FakeServer(mode="router")
