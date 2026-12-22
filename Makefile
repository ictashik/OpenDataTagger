# ODT v2 developer entry points. Requires uv (https://docs.astral.sh/uv/).
# GNU Make 3.81 (macOS) compatible: no .ONESHELL, no target-specific variables.
# Every uv invocation passes --locked: a stale uv.lock fails the target instead
# of being silently rewritten, so a lock change is always a deliberate commit.

.PHONY: setup fmt lint type test repo check

setup:  ## create .venv and install every dependency from uv.lock
	uv sync --locked

fmt:  ## format and auto-fix (ruff)
	uv run --locked ruff format src tests scripts
	uv run --locked ruff check --fix src tests scripts

lint:  ## report lint problems (ruff)
	uv run --locked ruff check src tests scripts

type:  ## type-check (mypy, strict on src/odt)
	uv run --locked mypy src/odt

test:  ## run the test suite (pytest)
	uv run --locked pytest

repo:  ## repository hygiene check, invariant I7
	uv run --locked python scripts/check_repo.py

check: lint type test repo  ## everything CI runs on a pull request to v2
