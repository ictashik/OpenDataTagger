#!/usr/bin/env python3
"""Write the OpenAPI document of ``odt.api`` to a file, without starting a server.

``make api-types`` turns that file into the web app's TypeScript types.

What ``odt.api`` must export (T20)
----------------------------------
``odt.api.app.create_app()``: callable with no arguments, returns the FastAPI
application with every route registered. Calling it must have no side effects:
no database, token, engine lock or background task before the server starts
(do those in the lifespan). ``ODT_DATA_DIR`` points at an empty temporary
directory while this script runs.

While ``odt/api/`` holds no modules at all (before T20), the document is empty.

Usage: ``python scripts/dump_openapi.py OUTPUT.json``
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import pkgutil
import sys
import tempfile
from pathlib import Path
from typing import Any

EMPTY_DOCUMENT: dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "OpenDataTagger", "version": "0"},
    "paths": {},
}


class ContractError(Exception):
    """``odt.api`` exists but does not export what this script needs."""


def load_document(package: str = "odt.api") -> dict[str, Any] | None:
    """The OpenAPI document, or None when the API has not been written yet."""
    modules = [info.name for info in pkgutil.iter_modules(importlib.import_module(package).__path__)]
    if not modules:
        return None
    if "app" not in modules:
        raise ContractError(f"{package} has modules {sorted(modules)} but no app.py")
    create_app = getattr(importlib.import_module(f"{package}.app"), "create_app", None)
    if not callable(create_app):
        raise ContractError(f"{package}.app must define create_app()")
    document: dict[str, Any] = create_app().openapi()
    return document


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dump_openapi", description=(__doc__ or "").split("\n")[0])
    parser.add_argument("output", type=Path, help="file to write")
    args = parser.parse_args(argv)

    previous = os.environ.get("ODT_DATA_DIR")
    with tempfile.TemporaryDirectory(prefix="odt-openapi-") as scratch:
        # Never touch the operator's data directory, whatever create_app does.
        os.environ["ODT_DATA_DIR"] = scratch
        try:
            document = load_document()
        except ContractError as error:
            print(f"dump_openapi: {error}", file=sys.stderr)
            return 1
        finally:
            if previous is None:
                del os.environ["ODT_DATA_DIR"]
            else:
                os.environ["ODT_DATA_DIR"] = previous

    if document is None:
        print("dump_openapi: odt.api has no routes yet, writing an empty document")
        document = EMPTY_DOCUMENT
    args.output.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"dump_openapi: {len(document.get('paths', {}))} path(s) written to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
