"""Shared HTTP plumbing for the providers: DESIGN §8 wire format and error mapping.

Private to ``odt.providers``. Both providers build on these helpers so that an
ollama host and a router host map failures to outcomes identically:

- connection refused, reset or DNS failure → ``unreachable``
- connect timeout                          → ``unreachable``: §10 leaves
  ``tries`` unchanged for unreachable, and a sleeping machine must not cost
  the cell a try each time. The connect timeout is therefore short and
  separate from ``timeout_s`` (the reply deadline).
- no reply within ``timeout_s``              → ``timeout``
- HTTP 503 with a §9 code                    → that outcome code
- other 4xx                                   → ``bad_request``
- other 5xx                                   → ``server_error``

No failure to send escapes as a raw exception: every one becomes a
ProviderError. A disconnect (the server reads the request, then closes, as a
killed Ollama does) is ``unreachable``, and so is an address that cannot be
connected to at all. A request that cannot be encoded is ``bad_request``: it
is the cell that cannot be sent, not the machine that is away.

Every ProviderError message built here is truncated to 500 characters.
"""

from __future__ import annotations

import json
import re
import ssl
from collections.abc import Callable
from functools import cache
from typing import Any

import httpx

from odt.config import cloud_refusal, permitted_models
from odt.contracts import CompletionRequest, CompletionResult, Outcome, ProviderError, Think

#: DESIGN §8: "The message is kept, truncated to 500 characters."
MESSAGE_LIMIT = 500

#: DESIGN §27: the most of a reply's reasoning that is carried and stored.
MAX_THINKING_CHARS = 16_384

_UNPAIRED = re.compile(r"[\ud800-\udfff]")

#: DESIGN §8 discovery default. The design is silent on a probe timeout; 10 s is
#: short enough that a health probe (every 10 s, DESIGN §10) never piles up.
PROBE_TIMEOUT_S = 10.0

#: The connect timeout, separate from ``timeout_s`` (the reply deadline): a few
#: seconds is enough to reach a machine on the LAN or loopback, and short
#: enough that a sleeping machine is called unreachable quickly (§10: tries
#: unchanged, machine unhealthy until a probe succeeds).
CONNECT_TIMEOUT_S = 5.0

# DESIGN §9: an HTTP 503 body carries one of these codes in error.code.
_STATUS_CODES: dict[str, Outcome] = {
    "no_capacity": Outcome.NO_CAPACITY,
    "no_eligible_backend": Outcome.NO_ELIGIBLE_MACHINE,
}


def truncate(message: str) -> str:
    """Keep at most MESSAGE_LIMIT characters of any error message (§8)."""
    return message[:MESSAGE_LIMIT]


def _describe(exc: BaseException) -> str:
    """The exception's message, or its type name when httpx leaves it empty."""
    detail = str(exc).strip()
    return detail if detail else type(exc).__name__


def outcome_for_status(status: int, body_text: str) -> Outcome:
    """Map an HTTP error status to its Outcome (§8 error table)."""
    if status == 503:
        code = _error_code(body_text)
        if code is not None:
            mapped = _STATUS_CODES.get(code)
            if mapped is not None:
                return mapped
        return Outcome.SERVER_ERROR  # a 503 without a known code is "other 5xx"
    if 400 <= status < 500:
        return Outcome.BAD_REQUEST
    return Outcome.SERVER_ERROR  # other 5xx, and anything unexpected


def _error_code(body_text: str) -> str | None:
    """error.code from a §9 body {"error": {"code": …}}, or None."""
    try:
        data = json.loads(body_text)
    except (ValueError, RecursionError):
        return None
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            if isinstance(code, str):
                return code
    return None


@cache
def ssl_context() -> ssl.SSLContext:
    """The one TLS context of every client, built once.

    A client that is given none reads the whole CA bundle itself: milliseconds
    of work on the event loop for every request, ``http`` ones included.
    """
    return httpx.create_ssl_context(trust_env=False)


def client_timeout(total_s: float, connect_s: float) -> httpx.Timeout:
    """The httpx.Timeout for one request: total for the reply, connect separate.

    ``total_s`` is ``timeout_s`` — the reply deadline of DESIGN §8. The connect
    timeout is its own short knob: a machine that does not answer at the TCP
    level must map to ``unreachable`` (tries unchanged, §10), never to
    ``timeout`` (which would cost the cell a try each time).
    """
    return httpx.Timeout(total_s, connect=connect_s)


