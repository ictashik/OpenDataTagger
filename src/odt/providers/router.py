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
        connect_timeout_s: float = CONNECT_TIMEOUT_S,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._probe_timeout_s = probe_timeout_s
        self._connect_timeout_s = connect_timeout_s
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
            timeout=client_timeout(self._probe_timeout_s, self._connect_timeout_s),
            transport=self._transport,
            trust_env=False,
            verify=ssl_context(),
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
            ProviderError: mapped per the §8 table; NO_ELIGIBLE_MACHINE when an
                allow list is empty or cannot be written into its header (I4:
                refused before sending); SERVER_ERROR when either provenance
                header is missing or empty (an answer of unknown origin is not
                accepted).
            DisallowedBackendError: the reply named a machine outside the
                request's ``allow_machines`` (I4). The reply is discarded.
        """
        refuse_cloud(request.model, *(request.allow_models or ()))  # I4
        body = attach_images(completion_body(request), request.images, lambda uri: {"url": uri})
        _refuse_unusable_restriction(request)  # I4: before any row data travels
        headers = _fleet_headers(request)
        async with httpx.AsyncClient(
            timeout=client_timeout(request.timeout_s, self._connect_timeout_s),
            transport=self._transport,
            trust_env=False,
            verify=ssl_context(),
        ) as client:
            started = time.perf_counter()
            response = await send(
                client, "POST", self.completions_url, json_body=body, headers=headers
            )
            elapsed_ms = int((time.perf_counter() - started) * 1000)
        backend = _header_value(response.headers, "x-router-backend")
        model_tag = _header_value(response.headers, "x-router-model")
        # I4 comes before anything else about the reply. A machine outside the
        # list has seen the row whatever the status or body says, and the run
        # must pause (§9) rather than retry and send it there again.
        if (
            request.allow_machines is not None
            and backend is not None
            and backend not in request.allow_machines
        ):
            raise DisallowedBackendError(backend, request.allow_machines)
        data = check_response(response)  # maps non-2xx per the §8 table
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
        return parse_reply(data, served_by=backend, model=model_tag, elapsed_ms=elapsed_ms)


def _fleet_headers(request: CompletionRequest) -> dict[str, str]:
    """The §9 restriction headers, sent only when the request carries a list."""
    headers: dict[str, str] = {}
    if request.allow_machines is not None:
        headers["X-Fleet-Allow"] = ",".join(request.allow_machines)
    if request.allow_models is not None:
        headers["X-Fleet-Models"] = ",".join(request.allow_models)
    return headers


def _refuse_unusable_restriction(request: CompletionRequest) -> None:
    """I4: refuse before sending unless each allow list can be put on the wire.

    ``allow_machines=()`` means no machine may see the row data;
    ``allow_models=()`` means no model may answer it. Sending an empty
    X-Fleet-Allow / X-Fleet-Models would put the refusal on the wire, after
    the row data has travelled; the provider refuses it first, as
    NO_ELIGIBLE_MACHINE (§9: the run goes to waiting). ``None`` means "no
    restriction" and is left alone.

    The headers are comma-separated ASCII, so a name that is blank, contains a
    comma, has surrounding spaces or is not printable ASCII would reach the
    router as something else: an empty header, which restricts nothing, or two
    names that were never allowed. Such a list is refused the same way.
    """
    for label, names in (
        ("allow_machines", request.allow_machines),
        ("allow_models", request.allow_models),
    ):
        if names is None:
            continue
        if not names:
            raise ProviderError(
                Outcome.NO_ELIGIBLE_MACHINE,
                truncate(f"{label} is empty: nothing is allowed; row data was not sent"),
            )
        for name in names:
            if not _fits_in_a_list_header(name):
                raise ProviderError(
                    Outcome.NO_ELIGIBLE_MACHINE,
                    truncate(
                        f"{label} has a name that cannot be sent in a header: {name!r}; "
                        "row data was not sent"
                    ),
                )


def _fits_in_a_list_header(name: str) -> bool:
    """True when ``name`` arrives as itself in a comma-separated header."""
    return (
        bool(name)
        and name == name.strip()
        and name.isascii()
        and name.isprintable()
        and ("," not in name)
    )


def _header_value(headers: httpx.Headers, name: str) -> str | None:
    """A response header's value, or None when missing or empty.

    Review round 2, finding 3: an empty header value is no provenance at
    all — I3 must not credit the answer to machine ''. Empty is treated as
    missing, for both provenance headers.
    """
    value: str | None = headers.get(name)
    if value is None or not value.strip():
        return None
    return value
