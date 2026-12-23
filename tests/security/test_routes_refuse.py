"""Every route under ``/api`` refuses a call with no session and no token
(DESIGN §11, §15), and no CORS header is ever sent.

The gate is one middleware (``odt.api.guard``); these tests walk the app's own
route table, so a route added later is covered the day it is added.
"""

from __future__ import annotations

import re

import pytest
from conftest import ADMIN, BASE_URL
from fastapi.routing import APIRoute
from starlette.testclient import WebSocketDisconnect

#: The only open route: signing in (it must still refuse a wrong token).
_PUBLIC = ("POST", "/api/auth/login")

_PARAM = re.compile(r"\{[^/]+\}")


def _api_routes(app) -> list[tuple[str, str]]:
    found = []
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api"):
            for method in sorted(route.methods or ()):
                if method in ("HEAD", "OPTIONS"):
                    continue
                found.append((method, route.path))
    return sorted(set(found))


def test_an_anonymous_call_is_refused_wherever_it_goes(app) -> None:
    from fastapi.testclient import TestClient

    with TestClient(app, base_url=BASE_URL) as anon:
        walked = 0
        for method, path in _api_routes(app):
            target = _PARAM.sub("1", path)
            if (method, path) == _PUBLIC:
                # Open on purpose: it must still refuse a wrong token.
                response = anon.post(target, json={"token": "not-the-token"})
                assert response.status_code == 401, (method, target)
            else:
                response = anon.request(method, target)
                assert response.status_code == 401, (method, target, response.text)
                assert response.headers.get("www-authenticate") == "Bearer"
            walked += 1
        assert walked == len(_api_routes(app))


def test_a_wrong_token_is_refused_like_no_token(app) -> None:
    from fastapi.testclient import TestClient

    with TestClient(app, base_url=BASE_URL) as anon:
        response = anon.post("/api/auth/login", json={"token": "not-the-token"})
        assert response.status_code == 401


def test_no_cors_header_ever_comes_back(anon, client) -> None:
    for test_client, path in ((anon, "/api/projects"), (client, "/api/projects")):
        response = test_client.get(path)
        assert "access-control-allow-origin" not in response.headers
        assert "access-control-allow-credentials" not in response.headers


def test_a_websocket_is_refused(app) -> None:
    from fastapi.testclient import TestClient

    with TestClient(app, base_url=BASE_URL) as anon:
        with pytest.raises((WebSocketDisconnect, RuntimeError)):
            with anon.websocket_connect("/api/runs/1/events"):
                pass


def test_security_headers_stand_on_api_answers(client) -> None:
    response = client.get("/api/projects")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


def test_the_bearer_token_works_and_only_the_token_does(client, anon) -> None:
    # The token in the header is the session; the cookie is the same secret.
    assert client.get("/api/projects").status_code == 200
    assert anon.get("/api/projects").status_code == 401
    assert (
        anon.get("/api/projects", headers={"Authorization": f"Bearer {ADMIN}"}).status_code == 200
    )
