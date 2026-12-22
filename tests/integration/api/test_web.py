"""The built web app is served from the root, with history fallback."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from api_helpers import BASE_URL
from fastapi import FastAPI
from fastapi.testclient import TestClient

from odt.api import web

INDEX = "<!doctype html><title>synthetic app</title>"


@pytest.fixture
def built(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app: FastAPI) -> Iterator[TestClient]:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(INDEX)
    (dist / "theme.js").write_text("// theme")
    (dist / "assets" / "app-abc123.js").write_text("console.log(1)" * 200)
    (tmp_path / "secret.txt").write_text("outside")
    monkeypatch.setenv("ODT_WEB_DIR", str(dist))
    with TestClient(app, base_url=BASE_URL) as client:
        yield client


@pytest.mark.parametrize(
    "path", ["/", "/login", "/projects/abc/columns", "/runs/123", "/fleet", "/a.b"]
)
def test_every_screen_url_serves_the_app_without_signing_in(built: TestClient, path: str) -> None:
    response = built.get(path)
    assert response.status_code == 200
    assert response.text == INDEX
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"


def test_files_and_hashed_assets(built: TestClient) -> None:
    assert built.get("/theme.js").text == "// theme"
    asset = built.get("/assets/app-abc123.js")
    assert "immutable" in asset.headers["cache-control"]
    assert asset.headers["content-encoding"] == "gzip"
    assert built.get("/assets/gone.js").status_code == 404
    assert built.head("/").status_code == 200


@pytest.mark.parametrize(
    "path",
    ["/..%2Fsecret.txt", "/%2e%2e/secret.txt", "/assets/..%2F..%2Fsecret.txt", "/%00"],
)
def test_nothing_outside_the_folder_is_served(built: TestClient, path: str) -> None:
    response = built.get(path)
    assert "outside" not in response.text
    assert response.status_code in (200, 404)


def test_api_paths_are_never_the_app(built: TestClient) -> None:
    assert built.get("/api/nothing").status_code == 401
    assert built.get("/api").status_code == 401
    assert built.post("/runs/1").status_code == 404


def test_without_a_build_the_page_says_what_to_do(
    monkeypatch: pytest.MonkeyPatch, anon: TestClient, tmp_path: Path
) -> None:
    monkeypatch.setattr(web, "web_dir", lambda configured: None)
    response = anon.get("/")
    assert response.status_code == 404
    assert "make web-build" in response.text
