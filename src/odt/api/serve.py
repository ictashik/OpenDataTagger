"""``odt serve`` (§12): the web app, the API and the engine in one process."""

from __future__ import annotations

import argparse
import socket
import sys
from types import FrameType
from typing import Any

from odt.engine.health import is_loopback_url

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8600


def add_parser(subparsers: Any) -> None:
    """Register ``serve`` on the subparsers of ``odt``. ``args.func(args)`` runs it."""
    parser: argparse.ArgumentParser = subparsers.add_parser(
        "serve", help="run the web app and the engine"
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help=f"default {DEFAULT_HOST}")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"default {DEFAULT_PORT}")
    parser.set_defaults(func=run)


def run(args: argparse.Namespace) -> int:
    # Imported here: the other commands need none of the web server.
    import uvicorn

    from odt.api.app import create_app

    app = create_app()
    shown = f"[{args.host}]" if ":" in args.host else args.host
    url = f"http://{shown}:{args.port}"

    class Server(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets)
            if self.started:
                print(f"OpenDataTagger on {url}", file=sys.stderr, flush=True)
                if not is_loopback_url(url):
                    print(
                        "Other computers can reach this server over plain HTTP: anyone on the"
                        " way can read what is sent, the token included.",
                        file=sys.stderr,
                        flush=True,
                    )

        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            # Event streams never end by themselves, and the server waits for
            # open requests before it stops anything else.
            state = getattr(app.state, "odt", None)
            if state is not None:
                state.stopping.set()
            super().handle_exit(sig, frame)

    server = Server(
        uvicorn.Config(
            app,
            host=args.host,
            port=args.port,
            log_level="warning",
            access_log=False,
            timeout_graceful_shutdown=5,
        )
    )
    try:
        server.run()
    except KeyboardInterrupt:  # uvicorn raises the signal again once it has stopped
        pass
    return 0 if server.started else 1
