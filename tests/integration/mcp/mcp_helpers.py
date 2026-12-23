"""Calling a tool of the server, and what came back."""

from __future__ import annotations

import json
import time
from typing import Any

from mcp import Client
from mcp.server import MCPServer


class Agent:
    """The tools of one server, as a client sees them."""

    def __init__(self, server: MCPServer) -> None:
        self.server = server

    async def call(self, name: str, /, **arguments: Any) -> dict[str, Any]:
        async with Client(self.server, raise_exceptions=True) as client:
            result = await client.call_tool(name, arguments)
        assert not result.is_error, result.content
        value = json.loads(result.content[0].text)
        assert isinstance(value, dict)
        return value

    async def refused(self, name: str, /, **arguments: Any) -> str:
        """The message of a ``ToolError``."""
        async with Client(self.server, raise_exceptions=True) as client:
            result = await client.call_tool(name, arguments)
        assert result.is_error, result.content
        return str(result.content[0].text)


def plan(**changes: Any) -> dict[str, Any]:
    """A small synthetic plan; a key given as None is left out."""
    value: dict[str, Any] = {
        "planspec": 1,
        "name": "parcels",
        "data": {
            "records": [
                {"note": "the parcel arrived early"},
                {"note": "the box was torn"},
                {"note": "nothing to report"},
            ]
        },
        "columns": [
            {
                "name": "mood",
                "type": "category",
                "prompt": "What is the mood of the note?",
                "options": ["good", "bad"],
                "unsure": True,
            },
            {"name": "damaged", "type": "bool", "prompt": "Was anything damaged?"},
        ],
        "run": {"models": ["fake-model"]},
    } | changes
    return {key: item for key, item in value.items() if item is not None}


def wait_until(check: Any, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not check():
        assert time.monotonic() < deadline, "it did not happen in time"
        time.sleep(0.05)
