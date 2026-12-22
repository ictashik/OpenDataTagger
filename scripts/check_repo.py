#!/usr/bin/env python3
"""Repository hygiene check for invariant I7 (docs/v2/DESIGN.md §2).

I7: nothing site-specific — addresses, host names, user names, keys — is in the
repository. This script examines TRACKED files only (``git ls-files -z``, run
with the repository root as cwd) whose path is under ``src/``, ``web/``,
``tests/``, ``docs/``, ``scripts/`` or is a top-level file of the repository
root. ``AthensMT/`` and ``sd_server/`` are v1 trees and are never scanned.

A file fails the check when:

1. it contains a private-network IPv4 address: the 10/8, 172.16/12 and
   192.168/16 ranges. Loopback (127/8) is explicitly allowed. The
   dotted-quad matcher has look-around guards, so a match must be a complete
   dotted quad that is not embedded in a longer dotted number: version strings
   such as 1.2.3.4.5 never match, and only quads whose octets are all within
   0-255 count as addresses.
2. it contains a key or token pattern. The list is deliberately small:

   * ``-----BEGIN ... PRIVATE KEY-----`` — OpenSSH and TLS private key blocks;
   * ``AKIA`` followed by 16 uppercase-alphanumeric characters — AWS access
     key ids;
   * the GitHub token prefixes ``ghp_``, ``gho_``, ``ghu_``, ``ghs_`` and
     ``github_pat_``, each followed by a run of 20 or more word characters;
   * a conservative secret-looking assignment: one of the words ``api_key``,
     ``apikey``, ``secret``, ``token``, ``password`` (case-insensitive) as
     part of the assigned name — the word may sit inside a longer name such
     as SECRET_KEY, OPENAI_API_KEY, DB_PASSWORD or AUTH_TOKEN — followed by
     an assignment operator and a quoted value of 16 or more characters.

   Every pattern here is written so that it does NOT match this script's own
   source; no complete bad value ever appears in this file. For the same
   reason (the bootstrap trap), ``tests/unit/test_check_repo.py`` builds every
   bad string programmatically from parts.
3. its name ends in ``.csv`` or ``.sqlite3``, or it is an environment file
   (ends in ``.env``, as ``prod.env`` does, or starts with ``.env.``, as
   ``.env.local`` does), and it is not under ``tests/fixtures/``. That exemption
   is for the extension rule only: the address and key content rules still
   apply to ``tests/`` and ``docs/`` and the other scanned trees. Extension
   violations are reported at line 0.

Files that are not valid UTF-8 are scanned leniently (invalid bytes become
U+FFFD); only files that look binary — they contain a NUL byte — are skipped.

Usage: ``python scripts/check_repo.py [REPO_ROOT]`` — REPO_ROOT defaults to
the current directory. Exit status: 0 clean, 1 violations found, 2 usage
error (not a git repository, no such directory, git unavailable).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

# Trees whose tracked files are scanned, plus top-level files of the root.
SCAN_PREFIXES = ("src/", "web/", "tests/", "docs/", "scripts/")
# The only place data-like files such as .csv may be committed.
DATA_EXEMPT_PREFIX = "tests/fixtures/"
# Extensions that must never be committed outside the exemption above.
DISALLOWED_EXTENSIONS = (".csv", ".sqlite3")
# Environment files: any name ending in ".env" (prod.env, .env), or starting
# with ".env." (.env.local). A strict superset of the old endswith(".env").
ENV_SUFFIX = ".env"
ENV_PREFIX = ".env."

# A complete dotted quad, not embedded in a longer dotted number: the guards
# reject anything preceded or followed by a word character or a dot.
_IPV4_QUAD = re.compile(r"(?<![\w.])(\d{1,3}(?:\.\d{1,3}){3})(?![\w.])")

# Content patterns: (compiled regex, reason printed with the violation).
CONTENT_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # OpenSSH and TLS private key blocks.
    (re.compile(r"-----BEGIN[ A-Z]*PRIVATE KEY-----"), "private key block"),
    # AWS access key ids: the fixed prefix plus 16 uppercase alphanumerics.
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS access key id"),
    # GitHub tokens: ghp_, gho_, ghu_, ghs_ and github_pat_ prefixes, each
    # followed by a run of 20 or more word characters.
    (re.compile(r"\b(?:gh[pous]_|github_pat_)[A-Za-z0-9_]{20,}\b"), "GitHub token"),
    # A conservative secret-looking assignment, e.g. password = "long value".
    # The surrounding [\w-]* runs let the keyword sit inside a longer name:
    # SECRET_KEY, OPENAI_API_KEY, DB_PASSWORD, AUTH_TOKEN and the like.
    (
        re.compile(
            r"(?i)\b[\w-]*(?:api[_-]?key|secret|token|password)[\w-]*"
            r"\s*[:=]\s*['\"][^'\"]{16,}['\"]"
        ),
        "secret-looking assignment",
    ),
]


def _is_private_ipv4(quad: str) -> bool:
    """True for the RFC1918 ranges 10/8, 172.16/12 and 192.168/16.

    Quads with an octet above 255 are not addresses at all (they are version
    strings) and are never flagged. Loopback is not in the fail list, so it is
    allowed, as the brief requires.
    """
    octets = [int(part) for part in quad.split(".")]
    if any(part > 255 for part in octets):
        return False
    first, second = octets[0], octets[1]
    return first == 10 or (first == 172 and 16 <= second <= 31) or (first == 192 and second == 168)


def scan_text(path: str, text: str) -> list[str]:
    """Content violations in one file, as ``path:line: reason`` lines.

    Pure function: no filesystem or git access. Callers skip binary files
    (those containing a NUL byte) and hand over every other file's text,
    decoded leniently when it is not valid UTF-8.
    """
    violations: list[str] = []
    for match in _IPV4_QUAD.finditer(text):
        if _is_private_ipv4(match.group(1)):
            line = text.count("\n", 0, match.start()) + 1
            violations.append(f"{path}:{line}: private-network IPv4 address")
    for pattern, reason in CONTENT_PATTERNS:
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            violations.append(f"{path}:{line}: {reason}")
    return violations


def extension_violation(path: str) -> str | None:
    """The extension rule as a ``path:0: reason`` line, or None.

    Pure function. ``tests/fixtures/`` is exempt; ``AthensMT/`` needs no
    exemption here because the scope rule in main() never scans that tree.
    Environment files count too: a name ending in ``.env`` (``prod.env``,
    ``.env``) or starting with ``.env.`` (``.env.local``).
    """
    if path.startswith(DATA_EXEMPT_PREFIX):
        return None
    name = path.rsplit("/", 1)[-1].lower()
    if name.endswith(ENV_SUFFIX) or name.startswith(ENV_PREFIX):
        return f"{path}:0: disallowed file type (.env)"
    for ext in DISALLOWED_EXTENSIONS:
        if name.endswith(ext):
            return f"{path}:0: disallowed file type ({ext})"
    return None


def is_in_scope(path: str) -> bool:
    """True for paths the rules apply to: the five trees, or root-level files."""
    return path.startswith(SCAN_PREFIXES) or "/" not in path


def tracked_files(repo_root: Path) -> list[str] | None:
    """Tracked file paths (NUL-separated), or None when git fails."""
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )
    except OSError:
        return None
    if proc.returncode != 0:
        return None
    names = proc.stdout.decode("utf-8", errors="surrogateescape").split("\0")
    return [name for name in names if name]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="check_repo",
        description="Repository hygiene check for invariant I7 (see the module docstring).",
    )
    parser.add_argument(
        "repo_root",
        nargs="?",
        default=None,
        help="repository root to check (default: the current directory)",
    )
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root) if args.repo_root else Path.cwd()
    repo_root = repo_root.resolve()
    if not repo_root.is_dir():
        print(f"check_repo: no such directory: {repo_root}", file=sys.stderr)
        return 2

    files = tracked_files(repo_root)
    if files is None:
        print("check_repo: not a git repository, or git is unavailable", file=sys.stderr)
        return 2

    violations: list[str] = []
    scanned = 0
    for path in files:
        if not is_in_scope(path):
            continue
        scanned += 1
        violation = extension_violation(path)
        if violation is not None:
            violations.append(violation)
        try:
            data = (repo_root / path).read_bytes()
        except OSError:
            continue  # unreadable: skipped gracefully
        if b"\x00" in data:
            continue  # binary: skipped, as undecodable files were before
        # Not every text file is UTF-8: decode leniently (invalid bytes
        # become U+FFFD) so e.g. a latin-1 file is still scanned.
        violations.extend(scan_text(path, data.decode("utf-8", errors="replace")))

    for line in violations:
        print(line)
    if violations:
        print(f"check_repo: {len(violations)} violation(s) in {scanned} in-scope file(s)")
        return 1
    print(f"check_repo: clean, {scanned} in-scope file(s) scanned")
    return 0


if __name__ == "__main__":
    sys.exit(main())
