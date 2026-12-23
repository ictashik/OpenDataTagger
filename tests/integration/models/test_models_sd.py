"""Downloading through an image server, what it is doing, and the download token
that is passed on and nowhere kept (T47), against the fake server."""

from __future__ import annotations

import logging
import secrets
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from models_helpers import Hosts

from odt.testing import FakeServer
from odt.testing.fake_sd import LORA, MODEL, FakeSdServer


def entry(listing: dict[str, Any], name: str) -> dict[str, Any]:
    [found] = [m for m in listing["models"] if m["name"] == name]
    return dict(found)


def test_models_loras_and_the_capability_report(hosts: Hosts) -> None:
    fake = FakeSdServer()
    fake.offered_loras = ["someone/offered-lora"]
    host = hosts.add("pictures", fake, "sd")
    listing = hosts.models(host)

    assert listing["error"] is None
    assert listing["can_pull"] and not listing["can_delete"]
    system = listing["system"]
    assert (system["source"], system["device"], system["backend"]) == (
        "image server",
        "Fake GPU",
        "cuda",
    )
    assert (system["vram_total_mb"], system["ram_mb"], system["torch"]) == (8192, 32768, "0.0-fake")
    assert system["disk_free_bytes"] is None  # sd_server reports none
    assert [(m["name"], m["kind"], m["installed"]) for m in listing["models"]] == [
        (MODEL, "image", True),
        ("fake/not-downloaded", "image", False),
        (LORA, "lora", True),  # in /models too, but a LoRA
        ("someone/offered-lora", "lora", False),
    ]


@pytest.mark.parametrize("kind", ["model", "lora"])
def test_downloads_with_progress(hosts: Hosts, kind: str) -> None:
    fake = FakeSdServer()
    fake.download_seconds = 1.0
    host = hosts.add("pictures", fake, "sd")

    job = hosts.pull(host, "someone/new-weights", kind=kind)
    assert hosts.pull(host, "someone/new-weights", kind=kind)["id"] == job["id"]
    assert [j["name"] for j in hosts.models(host)["jobs"]] == ["someone/new-weights"]
    last, seen = hosts.finished(host, job["id"])

    assert last["state"] == "complete" and last["percent"] == 100
    between = [s for s in seen if s["state"] == "downloading" and s["percent"]]
    assert between and all(s["bytes_per_second"] and s["bytes_total"] for s in between)
    assert fake.downloads == [{"model_id": "someone/new-weights", "kind": kind}]
    got = entry(hosts.models(host), "someone/new-weights")
    assert got["installed"] and got["kind"] == ("lora" if kind == "lora" else "image")


def test_i1_a_download_that_fails_is_not_reported_as_done(hosts: Hosts) -> None:
    fake = FakeSdServer()
    fake.download_error = "Access denied. This is a gated model."
    host = hosts.add("pictures", fake, "sd")
    job = hosts.pull(host, "someone/gated")
    last, _ = hosts.finished(host, job["id"])
    assert last["state"] == "error" and "gated" in last["message"]
    assert not entry_or_none(hosts.models(host), "someone/gated")


def entry_or_none(listing: dict[str, Any], name: str) -> bool:
    return any(m["name"] == name and m["installed"] for m in listing["models"])


def test_a_silent_server_does_not_fail_the_download(hosts: Hosts) -> None:
    fake = FakeSdServer()
    fake.download_seconds = 60
    host = hosts.add("pictures", fake, "sd")
    job = hosts.pull(host, "someone/big")
    fake.fail_nth, fake.fail_completions_only = 1, False
    asked = hosts.client.get(f"/api/hosts/{host}/models/pull/{job['id']}").json()
    assert asked["state"] == "queued" and "Could not ask" in asked["message"]
    fake.fail_nth = None
    again = hosts.client.get(f"/api/hosts/{host}/models/pull/{job['id']}").json()
    assert again["state"] == "downloading"


def test_a_restarted_image_server_no_longer_knows_the_download(hosts: Hosts) -> None:
    fake = FakeSdServer()
    fake.download_seconds = 60
    host = hosts.add("pictures", fake, "sd")
    job = hosts.pull(host, "someone/big")
    fake._jobs.clear()
    last, _ = hosts.finished(host, job["id"])
    assert last["state"] == "error" and "restarted" in last["message"]


@pytest.mark.parametrize("name", ["a/b/c", "../x", "a..b", "http://example.com/x", "a b"])
def test_only_a_repository_id_is_downloaded(hosts: Hosts, name: str) -> None:
    fake = FakeSdServer()
    host = hosts.add("pictures", fake, "sd")
    refused = hosts.client.post(f"/api/hosts/{host}/models/pull", json={"name": name})
    assert refused.status_code == 422
    assert fake.downloads == []


def test_an_image_server_deletes_nothing(hosts: Hosts) -> None:
    host = hosts.add("pictures", FakeSdServer(), "sd")
    refused = hosts.client.delete(f"/api/hosts/{host}/models", params={"name": MODEL})
    assert refused.status_code == 409


# --- the token ------------------------------------------------------------------


