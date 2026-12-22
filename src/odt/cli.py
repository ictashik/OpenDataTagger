"""The ``odt`` command line entry point.

T10 only guarantees that the entry point exists and prints help.
T17 builds the real commands (DESIGN §12) on top of this parser.
"""

from __future__ import annotations

import argparse
from importlib.metadata import version

_DESCRIPTION = "OpenDataTagger v2: fill columns of a CSV using language models on your own machines."


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="odt", description=_DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"odt {version('odt')}")
    return parser


def main(argv: list[str] | None = None) -> int:
    # argv=None parses sys.argv[1:]; with no arguments the help text is printed.
    parser = build_parser()
    parser.parse_args(argv)
    parser.print_help()
    return 0
