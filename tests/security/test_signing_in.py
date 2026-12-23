"""Signing in (DESIGN §11, §15): the one admin token, single-use pairing codes
that expire, the session cookie's flags, and the refusal of guessed tokens."""

from __future__ import annotations

import pytest
from conftest import ADMIN, BASE_URL
from fastapi.testclient import TestClient

from odt.api.auth import CODE_TTL_S, PairingCodes


class TestPairingCodes:
    def test_a_code_works_once(self) -> None:
        codes = PairingCodes()
        code, _expires = codes.create()
        assert codes.redeem(code) is True
        assert codes.redeem(code) is False

    def test_a_code_expires(self) -> None:
        codes = PairingCodes()
        code, expires = codes.create(now=1000.0)
        assert expires == 1000.0 + CODE_TTL_S
        assert codes.redeem(code, now=1000.0 + CODE_TTL_S - 1) is True
        assert codes.redeem(code, now=1000.0 + CODE_TTL_S) is False

    def test_a_code_is_read_loosely_and_stored_once(self) -> None:
        # Read off one screen, typed on another: case and spacing do not matter.
        codes = PairingCodes()
        code, _expires = codes.create()
        typed = f" {code.lower().replace('-', ' ')} "
        assert codes.redeem(typed) is True

    def test_only_the_latest_twenty_codes_live(self) -> None:
        codes = PairingCodes()
        made = [codes.create()[0] for _ in range(25)]
        # The oldest were dropped to make room for the newest.
        assert codes.redeem(made[0]) is False
        assert codes.redeem(made[-1]) is True


class TestSigningIn:
    def test_a_wrong_token_is_refused_and_then_limiting_kicks_in(self, app) -> None:
        with TestClient(app, base_url=BASE_URL) as anon:
            for _ in range(10):
                assert anon.post("/api/auth/login", json={"token": "wrong"}).status_code == 401
            assert anon.post("/api/auth/login", json={"token": "wrong"}).status_code == 429

    def test_the_right_token_is_accepted_once_and_its_cookie_is_flagged(self, app) -> None:
        with TestClient(app, base_url=BASE_URL) as anon:
            response = anon.post("/api/auth/login", json={"token": ADMIN})
            assert response.status_code == 200
            header = response.headers["set-cookie"]
            assert "HttpOnly" in header
            assert "samesite=strict" in header.lower()
            # Served over plain HTTP the cookie is not marked Secure: marking
            # it would make a LAN login impossible (DESIGN §15).
            assert "secure" not in header.lower()

    def test_a_pairing_code_signs_a_second_device_in_and_is_used_up(self, app) -> None:
        # One server; first the signed-in computer, then the phone, then
        # another stranger: the code works once, whatever asks with it.
        with TestClient(app, base_url=BASE_URL) as client:
            client.headers["Authorization"] = f"Bearer {ADMIN}"
            code = client.post("/api/auth/pair").json()["code"]
            del client.headers["authorization"]
            assert client.post("/api/auth/login", json={"code": code}).status_code == 200
            assert client.get("/api/projects").status_code == 200  # by its cookie now
            client.cookies.clear()
            assert client.post("/api/auth/login", json={"code": code}).status_code == 401

    def test_pairing_needs_someone_already_signed_in(self, app) -> None:
        with TestClient(app, base_url=BASE_URL) as anon:
            assert anon.post("/api/auth/pair").status_code == 401

    def test_a_forged_cookie_is_refused(self, app) -> None:
        with TestClient(app, base_url=BASE_URL) as anon:
            cookie = "v1.9999999999.00" + "0" * 24 + ".deadbeef"
            response = anon.get("/api/projects", headers={"Cookie": f"odt_session={cookie}"})
            assert response.status_code == 401

    def test_changing_the_token_signs_everybody_out(
        self, data_dir, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from odt.api.app import create_app

        application = create_app()
        application.state.run_engine = False
        with TestClient(application, base_url=BASE_URL) as anon:
            assert anon.post("/api/auth/login", json={"token": ADMIN}).status_code == 200
            cookie = anon.cookies.get("odt_session", "")
            assert cookie
        monkeypatch.setenv("ODT_ADMIN_TOKEN", "a-new-token")
        with TestClient(application, base_url=BASE_URL) as anon:
            # The cookie was signed under the old token's key.
            response = anon.get("/api/projects", headers={"Cookie": f"odt_session={cookie}"})
            assert response.status_code == 401
