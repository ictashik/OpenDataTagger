"""Signing in, and everything that is refused without it (§11, §15)."""

from __future__ import annotations

import re
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest
from api_helpers import ADMIN, BASE_URL
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odt.api import auth
from odt.api.app import create_app
from odt.api.auth import SESSION_COOKIE


def api_operations() -> Iterator[tuple[str, str]]:
    for path, operations in create_app().openapi()["paths"].items():
        for method in operations:
            yield method.upper(), re.sub(r"\{[^}]+\}", "1", path)


OPERATIONS = sorted(api_operations())


def test_every_route_of_the_design_exists() -> None:
    wanted = """
    POST /api/auth/login
    POST /api/auth/pair
    GET /api/projects
    POST /api/projects
    GET /api/projects/1
    PATCH /api/projects/1
    DELETE /api/projects/1
    POST /api/projects/1/dataset
    GET /api/projects/1/rows
    GET /api/projects/1/columns
    POST /api/projects/1/columns
    PATCH /api/columns/1
    PUT /api/columns/1/position
    GET /api/projects/1/graph
    POST /api/projects/1/preview
    GET /api/projects/1/runs
    POST /api/projects/1/runs
    POST /api/projects/1/runs/preview
    GET /api/runs/1
    POST /api/runs/1/pause
    POST /api/runs/1/resume
    POST /api/runs/1/stop
    POST /api/runs/1/retry-failed
    GET /api/runs/1/rows
    GET /api/runs/1/columns
    GET /api/runs/1/data
    GET /api/runs/1/cells
    GET /api/cells/1
    POST /api/cells/1/rerun
    POST /api/cells/1/review
    GET /api/runs/1/events
    GET /api/runs/1/export
    GET /api/hosts
    POST /api/hosts
    PATCH /api/hosts/1
    DELETE /api/hosts/1
    POST /api/hosts/1/probe
    PATCH /api/machines/1
    GET /api/status
    GET /api/projects/1/gold
    POST /api/projects/1/gold
    GET /api/projects/1/gold/queue
    GET /api/projects/1/arenas
    POST /api/projects/1/arenas
    GET /api/arenas/1
    GET /api/arenas/1/rows
    GET /api/runs/1/counts
    GET /api/machines/usage
    GET /api/projects/usage
    GET /api/planspec/schema
    POST /api/projects/1/config
    GET /api/projects/1/references
    POST /api/projects/1/references
    DELETE /api/references/1
    GET /api/images
    GET /api/images/1/file
    GET /api/images/options
    POST /api/images/zip
    POST /api/cells/rerun
    GET /api/hosts/1/models
    POST /api/hosts/1/models/pull
    GET /api/hosts/1/models/pull/1
    DELETE /api/hosts/1/models
    GET /api/hosts/1/activity
    GET /api/schedule
    """
    expected = sorted(tuple(line.split()) for line in wanted.strip().splitlines())
    assert OPERATIONS == expected


@pytest.mark.parametrize(
    ("method", "path"), [op for op in OPERATIONS if op[1] != "/api/auth/login"]
)
def test_every_route_without_a_session_answers_401(
    anon: TestClient, method: str, path: str
) -> None:
    for headers in (
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": f"Basic {ADMIN}"},
        {"Cookie": f"{SESSION_COOKIE}=v1.9999999999.00.00"},
    ):
        response = anon.request(method, path, headers=headers, json={})
        assert response.status_code == 401, (headers, response.text)


def test_an_unknown_api_path_is_401_signed_out_and_404_signed_in(
    anon: TestClient, client: TestClient
) -> None:
    client.headers.pop("Authorization")
    assert anon.get("/api/nothing").status_code == 401
    bearer = {"Authorization": f"Bearer {ADMIN}"}
    for method in ("GET", "POST", "DELETE"):
        response = client.request(method, "/api/nothing", headers=bearer)
        assert response.status_code == 404
        assert response.json() == {"detail": "Not Found"}


def test_an_unauthenticated_upload_is_refused_before_it_is_read(anon: TestClient) -> None:
    def never() -> Iterator[bytes]:
        raise AssertionError("the body was read")
        yield b""  # pragma: no cover

    response = anon.post(
        "/api/projects/x/dataset",
        content=never(),
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )
    assert response.status_code == 401


