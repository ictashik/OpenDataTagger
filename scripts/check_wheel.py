#!/usr/bin/env python3
"""Install the wheel in an empty environment and reach the login page (T27).

    python scripts/check_wheel.py dist
    ODT_ADMIN_TOKEN=… python scripts/check_wheel.py --url http://127.0.0.1:8600

The first makes a venv in a temporary directory, installs the one wheel in the
folder, and starts its ``odt serve`` on a free loopback port with an empty data
directory. The second checks a server that is already running (the container).
Either way: load the page and its script, sign in, and read the project list.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

WAIT_S = 30.0


def fetch(url: str, **kwargs: object) -> tuple[str, str, str]:
    """``(body, content type, cookie)`` of a request that must succeed."""
    request = urllib.request.Request(url, **kwargs)  # type: ignore[arg-type]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=10) as response:
        cookie = (response.headers.get("Set-Cookie") or "").split(";")[0]
        return response.read().decode(), response.headers.get_content_type(), cookie


def check(base: str, token: str) -> None:
    deadline = time.monotonic() + WAIT_S
    while True:
        try:
            page, _, _ = fetch(f"{base}/login")
            break
        except (urllib.error.URLError, ConnectionError):
            if time.monotonic() > deadline:
                raise
            time.sleep(0.2)
    script = re.search(r'<script[^>]+src="(/assets/[^"]+)"', page)
    if 'id="root"' not in page or script is None:
        raise SystemExit("check_wheel: /login is not the web app")
    _, kind, _ = fetch(base + script[1])
    if "javascript" not in kind:
        raise SystemExit(f"check_wheel: the script came as {kind}")
    _, _, cookie = fetch(
        f"{base}/api/auth/login",
        data=json.dumps({"token": token}).encode(),
        headers={"Content-Type": "application/json"},
    )
    projects, _, _ = fetch(f"{base}/api/projects", headers={"Cookie": cookie})
    if json.loads(projects) != []:
        raise SystemExit("check_wheel: a new data directory already holds projects")


def install_and_check(folder: Path) -> None:
    (wheel,) = folder.resolve().glob("odt-*.whl")
    with tempfile.TemporaryDirectory(prefix="odt-wheel-") as scratch:
        venv = Path(scratch) / "venv"
        subprocess.run(["uv", "venv", "--quiet", str(venv)], check=True, cwd=scratch)
        python = str(venv / "bin" / "python")
        subprocess.run(
            ["uv", "pip", "install", "--quiet", "--python", python, str(wheel)],
            check=True,
            cwd=scratch,
        )
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        token = secrets.token_hex(24)
        environment = {name: value for name, value in os.environ.items() if name != "ODT_WEB_DIR"}
        environment |= {"ODT_DATA_DIR": f"{scratch}/data", "ODT_ADMIN_TOKEN": token}
        server = subprocess.Popen(
            [str(venv / "bin" / "odt"), "serve", "--port", str(port)],
            cwd=scratch,
            env=environment,
        )
        try:
            check(f"http://127.0.0.1:{port}", token)
        finally:
            server.terminate()
            server.wait(timeout=20)
    print(f"check_wheel: {wheel.name} installed in an empty environment serves the login page")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("folder", nargs="?", type=Path, help="the folder holding the wheel")
    parser.add_argument("--url", help="a running server; its token in ODT_ADMIN_TOKEN")
    args = parser.parse_args(argv)
    if (args.folder is None) == (args.url is None):
        parser.error("give a folder, or --url")
    if args.url:
        check(args.url.rstrip("/"), os.environ["ODT_ADMIN_TOKEN"])
        print(f"check_wheel: {args.url} serves the login page")
    else:
        install_and_check(args.folder)
    return 0


if __name__ == "__main__":
    sys.exit(main())
