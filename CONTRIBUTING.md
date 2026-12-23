# Contributing

This repository holds two programs: **v2**, the rebuild (`src/odt` and `web`),
and **v1**, the Django app people may already be running (`AthensMT/`, frozen;
`sd_server/` is its image server, unchanged). v2 replaces v1; see
[readme.md](readme.md) and [docs/v2/DESIGN.md](docs/v2/DESIGN.md).

Before you change anything, read, in this order:

1. [docs/v2/RULES.md](docs/v2/RULES.md) — branches, worktrees, claiming work,
   commits, pull requests. It applies in full to every change, whoever makes it.
2. [docs/v2/PLAN.md](docs/v2/PLAN.md) — the task board, and the briefs in
   [docs/v2/plan/](docs/v2/plan/). Take a task only when it is unclaimed and
   its dependencies are merged.
3. [docs/v2/DESIGN.md](docs/v2/DESIGN.md) — what is being built. §2 lists the
   invariants (I1–I8): a change that breaks one is rejected whatever else it
   does.

## Set up

You need [uv](https://docs.astral.sh/uv/), Node 22 and `make`. From the
repository root:

```bash
make setup      # installs every dependency from the lock files
make check      # everything CI runs; it must pass before you open a PR
```

`make check` runs, in order: ruff (`make lint`), mypy (`make type`), the Python
tests (`make test`, about two minutes), the end-to-end tests (`make e2e`, real
processes, about a minute), the repository hygiene check (`make repo`), and the
web app's lint, types, tests and build (`make web-check`).

Two more things, once each:

```bash
make web-e2e            # the browser tests; needs: cd web && npx playwright install chromium
make dist-check          # builds the wheel (make dist) and installs it in an empty environment
```

Tests never contact a real machine: they talk to the fake servers in
`src/odt/testing/` (a fake Ollama and fake router in `fake_server.py`, a fake
image server in `fake_sd.py`). Keep it that way. If you need the app running by
hand, use `scripts/e2e_server.py` or `odt serve` with `ODT_DATA_DIR` pointed at
a fresh temporary folder, and stop only what you started.

## Layout

| Path | What is there |
|---|---|
| `src/odt/` | the v2 program: `contracts.py` (the shared types), `cli.py`, `db/` (all SQL and migrations), `domain/` (pure: prompts, conditions, parsing), `providers/` (ollama, router, image server), `engine/` (scheduler, dispatcher, runs), `ingest/` (CSV in, export, v1 import), `api/` (the web API), `planspec/` and `mcp_server/` (agent access), `testing/` (the fake servers) |
| `web/` | the React app: `src/features/` one folder per screen, `src/api/` the generated client types |
| `tests/` | `unit/`, `integration/`, `e2e/`, `fixtures/` — synthetic data only |
| `docs/v2/` | DESIGN.md (the contracts), RULES.md (how to work), PLAN.md and `plan/` (the board and briefs), PLANSPEC.md, MCP.md |
| `AthensMT/`, `sd_server/` | v1. Read them as a reference; change neither from a v2 task |
| `scripts/` | the checks and the tools the checks use |

## Changing a contract

DESIGN §5–§12 (the database, the state machines, the prompt and answer types,
the Python contracts, the wire format, the router, the scheduler, the HTTP API
and the CLI) and the PlanSpec schema are contracts: clients and the v1 importer
depend on them. **Do not change one inside a task PR.** If the design is wrong,
silent or in the way:

1. Say so on the task's PR, or open an issue.
2. For a change you can spell out, open a `design/short-name` branch from
   `origin/v2` with the change to DESIGN.md (and the schema files it moves),
   and wait for it to be merged before the task that needs it.

RULES §5 lists what is never done in any PR; §7 is what to do when you are
blocked. A PR that breaks a rule is sent back unreviewed, so read the rules
before you open one, not after.

## Pull requests

- One task, one branch (`task/TNN`), one PR against `v2`. You do not merge it;
  the operator does.
- Commits: `type(scope): summary`, imperative, then a body saying why, then
  `Task: TNN`. Small commits that each make sense.
- New behaviour gets a test that **fails without the change**. An invariant gets
  a test whose name contains its number (`test_i1_…`).
- The PR description fills in the template, including what you did **not** do,
  and every command it claims works, with its output. "Works" without output
  does not count.
- The repository is public: no data, secrets, addresses, host names or user
  names in anything you push — code, commits, PR text or screenshots. Synthetic
  data only.
