"""Invariant I7 tests for scripts/check_repo.py (docs/v2/DESIGN.md §2).

The bootstrap trap: this file lives under tests/, a tree the checker scans.
Every bad string (private-network address, key or token pattern) is therefore
built programmatically from parts — never written as a literal — so that the
checker passes on this very file. Synthetic identity and data only.
"""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECK_REPO = REPO_ROOT / "scripts" / "check_repo.py"

# Hermetic git environment for the throwaway repositories: no global or system
# config, so a synthetic identity below is the only identity that exists.
GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def run_checker(root: Path) -> subprocess.CompletedProcess[str]:
    """Run the checker as a subprocess against root; return the process."""
    return subprocess.run(
        [sys.executable, str(CHECK_REPO), str(root)],
        capture_output=True,
        text=True,
        check=False,
    )


def make_repo(root: Path) -> None:
    """Initialise a throwaway git repository."""
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "init", "--quiet"], cwd=root, check=True, capture_output=True, env=GIT_ENV
    )


def commit(root: Path, *paths: str) -> None:
    """Stage the named paths and commit them with a synthetic identity."""
    subprocess.run(
        ["git", "add", "--", *paths], cwd=root, check=True, capture_output=True, env=GIT_ENV
    )
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--quiet",
            "-m",
            "test",
        ],
        cwd=root,
        check=True,
        capture_output=True,
        env=GIT_ENV,
    )


def write(root: Path, rel: str, text: str) -> None:
    """Write a text file inside the throwaway repository."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_i7_check_repo_passes_on_this_repository() -> None:
    """The invariant's own test: the checker is clean on the real repository."""
    proc = run_checker(REPO_ROOT)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_i7_flags_private_ipv4(tmp_path: Path) -> None:
    """Private-range addresses fail; loopback, public and out-of-range pass."""
    root = tmp_path / "repo"
    make_repo(root)

    bad_ip = ".".join(("10", "1", "2", "3"))
    range_ip = ".".join(("172", "20", "0", "1"))
    home_ip = ".".join(("192", "168", "0", "1"))
    write(root, "src/thing.py", f"A = '{bad_ip}'\nB = '{range_ip}'\nC = '{home_ip}'\n")

    loopback = ".".join(("127", "0", "0", "1"))
    version = ".".join(("1", "2", "3", "4"))
    outside = ".".join(("172", "32", "5", "4"))  # 172.32 is outside 172.16/12
    write(
        root,
        "src/ok.py",
        f"LOOP = '{loopback}'\nV = '{version}'\nO = '{outside}'\nH = 'localhost'\n",
    )

    commit(root, "src/thing.py", "src/ok.py")
    proc = run_checker(root)
    assert proc.returncode == 1
    assert "src/thing.py:1: private-network IPv4 address" in proc.stdout
    assert "src/thing.py:2: private-network IPv4 address" in proc.stdout
    assert "src/thing.py:3: private-network IPv4 address" in proc.stdout
    assert "src/ok.py" not in proc.stdout


def test_i7_flags_key_patterns(tmp_path: Path) -> None:
    """Assembled AWS id, GitHub token, private key block and secret all fail."""
    root = tmp_path / "repo"
    make_repo(root)

    akia = "AKIA" + "B" * 16
    gh_token = "ghp_" + "0123456789abcdef" * 3  # 48 word characters after the prefix
    pat_token = "github_pat_" + "A" * 20
    key_block = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"
    keyword = "password"
    long_value = "0123456789abcDEF" * 2  # 32 characters
    secret_line = f'{keyword} = "{long_value}"'

    write(
        root, "src/keys.py", "\n".join([akia, gh_token, pat_token, key_block, secret_line]) + "\n"
    )
    # Prefixes without the required run, and a short quoted value, must pass.
    write(root, "src/innocent.py", "PREFIX = 'ghp_'\nSHORT = 'tiny'\n")

    commit(root, "src/keys.py", "src/innocent.py")
    proc = run_checker(root)
    assert proc.returncode == 1
    assert "src/keys.py:1: AWS access key id" in proc.stdout
    assert "src/keys.py:2: GitHub token" in proc.stdout
    assert "src/keys.py:3: GitHub token" in proc.stdout
    assert "src/keys.py:4: private key block" in proc.stdout
    assert "src/keys.py:5: secret-looking assignment" in proc.stdout
    assert "src/innocent.py" not in proc.stdout


