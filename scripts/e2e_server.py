#!/usr/bin/env python3
"""The servers the end-to-end tests talk to (T28). Loopback only.

    ODT_E2E_PORT=48650 ODT_E2E_TOKEN=… python scripts/e2e_server.py

Starts ``odt serve`` on an empty data directory, two fake Ollama servers and a
fake image server, on the port and the three after it: the first Ollama answers
at once with the model ``tiny:1b``, the second slowly with ``slow:7b``, so that a
run lasts long enough to be paused; the image server draws made-up pictures with
``fake/pictures`` and ``fake/sketches``. Stops everything, and removes the data,
when told to stop.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def main() -> int:
    port = int(os.environ.get("ODT_E2E_PORT", "48650"))
    token = os.environ["ODT_E2E_TOKEN"]
    data = tempfile.mkdtemp(prefix="odt-e2e-")
    environment = {name: value for name, value in os.environ.items() if not name.startswith("ODT_")}
    environment |= {"ODT_DATA_DIR": data, "ODT_ADMIN_TOKEN": token}
    fake = [sys.executable, "-m", "odt.testing.fake_server", "--mode", "ollama", "--honour-schema"]
    commands = [
        [*fake, "--port", str(port + 1), "--model", "tiny:1b", "--delay", "0.05"],
        [*fake, "--port", str(port + 2), "--model", "slow:7b", "--delay", "0.8"],
        [
            *[sys.executable, "-m", "odt.testing.fake_sd", "--port", str(port + 3)],
            *["--delay", "0.1", "--model", "fake/pictures", "--model", "fake/sketches"],
        ],
        [sys.executable, "-m", "odt.cli", "serve", "--port", str(port)],
    ]
    children: list[subprocess.Popen[bytes]] = []

    def stop(*_: object) -> None:
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        children = [subprocess.Popen(command, env=environment) for command in commands]
        while all(child.poll() is None for child in children):
            time.sleep(0.2)
        print("e2e_server: a server stopped by itself", file=sys.stderr)
        return 1
    finally:
        for child in children:
            child.terminate()
        for child in children:
            child.wait(timeout=20)
        shutil.rmtree(data, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
