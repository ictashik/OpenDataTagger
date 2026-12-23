"""The gate in front of the whole app (DESIGN §11, §15).

For every request, before any route and before the body is read:

- **Host** must be a name of this server, so that a web page whose domain was
  pointed at this computer (DNS rebinding) is refused.
- Every path under ``/api`` needs ``Authorization: Bearer`` or the session
  cookie; only signing in is open.
- A request that changes something with a cookie must come from this server's
  own pages (``Origin`` / ``Sec-Fetch-Site``). ``SameSite=Strict`` alone does
  not do that: another port on the same computer is the same "site".
- The body is limited: 2 MB, or the upload limit on the upload route.

No CORS header is ever sent, so another origin cannot read an answer either.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
from collections.abc import Mapping
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from odt.api.auth import SESSION_COOKIE, same_secret
from odt.api.state import ServerState

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
LOGIN_PATH = "/api/auth/login"
BODY_LIMIT = 2 * 1024 * 1024
#: Room for the multipart framing around an uploaded file.
UPLOAD_OVERHEAD = 64 * 1024
_UPLOAD_PATH = re.compile(r"/api/projects/[^/]+/(dataset|references)")

_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "frame-ancestors 'none'; object-src 'none'; base-uri 'self'",
}


def route_path(scope: Scope) -> str:
    """The path as the router sees it: without a ``root_path`` prefix."""
    path: str = scope["path"]
    root: str = scope.get("root_path", "")
    if root and (path == root or path.startswith(root.rstrip("/") + "/")):
        return path[len(root.rstrip("/")) :] or "/"
    return path


def is_api(path: str) -> bool:
    return path == "/api" or path.startswith("/api/")


def _hostname(host_header: str) -> str | None:
    if not host_header or any(ch in host_header for ch in "@/\\?# \t"):
        return None
    try:
        parts = urlsplit("//" + host_header)
        parts.port  # raises for a port that is not a number
    except ValueError:
        return None
    return parts.hostname.rstrip(".") if parts.hostname else None


def host_allowed(host_header: str, extra: frozenset[str]) -> bool:
    """Whether ``Host`` names this server.

    An IP address and ``localhost`` cannot be pointed elsewhere by a web page's
    owner, nor can this computer's own name. Any other name must be listed in
    ``ODT_ALLOWED_HOSTS`` (``*`` turns the check off).
    """
    name = _hostname(host_header)
    if name is None:
        return False
    if name == "localhost" or name.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    own = socket.gethostname().lower().rstrip(".")
    return name in extra or "*" in extra or name in (own, own.split(".")[0] + ".local")


def same_origin(headers: Mapping[str, str]) -> bool:
    """Whether a request came from this server's own pages, or from no page.

    Browsers send ``Origin`` with every request that is not a GET, so a request
    with neither header is a program such as curl, which holds no one's cookie
    by accident.
    """
    site = headers.get("sec-fetch-site")
    if site is not None and site not in ("same-origin", "none"):
        return False
    origin = headers.get("origin")
    if origin is None:
        return True
    if origin == "null":
        return site == "same-origin"
    try:
        theirs = urlsplit(origin)
        ours = urlsplit("//" + headers.get("host", ""))
        if theirs.scheme not in ("http", "https") or not theirs.hostname or not ours.hostname:
            return False
        default = 443 if theirs.scheme == "https" else 80
        return theirs.hostname == ours.hostname and (theirs.port or default) == (
            ours.port or default
        )
    except ValueError:
        return False


class Guard:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            # There is no websocket route; refuse the handshake.
            await send({"type": "websocket.close", "code": 1008})
            return

        state: ServerState | None = getattr(scope["app"].state, "odt", None)
        headers = Headers(scope=scope)
        path = route_path(scope)
        send = _with_security_headers(send, api=is_api(path))

        if state is None:
            await _refuse(send, 503, "the server is still starting")
            return
        if not host_allowed(headers.get("host", ""), state.settings.allowed_hosts):
            await _refuse(
                send,
                400,
                "this server does not answer to that host name; add it to ODT_ALLOWED_HOSTS",
            )
            return

        if is_api(path):
            method = scope["method"]
            principal = _principal(headers, state)
            if principal is None and not (path == LOGIN_PATH and method == "POST"):
                await _refuse(send, 401, "sign in first", {"WWW-Authenticate": "Bearer"})
                return
            if method not in SAFE_METHODS and principal != "bearer" and not same_origin(headers):
                await _refuse(
                    send, 403, "refused: the request did not come from this server's page"
                )
                return
            scope.setdefault("state", {})["principal"] = principal

        limit = BODY_LIMIT
        if _UPLOAD_PATH.fullmatch(path):
            limit = state.settings.max_upload_bytes + UPLOAD_OVERHEAD
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            await _refuse(send, 413, "the request is too large")
            return
        await self.app(scope, _limited(receive, limit), send)


def _principal(headers: Headers, state: ServerState) -> str | None:
    """``bearer``, ``cookie`` or None."""
    scheme, _, credential = headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and same_secret(credential.strip(), state.token):
        return "bearer"
    value = cookie_parser(headers.get("cookie", "")).get(SESSION_COOKIE)
    if value and state.sessions.valid(value):
        return "cookie"
    return None


def _limited(receive: Receive, limit: int) -> Receive:
    """Stop a body that grows past the limit while it is being read."""
    seen = 0

    async def wrapped() -> Message:
        nonlocal seen
        message = await receive()
        if message["type"] == "http.request":
            seen += len(message.get("body", b""))
            if seen > limit:
                raise HTTPException(413, "the request is too large")
        return message

    return wrapped


def _with_security_headers(send: Send, *, api: bool) -> Send:
    async def wrapped(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            for name, value in _SECURITY_HEADERS.items():
                headers.setdefault(name, value)
            if api:
                headers.setdefault("Cache-Control", "no-store")
        await send(message)

    return wrapped


async def _refuse(
    send: Send, status: int, detail: str, headers: dict[str, str] | None = None
) -> None:
    body = json.dumps({"detail": detail}).encode()
    raw = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
    ]
    raw += [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    await send({"type": "http.response.start", "status": status, "headers": raw})
    await send({"type": "http.response.body", "body": body})
