"""Listing, pulling and deleting on Ollama servers, and what is never done
(T47), against the fake server."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from models_helpers import ADMIN, BASE_URL, Hosts

from odt.api.app import create_app
from odt.providers import catalog
from odt.testing import FakeServer


def server(*tags: str) -> FakeServer:
    found = FakeServer()
    found.model_tags = list(tags)
    return found


def entry(listing: dict[str, Any], name: str) -> dict[str, Any]:
    [found] = [m for m in listing["models"] if m["name"] == name]
    return dict(found)


def test_lists_what_the_server_has_and_what_can_be_added(hosts: Hosts) -> None:
    fake = server("llama3.2:1b", "nomic-embed-text:latest", "mine:latest", "vast:120b-cloud", "a:1b")
    fake.remote_tags = {"a:1b"}
    fake.tag_info["mine:latest"] = {
        "size": 1234,
        "details": {"family": "llama", "parameter_size": "7B", "quantization_level": "Q4_0"},
    }
    host = hosts.add("desk", fake)
    listing = hosts.models(host)

    assert listing["error"] is None
    assert listing["can_pull"] and listing["can_delete"]
    assert listing["system"]["device"] == "Test GPU"
    assert listing["system"]["disk_free_bytes"] == 200_000_000_000
    mine = entry(listing, "mine:latest")
    assert (mine["installed"], mine["size_bytes"], mine["family"]) == (True, 1234, "llama")
    assert (mine["parameter_size"], mine["quantization"], mine["kind"]) == ("7B", "Q4_0", "chat")
    # The curated list describes what it knows, and offers the rest.
    assert entry(listing, "llama3.2:1b")["label"] == "Llama 3.2 1B"
    embedder = entry(listing, "nomic-embed-text:latest")
    assert (embedder["installed"], embedder["kind"]) == (True, "embedding")
    assert not [m for m in listing["models"] if m["name"] == "nomic-embed-text"]
    mistral = entry(listing, "mistral:7b")
    assert (mistral["installed"], mistral["fit"]) == (False, "gpu")
    assert entry(listing, "gemma3:12b")["fit"] == "slow"
    assert entry(listing, "llama3.3:70b")["fit"] == "no"
    # DESIGN §15: listed, so that it can be deleted, and said not to be used.
    assert "cloud" in entry(listing, "vast:120b-cloud")["blocked"]
    assert "elsewhere" in entry(listing, "a:1b")["blocked"]
    assert mine["blocked"] is None


def test_a_server_elsewhere_reports_no_memory_or_disk(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = hosts.add("desk", server("m:1b"))
    monkeypatch.setattr("odt.api.routes_models.is_loopback_url", lambda url: False)
    listing = hosts.models(host)
    assert listing["system"] is None
    assert entry(listing, "mistral:7b")["fit"] is None


def test_pull_shows_progress_then_the_model(hosts: Hosts) -> None:
    fake = server("m:1b")
    fake.pull_seconds = 1.0
    host = hosts.add("desk", fake)

    job = hosts.pull(host, "mistral:7b")
    assert job["state"] in ("queued", "downloading")
    assert [j["id"] for j in hosts.models(host)["jobs"]] == [job["id"]]
    last, seen = hosts.finished(host, job["id"])

    assert last["state"] == "complete" and last["percent"] == 100
    between = [s for s in seen if s["state"] == "downloading" and s["percent"]]
    assert between and all(0 < s["percent"] < 100 for s in between)
    assert all(s["bytes_total"] >= s["bytes_done"] for s in between)
    [sent] = [r for r in fake.requests if r.path == "/api/pull"]
    assert sent.json_body() == {"model": "mistral:7b", "stream": True}
    assert "mistral:7b" in hosts.installed(host)
    assert "mistral:7b" in hosts.machine_models(host)  # probed again at once


def test_asking_twice_pulls_once(hosts: Hosts) -> None:
    fake = server()
    fake.pull_seconds = 0.5
    host = hosts.add("desk", fake)
    first = hosts.pull(host, "mistral:7b")
    assert hosts.pull(host, "mistral:7b")["id"] == first["id"]
    hosts.finished(host, first["id"])
    assert fake.pulls == ["mistral:7b"]
    # Once it has ended, asking again pulls again.
    assert hosts.pull(host, "mistral:7b")["id"] != first["id"]


@pytest.mark.parametrize(
    ("switch", "value", "said"),
    [
        ("pull_error", "pull model manifest: file does not exist", "does not exist"),
        ("pull_cut", True, "before it was complete"),
        ("fail_nth", 1, "HTTP 500"),
    ],
)
def test_i1_a_pull_that_fails_is_not_reported_as_done(
    hosts: Hosts, switch: str, value: object, said: str
) -> None:
    fake = server()
    host = hosts.add("desk", fake)
    setattr(fake, switch, value)
    job = hosts.pull(host, "mistral:7b")
    last, _ = hosts.finished(host, job["id"])
    assert last["state"] == "error" and said in last["message"]
    assert last["percent"] != 100
    fake.fail_nth = None
    assert "mistral:7b" not in hosts.installed(host)


@pytest.mark.parametrize("name", ["gpt-oss:120b-cloud", "kimi:cloud", "KIMI:CLOUD"])
def test_i4_a_cloud_model_is_not_pulled(hosts: Hosts, name: str) -> None:
    fake = server()
    host = hosts.add("desk", fake)
    refused = hosts.client.post(f"/api/hosts/{host}/models/pull", json={"name": name})
    assert refused.status_code == 422 and "cloud" in refused.json()["detail"]
    assert fake.pulls == []


def test_i4_cloud_models_are_pulled_only_when_the_process_allows_them(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = server()
    host = hosts.add("desk", fake)
    monkeypatch.setenv("ODT_ALLOW_CLOUD_MODELS", "1")
    job = hosts.pull(host, "gpt-oss:120b-cloud")
    assert hosts.finished(host, job["id"])[0]["state"] == "complete"


@pytest.mark.parametrize(
    "name",
    [
        "example.com/library/model",
        "127.0.0.1:5000/library/model",
        "http://example.com/model",
        "a/b/c/d",
        "../model",
        "model name",
        "model@sha256",
        "model:",
    ],
)
def test_a_name_that_would_reach_another_server_is_refused(hosts: Hosts, name: str) -> None:
    fake = server()
    host = hosts.add("desk", fake)
    refused = hosts.client.post(f"/api/hosts/{host}/models/pull", json={"name": name})
    assert refused.status_code == 422, refused.text
    assert fake.pulls == []


@pytest.mark.parametrize(
    "name", ["qwen2.5-coder:7b", "library/model:latest", "hf.co/someone/model-GGUF:Q4_K_M"]
)
def test_ordinary_names_are_pulled(hosts: Hosts, name: str) -> None:
    fake = server()
    host = hosts.add("desk", fake)
    hosts.finished(host, hosts.pull(host, name)["id"])
    assert fake.pulls == [name]


def test_a_model_larger_than_the_free_disk_is_not_pulled(
    hosts: Hosts, monkeypatch: pytest.MonkeyPatch, this_computer: catalog.System
) -> None:
    fake = server()
    host = hosts.add("desk", fake)
    small = replace(this_computer, disk_free_bytes=1_000_000_000)
    monkeypatch.setattr(catalog, "this_computer", lambda: small)
    refused = hosts.client.post(f"/api/hosts/{host}/models/pull", json={"name": "mistral:7b"})
    assert refused.status_code == 409 and "disk space" in refused.json()["detail"]
    assert fake.pulls == []


def test_delete(hosts: Hosts) -> None:
    fake = server("m:1b", "library/other:latest")
    host = hosts.add("desk", fake)
    assert hosts.machine_models(host) == ["m:1b", "library/other:latest"]

    gone = hosts.client.delete(f"/api/hosts/{host}/models", params={"name": "library/other:latest"})
    assert gone.status_code == 204, gone.text
    assert fake.deletes == ["library/other:latest"]
    assert hosts.installed(host) == ["m:1b"]
    assert hosts.machine_models(host) == ["m:1b"]  # probed again at once
    again = hosts.client.delete(f"/api/hosts/{host}/models", params={"name": "nothing:1b"})
    assert again.status_code == 404
    fake.fail_nth = 1
    broken = hosts.client.delete(f"/api/hosts/{host}/models", params={"name": "m:1b"})
    assert broken.status_code == 502 and "HTTP 500" in broken.json()["detail"]


def test_a_router_lists_its_models_and_changes_nothing(hosts: Hosts) -> None:
    fake = FakeServer("router")
    host = hosts.add("fleet", fake, "router")
    listing = hosts.models(host)
    assert [(m["name"], m["installed"]) for m in listing["models"]] == [
        ("fake-model-a", True),
        ("fake-model-b", True),
    ]
    assert listing["models"][0]["notes"] == "On alpha."
    assert not listing["can_pull"] and not listing["can_delete"]
    pulled = hosts.client.post(f"/api/hosts/{host}/models/pull", json={"name": "mistral:7b"})
    deleted = hosts.client.delete(f"/api/hosts/{host}/models", params={"name": "fake-model-a"})
    assert (pulled.status_code, deleted.status_code) == (409, 409)
    assert {(r.method, r.path) for r in fake.requests} == {("GET", "/router/status")}


def test_an_unreachable_server_is_said_to_be(hosts: Hosts) -> None:
    host = hosts.add("desk", server("m:1b"))
    hosts.running[-1].kill()
    listing = hosts.models(host)
    assert "unreachable" in listing["error"] and listing["models"] == []
    job = hosts.pull(host, "mistral:7b")
    last, _ = hosts.finished(host, job["id"])
    assert last["state"] == "error" and "unreachable" in last["message"]


# --- only configured hosts ------------------------------------------------------


def calls(client: TestClient, host: str) -> list[Any]:
    at = f"/api/hosts/{host}"
    return [
        client.get(f"{at}/models"),
        client.post(f"{at}/models/pull", json={"name": "mistral:7b"}),
        client.get(f"{at}/models/pull/abc"),
        client.delete(f"{at}/models", params={"name": "m:1b"}),
        client.get(f"{at}/activity"),
    ]


def test_an_unknown_host_is_not_found(hosts: Hosts) -> None:
    assert [r.status_code for r in calls(hosts.client, "nowhere")] == [404] * 5


def test_a_disabled_host_is_not_contacted(hosts: Hosts) -> None:
    fake = server("m:1b")
    host = hosts.add("desk", fake, probe=False)
    assert hosts.client.patch(f"/api/hosts/{host}", json={"enabled": False}).status_code == 200
    listed, pulled, _, deleted, _ = calls(hosts.client, host)
    assert "disabled" in listed.json()["error"] and not listed.json()["can_pull"]
    assert (pulled.status_code, deleted.status_code) == (409, 409)
    assert fake.requests == []


class Redirecting(FakeServer):
    """Sends every request on to another server."""

    def __init__(self, to: str) -> None:
        super().__init__()
        self.to = to

    def _respond(
        self, method: str, path: str, body: bytes, headers: dict[str, str], *, invalid: bool
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        return 307, [("location", f"{self.to}{path}")], b""

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["path"] != "/api/pull":
            await super().__call__(scope, receive, send)
            return
        headers = [(b"location", f"{self.to}/api/pull".encode())]
        await send({"type": "http.response.start", "status": 307, "headers": headers})
        await send({"type": "http.response.body", "body": b""})


def test_a_redirect_is_not_followed(hosts: Hosts) -> None:
    elsewhere = server("secret-model:1b")
    host = hosts.add("desk", Redirecting(hosts.start(elsewhere)), probe=False)
    assert "307" in hosts.models(host)["error"]
    job = hosts.pull(host, "mistral:7b")
    assert hosts.finished(host, job["id"])[0]["state"] == "error"
    deleted = hosts.client.delete(f"/api/hosts/{host}/models", params={"name": "m:1b"})
    assert deleted.status_code == 502
    assert elsewhere.requests == []


def test_i5_reading_starts_nothing(hosts: Hosts) -> None:
    fake = server("m:1b")
    host = hosts.add("desk", fake, probe=False)
    hosts.models(host)
    hosts.client.get(f"/api/hosts/{host}/models/pull/abc")
    assert {(r.method, r.path) for r in fake.requests} == {("GET", "/api/tags")}
    assert hosts.client.get("/api/hosts").json()[0]["machines"] == []  # nothing recorded


def test_i6_a_stopped_server_gives_the_pull_up_and_claims_nothing(
    app: FastAPI, data_dir: object
) -> None:
    fake = server()
    fake.pull_seconds = 5.0
    with TestClient(app, base_url=BASE_URL) as client, Hosts(client) as hosts:
        client.headers["Authorization"] = f"Bearer {ADMIN}"
        host = hosts.add("desk", fake)
        job = hosts.pull(host, "mistral:7b")
        deadline = time.monotonic() + 10
        while not fake.pulls:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        app.state.odt.stopping.set()
        last, _ = hosts.finished(host, job["id"])
        assert last["state"] == "error" and "stopped" in last["message"]
        for thread in threading.enumerate():
            if thread.name == "odt-pull":
                thread.join(5)
                assert not thread.is_alive()

    # The next server knows nothing of the download and says so.
    restarted = create_app()
    restarted.state.run_engine = False
    with TestClient(restarted, base_url=BASE_URL) as client:
        client.headers["Authorization"] = f"Bearer {ADMIN}"
        assert client.get(f"/api/hosts/{host}/models").json()["jobs"] == []
        gone = client.get(f"/api/hosts/{host}/models/pull/{job['id']}")
        assert gone.status_code == 404 and "restarted" in gone.json()["detail"]
