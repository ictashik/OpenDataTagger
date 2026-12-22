"""The router provider: the batch door of an OpenAI-compatible fleet router.

DESIGN §9: ODT works against this contract — completions only ever go to
``POST {base_url}/batch/v1/chat/completions`` (I8: interactive agents keep the
un-prefixed path; ODT is batch work), discovery is ``GET
{base_url}/router/status``, requests carry the ``X-Fleet-Allow`` /
``X-Fleet-Models`` restriction headers, and a reply must carry both provenance
headers ``X-Router-Backend`` and ``X-Router-Model``. An answer of unknown
origin is not accepted; a reply naming a machine outside the request's
``X-Fleet-Allow`` list is discarded (pausing the run is the dispatcher's job,
T15 — see DisallowedBackendError).
"""

from __future__ import annotations

import time

import httpx

from odt.contracts import (
    CompletionRequest,
    CompletionResult,
    MachineInfo,
    Outcome,
    ProviderError,
)
from odt.providers._http import (
    PROBE_TIMEOUT_S,
    check_response,
    completion_body,
    parse_reply,
    send,
    truncate,
)


class DisallowedBackendError(ProviderError):
    """A router reply named a machine outside the request's allow list (I4).

    The provider discards the reply and raises this; pausing the run and logging
    the event is the dispatcher's job (T15, DESIGN §9). It subclasses
    ProviderError so generic handlers still catch it — catch this type to tell a
    policy violation apart from an ordinary server error.
    """

    def __init__(self, backend: str, allowed: tuple[str, ...]) -> None:
        super().__init__(
            Outcome.SERVER_ERROR,
            truncate(
                f"router reply named machine {backend!r}, outside X-Fleet-Allow {list(allowed)!r}"
            ),
        )
        self.backend = backend
        self.allowed = allowed


class RouterProvider:
    """Talks to one router host: the batch path only, provenance required."""

    def __init__(
        self,
        base_url: str,
        *,
        probe_timeout_s: float = PROBE_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._probe_timeout_s = probe_timeout_s
        self._transport = transport

    @property
    def completions_url(self) -> str:
        """I8: ODT only ever uses the batch path through a router host."""
        return f"{self._base_url}/batch/v1/chat/completions"

    @property
    def status_url(self) -> str:
        return f"{self._base_url}/router/status"

    async def probe(self) -> list[MachineInfo]:
        """Discover one machine per backend from GET /router/status (§9)."""
        async with httpx.AsyncClient(
            timeout=self._probe_timeout_s, transport=self._transport
        ) as client:
            status_doc = check_response(await send(client, "GET", self.status_url))
        backends = status_doc.get("backends")
        if not isinstance(backends, dict):
            raise ProviderError(
                Outcome.SERVER_ERROR, truncate("router status has no backends object")
            )
        machines: list[MachineInfo] = []
        for name, info in backends.items():
            if not isinstance(info, dict):
                continue
            model = info.get("model")
            slots = info.get("batch_slots")
            context = info.get("context")
            version = info.get("version")
            machines.append(
                MachineInfo(
                    name=name,
                    healthy=bool(info.get("up", False)),
                    models=(model,) if isinstance(model, str) and model else (),
                    slots=slots if isinstance(slots, int) and not isinstance(slots, bool) else 1,
                    context_length=context if isinstance(context, int) else None,
                    version=version if isinstance(version, str) and version else None,
                )
            )
        return machines

    async def complete(self, request: CompletionRequest) -> CompletionResult:
        """One completion against the batch path; provenance headers required.

        Raises:
            ProviderError: mapped per the §8 table; SERVER_ERROR when either
                provenance header is missing (an answer of unknown origin is
                not accepted).
            DisallowedBackendError: the reply named a machine outside the
                request's ``allow_machines`` (I4). The reply is discarded.
        """
        body = completion_body(request)
        headers = _fleet_headers(request)
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(request.timeout_s), transport=self._transport
        ) as client:
            started = time.perf_counter()
            response = await send(
                client, "POST", self.completions_url, json_body=body, headers=headers
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
        data = check_response(response)  # maps non-2xx per the §8 table first
        backend = response.headers.get("x-router-backend")
        model_tag = response.headers.get("x-router-model")
        if backend is None or model_tag is None:
            missing = [
                header
                for header, value in (
                    ("X-Router-Backend", backend),
                    ("X-Router-Model", model_tag),
                )
                if value is None
            ]
            raise ProviderError(
                Outcome.SERVER_ERROR,
                truncate(f"router reply lacks provenance header(s): {', '.join(missing)}"),
            )
        if request.allow_machines is not None and backend not in request.allow_machines:
            raise DisallowedBackendError(backend, request.allow_machines)
        return parse_reply(data, served_by=backend, model=model_tag, elapsed_ms=elapsed_ms)


def _fleet_headers(request: CompletionRequest) -> dict[str, str]:
    """The §9 restriction headers, sent only when the request carries a list."""
    headers: dict[str, str] = {}
    if request.allow_machines is not None:
        headers["X-Fleet-Allow"] = ",".join(request.allow_machines)
    if request.allow_models is not None:
        headers["X-Fleet-Models"] = ",".join(request.allow_models)
    return headers