def test_login_with_the_token_sets_a_strict_http_only_cookie(anon: TestClient) -> None:
    assert anon.get("/api/projects").status_code == 401
    response = anon.post("/api/auth/login", json={"token": ADMIN})
    assert response.status_code == 200, response.text
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert "secure" not in cookie  # plain HTTP
    assert ADMIN not in response.headers["set-cookie"]
    assert anon.get("/api/projects").status_code == 200
    assert anon.post("/api/projects", json={"name": "from the browser"}).status_code == 201


def test_the_cookie_is_secure_over_https(app: FastAPI) -> None:
    with TestClient(app, base_url="https://127.0.0.1:8600") as https:
        response = https.post("/api/auth/login", json={"token": ADMIN})
        assert "secure" in response.headers["set-cookie"].lower()


@pytest.mark.parametrize("body", [{}, {"token": ADMIN, "code": "x"}, {"password": ADMIN}])
def test_login_wants_exactly_a_token_or_a_code(anon: TestClient, body: dict[str, str]) -> None:
    assert anon.post("/api/auth/login", json=body).status_code == 422


def test_a_session_survives_a_restart_but_not_a_new_token(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    with TestClient(app, base_url=BASE_URL) as first:
        first.post("/api/auth/login", json={"token": ADMIN})
        cookie = first.cookies[SESSION_COOKIE]
    headers = {"Cookie": f"{SESSION_COOKIE}={cookie}"}
    with TestClient(app, base_url=BASE_URL) as second:
        assert second.get("/api/projects", headers=headers).status_code == 200
    monkeypatch.setenv("ODT_ADMIN_TOKEN", ADMIN[::-1])
    with TestClient(app, base_url=BASE_URL) as third:
        assert third.get("/api/projects", headers=headers).status_code == 401


def test_a_session_expires() -> None:
    sessions = auth.Sessions(ADMIN)
    value, expires = sessions.issue(now=1000.0)
    assert sessions.valid(value, now=expires - 1)
    assert not sessions.valid(value, now=expires)
    later = value.replace(f".{expires}.", f".{expires + 999}.")
    assert not sessions.valid(later, now=expires)


def test_a_pairing_code_signs_one_phone_in_once(client: TestClient, anon: TestClient) -> None:
    pair = client.post("/api/auth/pair").json()
    assert re.fullmatch(r"[2-9A-Z]{5}-[2-9A-Z]{5}", pair["code"])
    typed = pair["code"].lower().replace("-", " ")
    assert anon.post("/api/auth/login", json={"code": typed}).status_code == 200
    assert anon.get("/api/projects").status_code == 200
    anon.cookies.clear()
    assert anon.post("/api/auth/login", json={"code": pair["code"]}).status_code == 401


def test_a_pairing_code_lasts_five_minutes() -> None:
    codes = auth.PairingCodes()
    early, expires = codes.create(now=1000.0)
    assert expires == 1300.0
    assert codes.redeem(early, now=1299.0)
    late, _ = codes.create(now=1000.0)
    assert not codes.redeem(late, now=1300.0)


def test_guessing_is_slowed_down(anon: TestClient) -> None:
    for _ in range(auth.FAILURE_LIMIT):
        assert anon.post("/api/auth/login", json={"token": "no"}).status_code == 401
    blocked = anon.post("/api/auth/login", json={"token": ADMIN})
    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == "60"


# --- another page must not be able to drive the server ------------------------------


@pytest.fixture
def browser(anon: TestClient) -> TestClient:
    """Signed in with the cookie, as the web app is."""
    assert anon.post("/api/auth/login", json={"token": ADMIN}).status_code == 200
    return anon


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},
        {"Origin": "http://127.0.0.1:3000"},  # another port: the same "site"
        {"Origin": "http://localhost:8600"},  # not the name this page was opened with
        {"Origin": "null"},
        {"Sec-Fetch-Site": "same-site"},
        {"Sec-Fetch-Site": "cross-site", "Origin": BASE_URL},
    ],
)
def test_a_cookie_from_elsewhere_changes_nothing(
    browser: TestClient, headers: dict[str, str]
) -> None:
    response = browser.post("/api/projects", json={"name": "forged"}, headers=headers)
    assert response.status_code == 403, response.text
    assert browser.post("/api/auth/pair", headers=headers).status_code == 403
    assert browser.get("/api/projects").json() == []


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": BASE_URL},
        {"Origin": BASE_URL, "Sec-Fetch-Site": "same-origin"},
        {"Origin": "null", "Sec-Fetch-Site": "same-origin"},
    ],
)
def test_the_apps_own_requests_are_accepted(browser: TestClient, headers: dict[str, str]) -> None:
    response = browser.post("/api/projects", json={"name": "own"}, headers=headers)
    assert response.status_code == 201, response.text


