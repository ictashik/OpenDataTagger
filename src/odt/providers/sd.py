"""The image provider: one ``sd_server`` is one host with one machine (DESIGN §22).

Discovery is ``GET /health`` and ``GET /models``: the downloaded ids are the
machine's models. A generation is ``POST /generate``; its reply, base64 images
and all, is handed back whole as the result's text for the image steps to read.
``POST /cancel`` stops what the server is making, which otherwise goes on after
its caller has left.

§8 has no field for generation parameters, so an image request carries them in
``CompletionRequest.schema``. Only the names in :data:`PARAMETERS` are ever
sent, so a token cannot travel by this path. The prompt is the last message.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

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
    check_response,
    client_timeout,
    send,
    ssl_context,
)

#: The fields of sd_server's ``GenerateReq`` that a request may set, beside the
#: model and the prompt. ``hf_token`` is left out on purpose (§22).
PARAMETERS = (
    "negative_prompt",
    "width",
    "height",
    "steps",
    "guidance_scale",
    "seed",
    "num_images",
    "loras",
    "scheduler",
)


def generation_body(model: str, prompt: str, parameters: Mapping[str, Any]) -> dict[str, Any]:
    """The body of ``POST /generate``, as it is sent and as it is recorded."""
    body: dict[str, Any] = {"model_id": model, "prompt": prompt}
    body.update({name: parameters[name] for name in PARAMETERS if name in parameters})
    return body


@dataclass(frozen=True)
class SdCatalog:
    """What an image server offers, for the column editor (§26)."""

    models: tuple[Mapping[str, Any], ...]
    """``GET /models`` entries that are downloaded and are not LoRAs."""
    loras: tuple[Mapping[str, Any], ...]
    """``GET /loras`` entries, downloaded or not."""
    schedulers: tuple[Mapping[str, Any], ...]


class SdProvider:
    """Talks to one ``sd_server``."""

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
        """The single machine's name, as an ollama host names its own (§8)."""
        return self._host_name

    def _client(self, timeout_s: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=client_timeout(timeout_s, self._connect_timeout_s),
            transport=self._transport,
            trust_env=False,
            verify=ssl_context(),
        )

    async def _get(self, client: httpx.AsyncClient, path: str) -> dict[str, Any]:
        return check_response(await send(client, "GET", f"{self._base_url}{path}"))

    async def probe(self) -> list[MachineInfo]:
        """One machine, holding the models the server has downloaded."""
        async with self._client(self._probe_timeout_s) as client:
            await self._get(client, "/health")
            listed = _entries(await self._get(client, "/models"), "models", "id")
        return [
            MachineInfo(
                name=self._host_name,
                healthy=True,
                models=tuple(
                    dict.fromkeys(str(m["id"]) for m in listed if m.get("downloaded") is True)
                ),
                slots=self._max_concurrency,
                context_length=None,  # a prompt is not measured in tokens here
                version=None,  # sd_server reports none
            )
        ]

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        """One generation. 400 and 422 are ``bad_request``; other errors as §8.
        What the reply holds is checked by whoever asked."""
        body = generation_body(request.model, request.messages[-1]["content"], request.schema)
        async with self._client(request.timeout_s) as client:
            started = time.perf_counter()
            response = await send(client, "POST", f"{self._base_url}/generate", json_body=body)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
        check_response(response)
        return CompletionResult(
            text=response.text,
            prompt_tokens=0,
            completion_tokens=0,
            thinking_chars=0,
            elapsed_ms=elapsed_ms,
            served_by=self._host_name,
            model=request.model,
            finish_reason="stop",
        )

    async def cancel(self) -> None:
        """Stop what the server is generating (best effort, sd_server's words)."""
        async with self._client(self._probe_timeout_s) as client:
            check_response(await send(client, "POST", f"{self._base_url}/cancel"))

    async def catalog(self) -> SdCatalog:
        """Models, LoRAs and schedulers. Sends no data of anyone's."""
        try:
            async with self._client(self._probe_timeout_s) as client:
                models = _entries(await self._get(client, "/models"), "models", "id")
                loras = _entries(await self._get(client, "/loras"), "loras", "id")
                schedulers = _entries(await self._get(client, "/schedulers"), "schedulers", "key")
        except ProviderError:
            raise
        except Exception as error:  # a reply no one expected
            raise ProviderError(Outcome.SERVER_ERROR, type(error).__name__) from error
        # A downloaded LoRA is also a repository in the model cache.
        added = {m["id"] for m in loras if m.get("downloaded") is True}
        return SdCatalog(
            models=tuple(
                m for m in models if m.get("downloaded") is True and m["id"] not in added
            ),
            loras=tuple(loras),
            schedulers=tuple(schedulers),
        )


def _entries(document: Mapping[str, Any], name: str, key: str) -> list[dict[str, Any]]:
    """The objects of the list ``document[name]`` that have a text ``key``."""
    found = document.get(name)
    if not isinstance(found, list):
        return []
    return [
        entry
        for entry in found
        if isinstance(entry, dict) and isinstance(entry.get(key), str) and entry[key]
    ]