async def send(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    json_body: Any | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Send one request; raise ProviderError mapped exactly per DESIGN §8.

    Returns the response, whatever its status. Nothing else escapes:

    - the request cannot be encoded (an unpaired surrogate, a non-finite
      number) → ``bad_request``;
    - a connect timeout, connection refused, reset, DNS failure, a disconnect
      such as RemoteProtocolError, a bad or scheme-less URL, a port out of
      range, proxy trouble → ``unreachable``;
    - a reply that cannot be decoded → ``server_error``;
    - the read/write/pool timeout → ``timeout``.

    Cancellation (a stopped run) is not an Exception and passes through.
    """
    try:
        request = client.build_request(method, url, json=json_body, headers=headers)
    except httpx.InvalidURL as exc:
        raise ProviderError(
            Outcome.UNREACHABLE, truncate(f"unreachable: {_describe(exc)}")
        ) from exc
    except (TypeError, ValueError) as exc:  # UnicodeError is a ValueError
        raise ProviderError(
            Outcome.BAD_REQUEST, truncate(f"request could not be encoded: {_describe(exc)}")
        ) from exc
    try:
        return await client.send(request)
    except httpx.ConnectTimeout as exc:
        # §10: unreachable leaves tries unchanged; a connect timeout means the
        # machine was not reached at all, so it must not cost the cell a try.
        raise ProviderError(
            Outcome.UNREACHABLE, truncate(f"unreachable: connect timeout: {_describe(exc)}")
        ) from exc
    except httpx.TimeoutException as exc:
        raise ProviderError(Outcome.TIMEOUT, truncate(f"timeout: {_describe(exc)}")) from exc
    except httpx.DecodingError as exc:
        # The machine answered, with a body that cannot be read. Calling that
        # unreachable would retry the cell for ever (§10: tries unchanged).
        raise ProviderError(
            Outcome.SERVER_ERROR, truncate(f"undecodable reply: {_describe(exc)}")
        ) from exc
    except (httpx.HTTPError, OSError, OverflowError, ValueError, ExceptionGroup) as exc:
        # Every other failure to reach the server or to get its reply. The
        # last four are what the socket layer raises for an impossible address
        # (a port above 65535 arrives as an ExceptionGroup), outside httpx.
        raise ProviderError(
            Outcome.UNREACHABLE, truncate(f"unreachable: {_describe(exc)}")
        ) from exc


def check_response(response: httpx.Response) -> dict[str, Any]:
    """Raise ProviderError for a non-2xx status (§8 table); else parse the JSON body.

    A 2xx reply whose body is not a JSON object is a server-side fault and maps
    to ``server_error``. The design does not table this case; see the T13 report.
    """
    if response.status_code // 100 != 2:
        body_text = response.text
        outcome = outcome_for_status(response.status_code, body_text)
        raise ProviderError(outcome, truncate(f"HTTP {response.status_code}: {body_text}"))
    try:
        data: Any = response.json()
    except (ValueError, RecursionError) as exc:  # RecursionError: absurd nesting
        raise ProviderError(
            Outcome.SERVER_ERROR, truncate(f"malformed JSON reply: {_describe(exc)}")
        ) from exc
    if not isinstance(data, dict):
        raise ProviderError(
            Outcome.SERVER_ERROR, truncate(f"reply is not a JSON object: {type(data).__name__}")
        )
    return data


def refuse_cloud(*tags: str) -> None:
    """I4, the last check before a row travels: no cloud tag is sent.

    Raises:
        ProviderError: NO_ELIGIBLE_MACHINE, naming the tag and the way out.
    """
    allowed = permitted_models(tags)
    for tag in tags:
        if tag not in allowed:
            raise ProviderError(Outcome.NO_ELIGIBLE_MACHINE, truncate(cloud_refusal(tag)))


def completion_body(request: CompletionRequest) -> dict[str, Any]:
    """The DESIGN §8 wire-format body, identical for ollama and router hosts.

    ``stream: false``, ``response_format`` json_schema strict, ``max_tokens``
    sent (Ollama 0.40.21 ignores ``max_completion_tokens``), and
    ``reasoning_effort`` from Think (OFF → "none").
    """
    effort = "none" if request.think is Think.OFF else str(request.think)
    return {
        "model": request.model,
        "messages": [dict(message) for message in request.messages],
        "max_tokens": request.max_tokens,
        "temperature": request.temperature,
        "stream": False,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "cell", "strict": True, "schema": request.schema},
        },
        "reasoning_effort": effort,
    }


def attach_images(
    body: dict[str, Any], images: tuple[str, ...], reference: Callable[[str], Any]
) -> dict[str, Any]:
    """§22: the images as content parts of the user message. ``reference``
    shapes ``image_url``, which hosts differ on. With no images the body is as
    it was."""
    if not images:
        return body
    message = next(m for m in reversed(body["messages"]) if m.get("role") == "user")
    message["content"] = [
        {"type": "text", "text": message["content"]},
        *({"type": "image_url", "image_url": reference(uri)} for uri in images),
    ]
    return body


def parse_reply(
    data: dict[str, Any], *, served_by: str, model: str, elapsed_ms: int
) -> CompletionResult:
    """Build the CompletionResult from a 2xx chat-completions body.

    Thinking text arrives in ``choices[0].message.reasoning`` (or
    ``reasoning_content``). It is counted and, cut to ``MAX_THINKING_CHARS``,
    carried beside the answer (§27), never as the answer.
    """
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderError(Outcome.SERVER_ERROR, truncate("reply has no choices[0]"))
    choice: dict[str, Any] = choices[0]
    message = choice.get("message")
    message_dict: dict[str, Any] = message if isinstance(message, dict) else {}
    content = message_dict.get("content")
    thinking = message_dict.get("reasoning")
    if thinking is None:
        thinking = message_dict.get("reasoning_content")
    usage = data.get("usage")
    usage_dict: dict[str, Any] = usage if isinstance(usage, dict) else {}
    finish_reason = choice.get("finish_reason")
    reasoning = thinking if isinstance(thinking, str) else ""
    return CompletionResult(
        text=content if isinstance(content, str) else "",
        prompt_tokens=_as_int(usage_dict.get("prompt_tokens")),
        completion_tokens=_as_int(usage_dict.get("completion_tokens")),
        thinking_chars=len(reasoning),
        elapsed_ms=elapsed_ms,
        served_by=served_by,
        model=model,
        finish_reason=finish_reason if isinstance(finish_reason, str) else "",
        # JSON can name half a surrogate pair, which SQLite cannot store.
        thinking=_UNPAIRED.sub("\ufffd", reasoning[:MAX_THINKING_CHARS]),
    )


def _as_int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
