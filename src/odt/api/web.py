"""The built web app, with history fallback: every screen has its own URL (§13).

This is what the router calls when no route matches, so a real route with the
wrong method still answers 405.
"""

from __future__ import annotations

from pathlib import Path

from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.types import Receive, Scope, Send

from odt.api.guard import is_api, route_path
from odt.api.state import ServerState

_NOT_BUILT = "The web app is not built. In a checkout, run `make web-build`."


def web_dir(configured: Path | None) -> Path | None:
    """The folder holding ``index.html``: ``ODT_WEB_DIR``, else packaged inside
    ``odt``, else ``web/dist`` of a checkout."""
    package = Path(__file__).resolve().parents[1]
    candidates = [configured] if configured else [package / "web", package.parents[1] / "web/dist"]
    for candidate in candidates:
        if (candidate / "index.html").is_file():
            return candidate.resolve()
    return None


def _file(root: Path, relative: str) -> Path | None:
    """The file ``relative`` names inside ``root``; None if there is none."""
    try:
        path = (root / relative).resolve()
        return path if path.is_relative_to(root) and path.is_file() else None
    except (OSError, ValueError):  # a name too long, a NUL byte
        return None


def _respond(method: str, path: str, state: ServerState) -> Response:
    if is_api(path) or method not in ("GET", "HEAD"):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    root = web_dir(state.settings.web_dir)
    if root is None:
        return PlainTextResponse(_NOT_BUILT, status_code=404)
    relative = path.lstrip("/")
    found = _file(root, relative) if relative else None
    if found is None and relative.startswith("assets/"):
        return PlainTextResponse("Not Found", status_code=404)
    if found is not None and relative.startswith("assets/"):
        # Vite names these by their content, so they never change.
        return FileResponse(found, headers={"Cache-Control": "public, max-age=31536000, immutable"})
    return FileResponse(found or root / "index.html", headers={"Cache-Control": "no-cache"})


async def fallback(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] != "http":
        await send({"type": "websocket.close", "code": 1008})
        return
    request = Request(scope, receive)
    response = _respond(request.method, route_path(scope), request.app.state.odt)
    await response(scope, receive, send)
