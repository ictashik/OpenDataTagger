"""The columns a submit archives, as an agent (MCP) and a person (``odt plan``)
are told of them (issue #94)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from mcp_helpers import Agent, plan

from odt.cli import main

MOOD = {"name": "mood", "type": "text", "prompt": "Mood?"}
DAMAGED = {"name": "damaged", "type": "bool", "prompt": "Was anything damaged?"}


async def test_mcp_names_them_on_validate_and_on_submit(agent: Agent, host: str) -> None:
    first = await agent.call("submit", plan=plan(columns=[MOOD, DAMAGED]))
    assert first["archived"] == []

    checked = await agent.call("validate", plan=plan(columns=[DAMAGED]))
    assert checked["ok"] and checked["preview"]["will_archive"] == ["mood"]

    refused = await agent.refused("submit", plan=plan(columns=[DAMAGED]))
    assert "would archive 'mood'" in refused and "archive_unlisted" in refused
    still = await agent.call("validate", plan=plan(columns=[DAMAGED]))
    assert still["preview"]["will_archive"] == ["mood"]  # nothing changed

    done = await agent.call("submit", plan=plan(columns=[DAMAGED]), archive_unlisted=True)
    assert done["archived"] == ["mood"]


@pytest.mark.parametrize("run", [{"models": ["fake-model"]}, None], ids=["run", "no run"])
def test_odt_plan_names_them(
    data_dir: Path,
    folder: Path,
    host: str,
    capsys: pytest.CaptureFixture[str],
    run: dict[str, object] | None,
) -> None:
    both, one = folder / "both.json", folder / "one.json"
    both.write_text(json.dumps(plan(columns=[MOOD, DAMAGED], run=run)), encoding="utf-8")
    one.write_text(json.dumps(plan(columns=[DAMAGED], run=run)), encoding="utf-8")

    assert main(["plan", "submit", str(both)]) == 0
    assert "rchive" not in capsys.readouterr().out
    assert main(["plan", "validate", str(one)]) == 0
    assert "Not in the plan: 'mood'." in capsys.readouterr().out
    assert main(["plan", "submit", str(one)]) == 1
    assert "would archive 'mood'" in capsys.readouterr().err
    assert main(["plan", "submit", str(one), "--archive-unlisted"]) == 0
    assert "Archived, as the plan does not list them: 'mood'." in capsys.readouterr().out

    assert main(["plan", "validate", str(one)]) == 0
    assert "rchive" not in capsys.readouterr().out
    assert main(["plan", "submit", str(one), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["archived"] == []