def test_i7_flags_disallowed_extensions(tmp_path: Path) -> None:
    """Tracked .csv/.sqlite3/.env fail at line 0 outside tests/fixtures/."""
    root = tmp_path / "repo"
    make_repo(root)

    write(root, "src/data.csv", "a,b\n1,2\n")
    write(root, "src/db.sqlite3", "")
    write(root, "src/.env", "")
    write(root, "src/ok.py", "x = 1\n")
    commit(root, "src/data.csv", "src/db.sqlite3", "src/.env", "src/ok.py")

    proc = run_checker(root)
    assert proc.returncode == 1
    assert "src/data.csv:0: disallowed file type (.csv)" in proc.stdout
    assert "src/db.sqlite3:0: disallowed file type (.sqlite3)" in proc.stdout
    assert "src/.env:0: disallowed file type (.env)" in proc.stdout
    assert "src/ok.py" not in proc.stdout

    # The same .csv under tests/fixtures/ is exempt for the extension rule...
    write(root, "tests/fixtures/sample.csv", "a,b\n1,2\n")
    commit(root, "tests/fixtures/sample.csv")
    proc = run_checker(root)
    assert proc.returncode == 1
    assert "tests/fixtures/sample.csv" not in proc.stdout

    # ...but the content rules still apply there: a private address fails.
    bad_ip = ".".join(("10", "9", "9", "9"))
    write(root, "tests/fixtures/bad.csv", f"x\n{bad_ip}\n")
    commit(root, "tests/fixtures/bad.csv")
    proc = run_checker(root)
    assert proc.returncode == 1
    assert "tests/fixtures/bad.csv:2: private-network IPv4 address" in proc.stdout


def test_i7_ignores_v1_trees(tmp_path: Path) -> None:
    """AthensMT/ and sd_server/ are never scanned, for any rule."""
    root = tmp_path / "repo"
    make_repo(root)

    bad_ip = ".".join(("10", "2", "0", "1"))
    write(root, "AthensMT/settings.py", f"ALLOWED = ['{bad_ip}']\n")
    write(root, "AthensMT/data.csv", "a,b\n1,2\n")
    write(root, "sd_server/serve.py", f"H = '{bad_ip}'\n")
    commit(root, "AthensMT/settings.py", "AthensMT/data.csv", "sd_server/serve.py")

    proc = run_checker(root)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_i7_flags_top_level_file(tmp_path: Path) -> None:
    """A top-level file of the repository root is in scope."""
    root = tmp_path / "repo"
    make_repo(root)

    home_ip = ".".join(("192", "168", "0", "1"))
    write(root, "NOTES.md", f"host = {home_ip}\n")
    commit(root, "NOTES.md")

    proc = run_checker(root)
    assert proc.returncode == 1
    assert "NOTES.md:1: private-network IPv4 address" in proc.stdout


def test_i7_ignores_untracked_files(tmp_path: Path) -> None:
    """Only tracked files are examined."""
    root = tmp_path / "repo"
    make_repo(root)

    write(root, "src/ok.py", "x = 1\n")
    commit(root, "src/ok.py")

    bad_ip = ".".join(("10", "3", "3", "3"))
    write(root, "scratch.py", f"H = '{bad_ip}'\n")  # left untracked on purpose
    write(root, "src/stray.csv", "a,b\n")  # untracked: not a violation either

    proc = run_checker(root)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_i7_errors_on_non_repository(tmp_path: Path) -> None:
    """A directory that is not a git repository is a usage error (exit 2)."""
    plain = tmp_path / "plain"
    plain.mkdir()
    proc = run_checker(plain)
    assert proc.returncode == 2
    assert "check_repo" in proc.stderr
