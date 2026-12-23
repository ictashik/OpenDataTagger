# Handoff, 23 December 2026 (second)

The build was stopped on the owner's request while T49, T50 and T51 were in progress. Nothing is running.

## Where everything is

| | |
|---|---|
| All of M4 except T49 (T40–T48), the landing page, the licence | branch `integration/m4`, not yet merged into `v2` |
| T49, PlanSpec and MCP M4 keys | branch `task/T49`, draft PR #85, part done |
| T50, docs, demo, upgrade notes | branch `task/T50`, draft PR #76; only the landing page and licence are done |
| T51, security review | branch `task/T51`, claim only, no PR |
| T52, install rehearsal | not claimed |

`integration/m4` stacks one branch and PR per task (#71, #75–#84).

## What was verified

On `integration/m4` at `9062736`: `make check` (1,601 Python tests, the end-to-end test, 281 web tests) and
`make web-e2e` (16 browser tests) passed. Later commits change only this file.

On `task/T49` at `bfba6d4`: lint and types clean, the PlanSpec and MCP tests pass (246). The full
`make check` has not been run.

## What is left, in order

1. **T49:** add `run.schedule` (PR #83 lists what it needs), run `make check`, write up the differences from
   the design, review, mark ready, stack on `integration/m4`.
2. **T50:** `CONTRIBUTING.md`, `demo/`, `docs/v2/UPGRADE.md` (say to back up a v2 data folder first:
   migration 0005 rebuilds `hosts`), walk the M4 parity table, add M4 to `readme.md`, and reword
   `docs/v2/README.md`, which still calls v2 unreleased.
3. **T51:** as [M5.md](plan/M5.md).
4. **T52:** after T50.
5. Update [PLAN.md](PLAN.md): the statuses, and DESIGN §16 D6–D12 are accepted, not waiting.
6. Roll-up PR from `integration/m4` into `v2`, merged with a **merge commit, not squash**, once checks and CI
   pass. The owner has agreed to this.
7. Merge `v2` into `main` once M5 passes (also agreed). CI must run on pull requests to `main`.
8. Set the version (0.1.0 today; 2.0.0 proposed, not yet confirmed) and publish a GitHub release with the
   installable package.

## How far to trust it

- One small trial of an earlier build (text columns, 12 synthetic rows) ran on real Ollama servers without
  failures. Image generation, reference lookups, the Models page and the router have only run against fake
  servers.
- Most PRs were checked only by the agent that wrote them, then by the combined test runs. No person has
  reviewed any of it.

## Known gaps

- Approving a picture cannot undo an earlier choice without a contract change, and a small race is left
  between the gallery's re-read and its accept.
- Reference indexing follows the project's machines, not a run's narrowing (DESIGN §23).
- A machine reached through a tunnel looks like this computer: `this_computer` in a plan includes it, and the
  Models page shows this computer's hardware and "fits" column for it.
- The picture check and image inputs have no screen or command; they are set through a plan (T49), a config
  upload or the API.
- The earlier gaps still hold: a host that fails instantly can cost a cell two of its three tries; arrow keys
  in the run grid need a click first; `odt bench` has only run against fake servers.

## Rules

Follow [RULES.md](RULES.md). Merge with `git -c core.hooksPath=/dev/null merge`. Never `git pull`.
