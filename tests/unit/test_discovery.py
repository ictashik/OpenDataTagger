"""A new command or a new route is a new module: nothing else is edited."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pytest

import odt.api
import odt.commands
from odt.api.app import create_app
from odt.testing.fake_server import FakeServer, _parser, build_server


def test_the_cli_registers_every_command_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "zz_made_up.py").write_text(
        "def register(subparsers):\n    subparsers.add_parser('made-up')\n"
    )
    monkeypatch.setattr(odt.commands, "__path__", [*odt.commands.__path__, str(tmp_path)])
    monkeypatch.delitem(sys.modules, "odt.commands.zz_made_up", raising=False)
    parser = argparse.ArgumentParser()

    odt.commands.register_all(parser.add_subparsers(dest="command"))

    assert parser.parse_args(["made-up"]).command == "made-up"
    sys.modules.pop("odt.commands.zz_made_up", None)


def test_the_app_includes_every_routes_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "routes_zz_made_up.py").write_text(
        "from fastapi import APIRouter\n"
        "router = APIRouter()\n\n"
        "@router.get('/made-up')\n"
        "def made_up() -> None:\n    return None\n"
    )
    monkeypatch.setattr(odt.api, "__path__", [*odt.api.__path__, str(tmp_path)])

    paths = list(create_app().openapi()["paths"])

    assert "/api/made-up" in paths
    assert paths.index("/api/projects") < paths.index("/api/made-up")
    sys.modules.pop("odt.api.routes_zz_made_up", None)


def test_the_fake_server_takes_a_reply_per_model() -> None:
    args = _parser().parse_args(["--reply", 'a={"answer": "x=1"}', "--reply", "b=no"])
    server = build_server(args)
    assert server.replies == {"a": '{"answer": "x=1"}', "b": "no"}
    assert server._reply_content({}, "a") == '{"answer": "x=1"}'
    assert server._reply_content({}, "c") == FakeServer().reply_content
