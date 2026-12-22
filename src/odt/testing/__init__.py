"""Fake providers for tests: fake_server.py (fake Ollama and fake router).

T13 (DESIGN §8, §9). Never call real machines from tests (RULES §5.4); the
fake server is loopback-only and switchable (delay, fail every Nth, invalid
JSON, finish_reason length, 503 codes, missing provenance headers, several
backends, fleet allow/model restriction headers, schema-conforming replies,
request log).
"""

from odt.testing.fake_server import FakeBackend, FakeServer, LoggedRequest, serve

__all__ = ["FakeBackend", "FakeServer", "LoggedRequest", "serve"]
