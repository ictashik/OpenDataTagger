# ODT v2 developer entry points. Requires uv (https://docs.astral.sh/uv/).
# GNU Make 3.81 (macOS) compatible: no .ONESHELL, no target-specific variables.
# Every uv invocation passes --locked: a stale uv.lock fails the target instead
# of being silently rewritten, so a lock change is always a deliberate commit.

.PHONY: setup fmt lint type test e2e repo check api-types web-build web-check dist dist-check web-e2e

# Written by npm ci, so its age says whether node_modules matches the lock file.
WEB_MODULES := web/node_modules/.package-lock.json

$(WEB_MODULES): web/package.json web/package-lock.json
	cd web && npm ci --no-audit --no-fund
	touch $@

setup: $(WEB_MODULES)  ## install every dependency from uv.lock and web/package-lock.json
	uv sync --locked

fmt:  ## format and auto-fix (ruff)
	uv run --locked ruff format src tests scripts
	uv run --locked ruff check --fix src tests scripts

lint:  ## report lint problems (ruff)
	uv run --locked ruff check src tests scripts

type:  ## type-check (mypy, strict on src/odt)
	uv run --locked mypy src/odt

test:  ## run the unit and integration tests (pytest)
	uv run --locked pytest --ignore=tests/e2e

e2e:  ## run the end-to-end tests: real processes, about a minute
	uv run --locked pytest tests/e2e

repo:  ## repository hygiene check, invariant I7
	uv run --locked python scripts/check_repo.py

api-types: $(WEB_MODULES)  ## generate web/src/api/schema.d.ts from odt.api (starts no server)
	uv run --locked python scripts/dump_openapi.py web/openapi.json
	cd web && npm run api-types

web-build: api-types  ## build the web app into web/dist
	cd web && npm run build

web-check: api-types  ## lint, type-check, test and build the web app
	cd web && npm run lint
	cd web && npm run typecheck
	cd web && npm test
	cd web && npm run build
	cd web && npm run check-dist

dist: web-build  ## build the wheel, web app included, into dist/
	rm -f dist/odt-*.whl
	uv run --locked uv build --wheel --out-dir dist

dist-check: dist  ## install that wheel in an empty environment and reach the login page
	uv run --locked python scripts/check_wheel.py dist

check: lint type test e2e repo web-check  ## everything CI runs on a pull request to v2

# Not part of check: it needs a browser, once: cd web && npx playwright install chromium
web-e2e: web-build  ## the whole job in a browser, against odt serve and fake servers
	cd web && npm run e2e
