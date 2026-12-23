"""The MCP tool list against DESIGN §18, and its two promises that hold by
construction: people-only work (hosts, trust, drain, hours, deletion) has no
tool (D12), and the server makes no network request of its own. The exact
list is also pinned by ``tests/integration/mcp/test_mcp.py``; if this test
fails, DESIGN §18 changed and the two lists must be updated together."""

from __future__ import annotations

import asyncio
import json
import socket

import pytest
from mcp import Client

from odt.mcp_server.server import build_server

#: DESIGN §18's table, plus the arena pair that §21 and §26 added.
DESIGN_TOOLS = {
    "capabilities",
    "models",
    "validate",
    "submit",
    "projects",
    "runs",
    "status",
    "summary",
    "results",
    "pause",
    "resume",
    "stop",
    "retry_failed",
    "export",
    "arena",
    "arena_report",
}

#: D12: MCP has no tool for hosts, trust, hours or deletion.
PEOPLE_ONLY = ("host", "trust", "drain", "hours", "delete", "remove")


@pytest.fixture
def server(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ODT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return build_server(cwd=tmp_path)


def test_the_tool_list_is_exactly_what_the_design_says(server) -> None:
    async def listed() -> set[str]:
        async with Client(server) as client:
            tools = await client.list_tools()
            return {tool.name for tool in tools.tools}

    assert asyncio.run(listed()) == DESIGN_TOOLS


def test_there_is_no_tool_for_peoples_work(server) -> None:
    async def listed() -> list[str]:
        async with Client(server) as client:
            return [tool.name for tool in (await client.list_tools()).tools]

    for name in asyncio.run(listed()):
        assert not any(word in name for word in PEOPLE_ONLY), name


def test_reading_and_writing_the_database_needs_no_network(
    server, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D12: no network requests. The tools open the database and read files;
    an internet socket that refuses everything changes nothing about them.
    (Unix sockets stay: the event loop itself uses a socketpair.)"""
    real_init = socket.socket.__init__

    def no_internet_socket(self: socket.socket, *args, **kwargs) -> None:
        family = args[0] if args else kwargs.get("family", socket.AF_INET)
        if family in (socket.AF_INET, socket.AF_INET6):
            raise AssertionError("the MCP server tried to open an internet socket")
        real_init(self, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "__init__", no_internet_socket)

    async def work() -> None:
        async with Client(server) as client:
            told = await client.call_tool("capabilities", {})
            assert not told.is_error
            models = await client.call_tool("models", {})
            assert not models.is_error
            projects = await client.call_tool("projects", {})
            assert not projects.is_error
            runs = await client.call_tool("runs", {})
            assert not runs.is_error

    asyncio.run(work())


def test_results_never_hold_an_address_or_the_data_dir(
    server, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """§18: results never contain a host address, a token or the data
    directory's path. The wait reasons are scrubbed (``reads.scrub``)."""
    from odt.db import repo_fleet
    from odt.engine import open_database

    async def work() -> None:
        # A host whose address would show up if it were ever quoted.
        conn = open_database(tmp_path / "data")
        try:
            repo_fleet.add_host(conn, "local", "ollama", "http://example.invalid:11434", {})
        finally:
            conn.close()
        async with Client(server) as client:
            models = await client.call_tool("models", {})
            assert not models.is_error
            said = models.content[0].text
            assert "example.invalid" not in said
            assert "11434" not in said
            assert str(tmp_path) not in said
            assert json.loads(said)  # it is JSON

    asyncio.run(work())
