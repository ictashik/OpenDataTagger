"""Shared HTTP plumbing for the providers: DESIGN §8 wire format and error mapping.

Private to ``odt.providers``. Both providers build on these helpers so that an
ollama host and a router host map failures to outcomes identically:

- connection refused, reset or DNS failure → ``unreachable``
- no reply within ``timeout_s``            → ``timeout``
- HTTP 503 with a §9 code                  → that outcome code
- other 4xx                                 → ``bad_request``
- other 5xx                                 → ``server_error``

Every ProviderError message built here is truncated to 500 characters.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from odt.contracts import CompletionRequest, CompletionResult, Outcome, ProviderError, Think

#: DESIGN §8: "The message is kept, truncated to 500 characters."
MESSAGE_LIMIT = 500

#: DESIGN §8 discovery default. The design is silent on a probe timeout; 10 s is
#: short enough that a health probe (every 10 s, DESIGN §10) never piles up.
PROBE_TIMEOUT_S = 10.0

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
    except ValueError:
        return None
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            if isinstance(code, str):
                return code
    return None


async def send(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    json_body: Any | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    """Send one request; raise ProviderError mapped exactly per DESIGN §8.

    Returns the response only when the status is 2xx. Transport failures map as
    follows: httpx timeouts → ``timeout``; connection refused, reset or DNS
    failure (httpx.NetworkError) → ``unreachable``. Any other httpx exception
    (bad URL, protocol violation) is a client-side bug and propagates.
    """
    try:
        return await client.request(method, url, json=json_body, headers=headers)
    except httpx.TimeoutException as exc:
        raise ProviderError(Outcome.TIMEOUT, truncate(f"timeout: {_describe(exc)}")) from exc
    except httpx.NetworkError as exc:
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
    except ValueError as exc:
        raise ProviderError(
            Outcome.SERVER_ERROR, truncate(f"malformed JSON reply: {_describe(exc)}")
        ) from exc
    if not isinstance(data, dict):
        raise ProviderError(
            Outcome.SERVER_ERROR, truncate(f"reply is not a JSON object: {type(data).__name__}")
        )
    return data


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


def parse_reply(
    data: dict[str, Any], *, served_by: str, model: str, elapsed_ms: int
) -> CompletionResult:
    """Build the CompletionResult from a 2xx chat-completions body.

    Thinking text arrives in ``choices[0].message.reasoning`` (or
    ``reasoning_content``) and is only counted, never stored as the answer.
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
    return CompletionResult(
        text=content if isinstance(content, str) else "",
        prompt_tokens=_as_int(usage_dict.get("prompt_tokens")),
        completion_tokens=_as_int(usage_dict.get("completion_tokens")),
        thinking_chars=len(thinking) if isinstance(thinking, str) else 0,
        elapsed_ms=elapsed_ms,
        served_by=served_by,
        model=model,
        finish_reason=finish_reason if isinstance(finish_reason, str) else "",
    )


def _as_int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0