def test_the_token_reaches_the_image_server_and_is_kept_nowhere(
    hosts: Hosts,
    app: FastAPI,
    data_dir: Path,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    token = "hf_" + secrets.token_hex(20)
    answers: list[str] = []

    def post(host: str, **request: Any) -> int:
        response = hosts.client.post(f"/api/hosts/{host}/models/pull", **request)
        answers.append(response.text)
        return response.status_code

    fake = FakeSdServer()
    fake.download_seconds = 0.3
    host = hosts.add("pictures", fake, "sd")

    # Passed through, to the one server that was asked.
    job = hosts.pull(host, "someone/gated", token=token)
    assert fake.downloads[-1]["hf_token"] == token
    last, seen = hosts.finished(host, job["id"])
    answers += [str(job), str(seen), str(hosts.models(host))]
    answers.append(hosts.client.get(f"/api/hosts/{host}/activity").text)

    # A server that repeats it: in a job's message, and in a refusal.
    fake.download_error = f"401 Client Error for token {token}"
    failed = hosts.pull(host, "someone/other", token=token)
    last, seen = hosts.finished(host, failed["id"])
    assert "[token]" in last["message"]
    answers += [str(seen), str(hosts.models(host))]
    fake.reject_downloads = True
    assert post(host, json={"name": "someone/third", "token": token}) == 502

    # Requests that are refused before anything is sent: none repeats it.
    assert post(host, json={"name": "", "token": token}) == 422
    assert post(host, json={"token": token}) == 422
    assert post(host, json={"name": "a/b", "token": token, "extra": 1}) == 422
    assert post(host, json={"name": "a/b", "token": [token]}) == 422
    broken = f'{{"name": "a/b", "token": "{token}"'
    assert post(host, content=broken, headers={"content-type": "application/json"}) == 422
    text_server = FakeServer()
    text_host = hosts.add("desk", text_server)
    assert post(text_host, json={"name": "mistral:7b", "token": token}) == 422
    assert not [r for r in text_server.requests if token.encode() in r.body]

    # And a server that has gone.
    hosts.running[0].kill()
    assert post(host, json={"name": "someone/fourth", "token": token}) == 502

    assert len(answers) > 10
    assert not [said for said in answers if token in said]
    jobs = app.state.model_jobs
    assert jobs.of_host(host) and token not in repr(jobs.__dict__)
    stored = [path for path in data_dir.rglob("*") if path.is_file()]
    assert stored, "the database is among them"
    for path in stored:
        assert token.encode() not in path.read_bytes(), path.name
    captured = capfd.readouterr()
    assert token not in captured.out + captured.err
    assert caplog.records and token not in caplog.text
    assert not [r for r in caplog.records if token in str(r.args)]


# --- what an image server is doing ----------------------------------------------


def test_activity_and_load(hosts: Hosts) -> None:
    fake = FakeSdServer()
    fake.status_log = [f"line {n}" for n in range(40)]
    fake.loaded_model = MODEL
    host = hosts.add("pictures", fake, "sd")

    idle = hosts.client.get(f"/api/hosts/{host}/activity").json()
    assert (idle["error"], idle["state"], idle["loaded_model"]) == (None, "idle", MODEL)
    assert idle["log"] == [f"line {n}" for n in range(20, 40)]
    assert (idle["cpu_percent"], idle["ram_used_mb"], idle["ram_total_mb"]) == (12.5, 8192, 32768)
    assert idle["gpu"] == {
        "backend": "cuda",
        "device": "Fake GPU",
        "utilization_percent": 0.0,
        "vram_used_mb": 2048,
        "vram_total_mb": 8192,
        "temperature_c": 51.0,
    }

    fake.generate_delay_s = 30
    body = {"model_id": MODEL, "prompt": "a synthetic shape"}
    url = str(hosts.client.get("/api/hosts").json()[0]["base_url"])
    busy = threading.Thread(target=httpx.post, args=(f"{url}/generate",), kwargs={"json": body})
    busy.start()
    try:
        deadline = time.monotonic() + 10
        while fake.generating == 0:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        working = hosts.client.get(f"/api/hosts/{host}/activity").json()
        assert (working["state"], working["detail"]) == ("generating", "Step 1/30")
        assert working["gpu"]["utilization_percent"] == 97
    finally:
        httpx.post(f"{url}/cancel")
        busy.join(10)
    assert {r.method for r in fake.requests if r.path in ("/status", "/metrics")} == {"GET"}


def test_activity_of_a_server_that_does_not_answer(hosts: Hosts) -> None:
    host = hosts.add("pictures", FakeSdServer(), "sd")
    hosts.running[-1].kill()
    said = hosts.client.get(f"/api/hosts/{host}/activity")
    assert said.status_code == 200
    assert "unreachable" in said.json()["error"] and said.json()["state"] is None


def test_only_an_image_server_reports_activity(hosts: Hosts) -> None:
    fake = FakeServer()
    host = hosts.add("desk", fake, probe=False)
    said = hosts.client.get(f"/api/hosts/{host}/activity").json()
    assert "Only an image server" in said["error"] and said["state"] is None
    assert fake.requests == []
