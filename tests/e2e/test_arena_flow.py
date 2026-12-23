"""The exit test of T35: five labels, two contenders, the winner used.

``odt serve`` and two fake Ollama servers as real processes on loopback,
driven over HTTP with the same requests, in the same order, as the gold and
arena screens make. The screens themselves are tested in
``web/src/features/``.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

TOKEN = "synthetic-test-token"
ROWS = 12
#: What a person says of the first five rows asked about.
TRUTH = ["yes", "yes", "yes", "yes", "no"]
#: Each contender's one answer: four of five right, and one of five.
MODELS = {"often-right:7b": "yes", "often-wrong:1b": "no"}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait(what: str, condition: Callable[[], Any], timeout: float = 60.0) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        found = condition()
        if found:
            return found
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.1)


@pytest.fixture
def served(tmp_path: Path) -> Iterator[tuple[httpx.Client, list[str]]]:
    """A client of a fresh ``odt serve``, and the URLs of the two fake hosts."""
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env |= {"ODT_DATA_DIR": str(tmp_path / "data"), "ODT_ADMIN_TOKEN": TOKEN}
    processes: list[subprocess.Popen[str]] = []

    def start(*args: str) -> subprocess.Popen[str]:
        process = subprocess.Popen(
            [sys.executable, "-m", *args], env=env, stdout=subprocess.PIPE, text=True
        )
        processes.append(process)
        return process

    try:
        hosts = []
        for model, answer in MODELS.items():
            fake = start(
                "odt.testing.fake_server",
                "--port",
                "0",
                "--model",
                model,
                "--reply",
                f"{model}={json.dumps({'answer': answer})}",
            )
            assert fake.stdout is not None
            hosts.append(fake.stdout.readline().strip())
        port = _free_port()
        server = start("odt.cli", "serve", "--port", str(port))
        headers = {"Authorization": f"Bearer {TOKEN}"}
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}", headers=headers, trust_env=False
        ) as client:

            def up() -> bool:
                assert server.poll() is None, "odt serve stopped"
                try:
                    return client.get("/api/projects").status_code == 200
                except httpx.TransportError:
                    return False

            _wait("odt serve", up)
            yield client, hosts
    finally:
        for process in reversed(processes):
            process.terminate()
        for process in processes:
            process.wait(timeout=30)
            if process.stdout is not None:
                process.stdout.close()


def test_label_five_rows_compare_two_models_and_use_the_winner(
    served: tuple[httpx.Client, list[str]],
) -> None:
    client, hosts = served

    def call(method: str, path: str, **kwargs: Any) -> Any:
        response = client.request(method, path, **kwargs)
        assert response.is_success, f"{method} {path}: {response.status_code} {response.text}"
        return response.json()

    for number, url in enumerate(hosts):
        host = call(
            "POST", "/api/hosts", json={"name": f"host{number}", "kind": "ollama", "base_url": url}
        )
        call("POST", f"/api/hosts/{host['id']}/probe")
    for host in call("GET", "/api/hosts"):
        for machine in host["machines"]:
            call("PATCH", f"/api/machines/{machine['id']}", json={"trusted": True})

    project = call("POST", "/api/projects", json={"name": "Field notes", "mode": "text"})["id"]
    data = "note\n" + "".join(f"synthetic note {i}\n" for i in range(ROWS))
    call(
        "POST",
        f"/api/projects/{project}/dataset",
        files={"file": ("notes.csv", data.encode(), "text/csv")},
    )
    column = call(
        "POST",
        f"/api/projects/{project}/columns",
        json={"name": "keep", "prompt": "Keep this note?", "type": "bool", "explain": False},
    )["id"]

    # Labelling: one row of the queue at a time, no model's answer in it.
    for number, value in enumerate(TRUTH):
        queue = call(
            "GET", f"/api/projects/{project}/gold/queue", params={"column_id": column, "limit": 30}
        )
        assert queue["labelled"] == number
        assert set(queue["rows"][0]) == {"row", "data"}
        label = {"row": queue["rows"][0]["row"], "value": value}
        changes = call(
            "POST", f"/api/projects/{project}/gold", json={"column_id": column, "labels": [label]}
        )
        assert changes["stored"] == 1

    arena = call(
        "POST",
        f"/api/projects/{project}/arenas",
        json={
            "column_id": column,
            "contenders": [{"models": [model]} for model in reversed(MODELS)],
            "rows": None,
        },
    )["id"]

    def finished() -> Any:
        report = call("GET", f"/api/arenas/{arena}")
        return report if report["finished"] else None

    report = _wait("the arena", finished)
    winner = report["contenders"][0]
    assert winner["models"] == ["often-right:7b"]
    assert [c["human"]["accuracy"] for c in report["contenders"]] == [0.8, 0.2]
    assert call("GET", f"/api/projects/{project}/runs") == []

    # "Use this model": the start-run dialog's request, filled in from the winner.
    run = call(
        "POST",
        f"/api/projects/{project}/runs",
        json={"models": winner["models"], "sample_rows": None, "priority": 0},
    )["id"]

    def over() -> Any:
        summary = call("GET", f"/api/runs/{run}")
        return summary if summary["status"].startswith("finished") else None

    summary = _wait("the run", over)
    assert summary["status"] == "finished"
    assert summary["counts"]["done"] == ROWS
    cells = call("GET", f"/api/runs/{run}/cells", params={"row_from": 0, "row_to": ROWS - 1})
    assert {(cell["value"], cell["model"]) for cell in cells} == {("yes", "often-right:7b")}
