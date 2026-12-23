"""Thinking text is read with one cell, and nowhere else (DESIGN §27)."""

from __future__ import annotations

import asyncio
from pathlib import Path

from api_helpers import Api

from odt.engine import Engine
from odt.testing import FakeServer, LoopbackServer

REASONING = "synthetic reasoning about the note"


def test_one_cell_carries_its_thinking_and_the_grid_and_export_do_not(
    api: Api, data_dir: Path
) -> None:
    server = FakeServer(mode="ollama")
    server.honour_schema = True
    server.context_length = 32_768  # room for a thinking call's 8000 output tokens
    server.thinking_text = REASONING
    running = LoopbackServer(server)
    url = running.start()
    try:
        host = api.ok(
            "POST", "/api/hosts", json={"name": "alpha", "kind": "ollama", "base_url": url}
        )
        api.ok("POST", f"/api/hosts/{host['id']}/probe")
        for machine in api.ok("GET", "/api/hosts")[0]["machines"]:
            api.ok("PATCH", f"/api/machines/{machine['id']}", json={"trusted": True})
        project_id = api.project()
        api.column(project_id, "mood", think="low")
        run = api.ok("POST", f"/api/projects/{project_id}/runs", json={"models": ["fake-model"]})
        asyncio.run(
            asyncio.wait_for(Engine(data_dir, tick_s=0.02).run_until_idle(run_id=run["id"]), 20)
        )
    finally:
        running.kill()

    cells = api.ok("GET", f"/api/runs/{run['id']}/cells?row_from=0&row_to=9")
    assert [cell["status"] for cell in cells] == ["done"] * 3
    [attempt] = api.ok("GET", f"/api/cells/{cells[0]['id']}")["attempts"]

    assert attempt["thinking"] == REASONING
    assert attempt["thinking_chars"] == len(REASONING)
    assert "thinking" not in str(cells)
    for fmt in ("csv", "jsonl"):
        export = api.client.get(f"/api/runs/{run['id']}/export?format={fmt}&provenance=1")
        assert export.status_code == 200
        assert REASONING not in export.text