def test_the_login_form_of_another_page_is_refused(anon: TestClient) -> None:
    response = anon.post(
        "/api/auth/login", json={"token": ADMIN}, headers={"Origin": "http://evil.example"}
    )
    assert response.status_code == 403
    assert "set-cookie" not in response.headers


def test_a_form_post_is_not_read_as_json(browser: TestClient) -> None:
    response = browser.post(
        "/api/projects", content=b'{"name":"x"}', headers={"Content-Type": "text/plain"}
    )
    assert response.status_code == 422


def test_there_are_no_cross_origin_headers(client: TestClient) -> None:
    preflight = client.options(
        "/api/projects",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"},
    )
    answer = client.get("/api/projects", headers={"Origin": "http://evil.example"})
    for response in (preflight, answer):
        assert not [h for h in response.headers if h.lower().startswith("access-control-")]


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1:8600", "localhost:8600", "[::1]:8600", "192.0.2.7:8600", "app.localhost"],
)
def test_addresses_and_localhost_are_this_server(client: TestClient, host: str) -> None:
    assert client.get("/api/projects", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8600", "a@127.0.0.1", "[::1"])
def test_a_name_pointed_at_this_computer_is_refused(client: TestClient, host: str) -> None:
    for path in ("/api/projects", "/"):
        assert client.get(path, headers={"Host": host}).status_code == 400
    login = client.post("/api/auth/login", json={"token": ADMIN}, headers={"Host": host})
    assert login.status_code == 400


def test_another_name_can_be_allowed(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ODT_ALLOWED_HOSTS", "tagger.example, other.example")
    with TestClient(app, base_url="http://tagger.example") as named:
        assert named.get("/api/projects").status_code == 401
        assert named.get("/api/projects", headers={"Host": "evil.example"}).status_code == 400


def test_security_headers(client: TestClient) -> None:
    response = client.get("/api/projects")
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


def test_a_very_large_body_is_refused(client: TestClient) -> None:
    response = client.post(
        "/api/projects",
        content=b'{"name":"' + b"x" * (3 * 1024 * 1024) + b'"}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413

    def chunks() -> Iterator[bytes]:  # no Content-Length: counted as it arrives
        yield b'{"name":"'
        for _ in range(48):
            yield b"x" * 65536
        yield b'"}'

    response = client.post(
        "/api/projects", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 413


# --- the token on disk -----------------------------------------------------------


def test_the_first_start_writes_a_private_token_and_prints_it_once(
    app: FastAPI,
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("ODT_ADMIN_TOKEN")
    with TestClient(app, base_url=BASE_URL) as first:
        printed = capsys.readouterr().err
        path = data_dir / "token"
        token = path.read_text().strip()
        assert len(token) >= 32 and token in printed
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert first.get("/api/projects", headers={"Authorization": f"Bearer {token}"}).is_success
    with TestClient(app, base_url=BASE_URL):
        assert token not in capsys.readouterr().err
    assert path.read_text().strip() == token
    assert sorted(p.name for p in data_dir.iterdir() if p.name.startswith(".token")) == []


def test_a_configured_token_is_not_written_down(client: TestClient, data_dir: Path) -> None:
    assert not (data_dir / "token").exists()


def test_building_the_app_touches_nothing(data_dir: Path) -> None:
    create_app().openapi()
    assert not data_dir.exists()
