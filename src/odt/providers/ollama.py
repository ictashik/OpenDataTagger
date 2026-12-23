"""The ollama provider: one Ollama server is one host with exactly one machine.

DESIGN §8: completions go to ``POST {base_url}/v1/chat/completions`` with the
shared wire format; discovery is ``/api/version``, ``/api/tags`` and
``/api/show`` (context length). The machine is named after the host, and its
``slots`` come from the host's ``max_concurrency`` (Ollama does not report its
parallelism). One model failing ``/api/show`` does not fail the whole probe:
its tag is kept, its context length skipped. A transport failure raises
ProviderError mapped per the §8 table; the health module (T15) turns that into
an unhealthy machine.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from odt.contracts import CompletionRequest, CompletionResult, MachineInfo, ProviderError
from odt.providers._http import (
    CONNECT_TIMEOUT_S,
    PROBE_TIMEOUT_S,
    attach_images,
    check_response,
    client_timeout,
    completion_body,
    parse_reply,
    send,
    ssl_context,
)


class OllamaProvider:
    """Talks to one Ollama server over its OpenAI-compatible API."""

    def __init__(
        self,
        base_url: str,
        *,
        host_name: str,
        max_concurrency: int = 1,
        probe_timeout_s: float = PROBE_TIMEOUT_S,
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._host_name = host_name
        self._max_concurrency = max_concurrency
        self._probe_timeout_s = probe_timeout_s
        self._connect_timeout_s = connect_timeout_s
        self._transport = transport

    @property
    def host_name(self) -> str:
        """The single machine's name: an ollama host is named after itself (§8)."""
        return self._host_name

    @property
    def completions_url(self) -> str:
        return f"{self._base_url}/v1/chat/completions"

    async def probe(self) -> list[MachineInfo]:
        """Discover the one machine: version, model tags, context length."""
        async with httpx.AsyncClient(
            timeout=client_timeout(self._probe_timeout_s, self._connect_timeout_s),
            transport=self._transport,
            trust_env=False,
            verify=ssl_context(),
        ) as client:
            version_doc = check_response(await send(client, "GET", f"{self._base_url}/api/version"))
            tags_doc = check_response(await send(client, "GET", f"{self._base_url}/api/tags"))
            model_names = _tag_names(tags_doc)
            contexts: list[int] = []
            for name in model_names:
                try:
                    show_doc = check_response(
                        await send(
                            client, "POST", f"{self._base_url}/api/show", json_body={"model": name}
                        )
                    )
                except ProviderError:
                    # One model failing /api/show must not fail the whole
                    # probe (review round 2): keep the tag, skip its context.
                    continue
                context_length = _context_length(show_doc)
                if context_length is not None:
                    contexts.append(context_length)
        version = version_doc.get("version")
        return [
            MachineInfo(
                name=self._host_name,
                healthy=True,
                models=tuple(model_names),
                slots=self._max_concurrency,
                context_length=max(contexts) if contexts else None,
                version=version if isinstance(version, str) and version else None,
            )
        ]

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        """One completion against /v1/chat/completions (§8 wire format)."""
        body = attach_images(completion_body(request), request.images, lambda uri: uri)
        async with httpx.AsyncClient(
            timeout=client_timeout(request.timeout_s, self._connect_timeout_s),
            transport=self._transport,
            trust_env=False,
            verify=ssl_context(),
        ) as client:
            started = time.perf_counter()
            response = await send(client, "POST", self.completions_url, json_body=body)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
        data = check_response(response)
        answered = data.get("model")
        model = answered if isinstance(answered, str) and answered else request.model
        return parse_reply(data, served_by=self._host_name, model=model, elapsed_ms=elapsed_ms)


def _tag_names(tags_doc: dict[str, Any]) -> list[str]:
    """Model tags from an /api/tags body {"models": [{"name": …}, …]}."""
    models = tags_doc.get("models")
    if not isinstance(models, list):
        return []
    names: list[str] = []
    for entry in models:
        if isinstance(entry, dict):
            name = entry.get("name")
            if isinstance(name, str) and name and name not in names:
                names.append(name)
    return names


def _context_length(show_doc: dict[str, Any]) -> int | None:
    """Context length from an /api/show body: the largest *.context_length key.

    Real Ollama keys model_info entries as ``<architecture>.context_length``;
    the architecture is not something ODT needs to know, so any key ending in
    ``.context_length`` counts.
    """
    model_info = show_doc.get("model_info")
    if not isinstance(model_info, dict):
        return None
    lengths = [
        value
        for key, value in model_info.items()
        if isinstance(key, str) and key.endswith(".context_length") and isinstance(value, int)
    ]
    return max(lengths) if lengths else None
