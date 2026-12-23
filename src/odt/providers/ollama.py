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

import math
import time
from collections.abc import Sequence
from typing import Any

import httpx

from odt.config import is_cloud_model
from odt.contracts import (
    CompletionRequest,
    CompletionResult,
    MachineInfo,
    Outcome,
    ProviderError,
)
from odt.providers._http import (
    CONNECT_TIMEOUT_S,
    PROBE_TIMEOUT_S,
    attach_images,
    check_response,
    client_timeout,
    completion_body,
    parse_reply,
    refuse_cloud,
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
            model_names: list[str] = []
            contexts: list[int] = []
            for name, remote in _tags(tags_doc):
                if remote and not is_cloud_model(name):
                    continue  # I4: see _is_remote
                try:
                    show_doc = check_response(
                        await send(
                            client, "POST", f"{self._base_url}/api/show", json_body={"model": name}
                        )
                    )
                except ProviderError:
                    # One model failing /api/show must not fail the whole
                    # probe (review round 2): keep the tag, skip its context.
                    model_names.append(name)
                    continue
                if _is_remote(show_doc) and not is_cloud_model(name):
                    continue
                model_names.append(name)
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
        refuse_cloud(request.model)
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

    async def embed(
        self, model: str, texts: Sequence[str], *, timeout_s: float
    ) -> list[list[float]]:
        """One vector for each text, from ``POST /api/embed`` (§23)."""
        refuse_cloud(model)
        async with httpx.AsyncClient(
            timeout=client_timeout(timeout_s, self._connect_timeout_s),
            transport=self._transport,
            trust_env=False,
            verify=ssl_context(),
        ) as client:
            response = await send(
                client,
                "POST",
                f"{self._base_url}/api/embed",
                json_body={"model": model, "input": list(texts)},
            )
        vectors = check_response(response).get("embeddings")
        if (
            not isinstance(vectors, list)
            or len(vectors) != len(texts)
            or not all(_is_vector(vector) for vector in vectors)
            or len({len(vector) for vector in vectors}) != 1
        ):
            raise ProviderError(Outcome.INVALID, "the reply holds no vector for every text")
        return vectors


def _is_vector(value: Any) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(
            isinstance(number, (int, float))
            and not isinstance(number, bool)
            and math.isfinite(number)
            for number in value
        )
    )


def _is_remote(doc: dict[str, Any]) -> bool:
    """Ollama marks a model it serves from elsewhere with ``remote_host`` and
    ``remote_model``, in /api/tags and /api/show. Such a model under a name that
    does not say cloud (a copy of one) is left out of the machine's models: every
    other rule goes by the name."""
    return bool(doc.get("remote_host") or doc.get("remote_model"))


def _tags(tags_doc: dict[str, Any]) -> list[tuple[str, bool]]:
    """``(tag, served from elsewhere)`` from an /api/tags body
    {"models": [{"name": …}, …]}."""
    models = tags_doc.get("models")
    if not isinstance(models, list):
        return []
    found: dict[str, bool] = {}
    for entry in models:
        if isinstance(entry, dict):
            name = entry.get("name")
            if isinstance(name, str) and name:
                found[name] = found.get(name, False) or _is_remote(entry)
    return list(found.items())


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
