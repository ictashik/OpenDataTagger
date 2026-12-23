"""The gate in front of the app (``odt.api.guard``): the Host check that stops
DNS rebinding, the origin check that stops a foreign page using a cookie, and
the body limits (DESIGN §15)."""

from __future__ import annotations

import contextlib

import pytest
from conftest import ADMIN, BASE_URL
from fastapi import FastAPI
from fastapi.testclient import TestClient


def _signed(app: FastAPI) -> TestClient:
    client = TestClient(app, base_url=BASE_URL)
    client.headers["Authorization"] = f"Bearer {ADMIN}"
    return client


def test_a_host_that_is_not_this_server_is_refused(app) -> None:
    # A web page whose domain was pointed at this computer must not read it.
    with TestClient(app, base_url="http://not-this-server.example") as anon:
        response = anon.get("/api/projects")
        assert response.status_code == 400
        assert "ODT_ALLOWED_HOSTS" in response.json()["detail"]


def test_an_allowed_host_name_is_accepted(data_dir, monkeypatch: pytest.MonkeyPatch) -> None:
    from odt.api.app import create_app

    monkeypatch.setenv("ODT_ALLOWED_HOSTS", "tagging.example")
    application = create_app()
    application.state.run_engine = False
    with TestClient(application, base_url="http://tagging.example:8600") as anon:
        # Past the Host check: now it is the token's turn to refuse.
        assert anon.get("/api/projects").status_code == 401


def test_localhost_and_ip_hosts_are_accepted(app) -> None:
    with TestClient(app, base_url="http://localhost:8600") as anon:
        assert anon.get("/api/projects").status_code == 401
    with TestClient(app, base_url="http://127.0.0.1:8600") as anon:
        assert anon.get("/api/projects").status_code == 401


def _cookie_client(app: FastAPI):
    """Signed in with the session cookie, as a browser would be."""

    @contextlib.contextmanager
    def signed_in():
        with TestClient(app, base_url=BASE_URL) as client:
            assert client.post("/api/auth/login", json={"token": ADMIN}).status_code == 200
            yield client

    return signed_in()


def test_a_foreign_page_cannot_use_the_session_cookie(app) -> None:
    # The cookie is SameSite=Strict, but another port is the same site: the
    # Origin / Sec-Fetch-Site check is what stops that (guard.py).
    with _cookie_client(app) as cookie:
        refused = cookie.post(
            "/api/projects",
            json={"name": "synthetic"},
            headers={"Origin": "http://elsewhere.example"},
        )
        assert refused.status_code == 403
        refused = cookie.post(
            "/api/projects",
            json={"name": "synthetic"},
            headers={"Sec-Fetch-Site": "cross-site"},
        )
        assert refused.status_code == 403
        # This server's own page, and a program like curl, may.
        allowed = cookie.post(
            "/api/projects",
            json={"name": "synthetic"},
            headers={"Origin": BASE_URL, "Sec-Fetch-Site": "same-origin"},
        )
        assert allowed.status_code == 201


def test_a_get_with_a_foreign_origin_still_answers(client) -> None:
    # Reads are refused by the token, not by the origin check (I5 keeps them
    # from changing anything whatever the origin).
    response = client.get("/api/projects", headers={"Origin": "http://elsewhere.example"})
    assert response.status_code == 200


def test_an_oversized_body_is_refused(client) -> None:
    # The body limit is 2 MB for everything but the upload routes.
    big = {"name": "x" * (3 * 1024 * 1024)}
    response = client.post("/api/projects", json=big)
    assert response.status_code == 413


def test_an_oversized_upload_is_refused(data_dir, monkeypatch: pytest.MonkeyPatch) -> None:
    from odt.api.app import create_app

    monkeypatch.setenv("ODT_MAX_UPLOAD_MB", "1")
    application = create_app()
    application.state.run_engine = False
    with _signed(application) as signed:
        project = signed.post("/api/projects", json={"name": "synthetic"}).json()["id"]
        response = signed.post(
            f"/api/projects/{project}/dataset",
            files={"file": ("big.csv", b"a\n" * (1024 * 1024))},
        )
        assert response.status_code == 413


def test_an_oversized_body_from_a_stranger_meets_the_token_first(app) -> None:
    # The gate checks who is calling before it reads any of the body.
    with TestClient(app, base_url=BASE_URL) as anon:
        response = anon.post("/api/projects", json={"name": "x" * (3 * 1024 * 1024)})
        assert response.status_code == 401
