# ODT v2 rebuild plan

What we are building is in [DESIGN.md](DESIGN.md). How to work is in [RULES.md](RULES.md).
Each task's full brief is in [plan/](plan/).

Only the reviewer edits the **Status** column: `todo` → `in review` → `merged` (or `blocked`).
Whether a task is already taken is decided by the branches on GitHub, not by this table (RULES §3).

## Milestones

| | Goal | Done when | Branch target |
|---|---|---|---|
| M0 | v1 stops producing wrong results | the reproduced bugs have tests and no longer occur | `main` |
| M1 | v2 engine and CLI | a 10,000-cell run survives a dead server and a restart, with nothing lost or invented | `v2` |
| Agent access | A local agent writes a [PlanSpec](PLANSPEC.md) and runs it (T31, T30) | opencode submits a job over local MCP and reads the results, with no web app | `v2` |
| M2 | Web cockpit and phone status | a tagging job is done end to end without the terminal, and watched from a phone | `v2` |
| M3 | Trust: gold set, Arena, cascade, consensus, verify | a model is chosen on measured accuracy | `v2` |
| M4 | Parity: images, make-and-check, RAG, graph view, MCP | nothing v1 does is missing | `v2` |
| M5 | Release | a stranger installs it in ten minutes | `v2` → `main` |

## Task board

Tasks in the same **wave** can run at the same time. A task starts only when everything it depends on is merged.

| ID | Task | Brief | Wave | Depends on | Status |
|---|---|---|---|---|---|
| T00 | Make the v1 test suite pass | [M0](plan/M0.md) | 0a | | merged |
| T01 | A failed call is not an answer | [M0](plan/M0.md) | 0b | T00 | in review |
| T02 | One run, one server and model | [M0](plan/M0.md) | 0c | T01 | todo |
| T03 | Opening a page starts nothing; live log; badge | [M0](plan/M0.md) | 0d | T02 | todo |
| T04 | Turn thinking off for tagging calls | [M0](plan/M0.md) | 0e | T03 | todo |
| T05 | Settings hardening | [M0](plan/M0.md) | 0b | T00 | in review |
| T06 | Stop tracking runtime data **(operator present)** | [M0](plan/M0.md) | 0f | T05 | todo |
| T07 | Small open issues | [M0](plan/M0.md) | 0b | T00 | merged |
| T10 | v2 scaffold, contracts, checks, CI | [M1](plan/M1.md) | 1a | | merged |
| T11 | Database | [M1](plan/M1.md) | 1b | T10 | todo |
| T12 | Domain: prompts, types, parsing | [M1](plan/M1.md) | 1b | T10 | todo |
| T13 | Providers and fake server | [M1](plan/M1.md) | 1b | T10 | todo |
| T14 | Scheduler | [M1](plan/M1.md) | 1b | T10 | todo |
| T15 | Dispatcher and run lifecycle | [M1](plan/M1.md) | 1c | T11–T14 | todo |
| T16 | CSV in, export out, v1 import | [M1](plan/M1.md) | 1c | T11, T12 | todo |
| T17 | CLI | [M1](plan/M1.md) | 1d | T15, T16 | todo |
| T18 | Resilience exit test | [M1](plan/M1.md) | 1e | T17 | todo |
| T19 | `odt bench` and fleet smoke test | [M1](plan/M1.md) | 1e | T17 | todo |
| T29 | Tighten the repo check and the lock file | [M1](plan/M1.md) | 1b | T10 | todo |
| T31 | PlanSpec compiler | [T31](plan/T31.md) | 1d | T12, T16 | todo |
| T30 | Local MCP server and `odt plan` | [T30](plan/T30.md) | 1e | T15, T16, T17, T31 | todo |
| T20 | API, auth, live events, `odt serve` | [M2](plan/M2.md) | 2a | T18 | todo |
| T21 | Web scaffold, tokens, shell, routes | [M2](plan/M2.md) | 2b | T20 | todo |
| T22 | Projects, upload, column editor | [M2](plan/M2.md) | 2c | T21 | todo |
| T23 | Run grid | [M2](plan/M2.md) | 2c | T21 | todo |
| T25 | Fleet page and machine lanes | [M2](plan/M2.md) | 2c | T21 | todo |
| T26 | Phone status and pairing | [M2](plan/M2.md) | 2c | T21 | todo |
| T24 | Inspector, review, keyboard, palette | [M2](plan/M2.md) | 2d | T23 | todo |
| T27 | Notifications and packaging | [M2](plan/M2.md) | 2e | T22–T26 | todo |
| T28 | End-to-end exit test | [M2](plan/M2.md) | 2f | T27 | todo |
| T32 | Trust groundwork: votes, gold, engine seam | [M3](plan/M3.md) | 3a | T15, T17, T20 | todo |
| T33 | Gold set and Arena | [M3](plan/M3.md) | 3b | T32 | todo |
| T34 | Cascade, consensus, verify *(optional)* | [M3](plan/M3.md) | 3b | T32 | todo |
| T35 | Gold labelling and Arena screens | [M3](plan/M3.md) | 3c | T22, T23, T24, T33 | todo |
| T37 | PlanSpec and MCP: quality, gold *(optional)* | [M3](plan/M3.md) | 3c | T30, T31, T33, T34 | todo |
| T36 | Quality settings and votes on screen *(optional)* | [M3](plan/M3.md) | 3d | T34, T35 | todo |
| T40 | Parity groundwork | [M4](plan/M4.md) | 4a | T21, T32 | todo |
| T41 | Image generation | [M4](plan/M4.md) | 4b | T40 | todo |
| T43 | Reference documents | [M4](plan/M4.md) | 4b | T35, T40 | todo |
| T45 | Graph view | [M4](plan/M4.md) | 4b | T35, T40 | todo |
| T46 | Small parity: counts, XLSX, v1 config, totals | [M4](plan/M4.md) | 4b | T25, T30, T35, T40 | todo |
| T42 | Gallery and image settings | [M4](plan/M4.md) | 4c | T35, T41 | todo |
| T47 | Models page | [M4](plan/M4.md) | 4c | T35, T41 | todo |
| T44 | Image inputs, make-and-check *(optional)* | [M4](plan/M4.md) | 4c | T41 | todo |
| T48 | Night shift *(optional)* | [M4](plan/M4.md) | 4c | T35, T40 | todo |
| T49 | PlanSpec and MCP: M4 keys *(optional)* | [M4](plan/M4.md) | 4d | T30, T31, T41, T43 | todo |
| T50 | Docs, demo, upgrade notes | [M5](plan/M5.md) | 5a | T28 | todo |
| T51 | Security review | [M5](plan/M5.md) | 5a | T28, T30 | todo |
| T52 | Install rehearsal | [M5](plan/M5.md) | 5b | T27, T50 | todo |

M0 and M1 touch different trees (`AthensMT/` and `src/`), so **they can run in parallel**.
A short night builds the required tasks first and the ones marked *optional* after them. Where a brief says
two tasks edit the same files, they run one after the other even if the waves would allow both.

## Starting an agent session

**Open now:** the review fixes on PRs #24 (T01) and #25 (T05), and T11, T12, T13, T14 and T29 on `v2`.
T00, T07 and T10 are merged.

**Session A, the review fixes** (the session that wrote them, or a new one):

> Run `git fetch origin`. Read docs/v2/RULES.md from origin/v2 (`git show origin/v2:<path>`). Read the review
> comments on PRs #24 and #25 (`gh pr view N --comments`) and fix every finding, one subagent per PR, each in
> its own worktree. Merge `main` into each branch first, with the command in RULES §6. Add a test for each
> finding that fails without its fix. Answer each finding, then comment READY FOR REVIEW. Do not merge.

**Session B, the v2 parts:**

> Run `git fetch origin`. Read AGENTS.md, docs/v2/RULES.md and docs/v2/PLAN.md from origin/v2
> (`git show origin/v2:<path>`), because the local copy may be old. Take tasks T11, T12, T13, T14 and T29.
> Claim each, then run one subagent per task in parallel, each in its own worktree and branch (RULES §9). One
> draft pull request per task. Read each diff and run `make check` on it yourself before marking it ready.
> Do not merge.

**After T01 merges:** T02, T03 and T04, one at a time, because they edit the same files. T06 waits for T05 and
for the operator.

## Waiting on the operator

| What | Needed for |
|---|---|
| Licence decision (DESIGN D5) | M5; the README says "licence pending" until then |
| Router batch lane (a separate private plan) | T19 through the router; not needed to build or test ODT |
| Back up data files, then pull | T06 |
| Set `ODT_ALLOWED_HOSTS` on the v1 server before pulling | T05 |
| Add the MCP server to opencode and try it (steps in the T30 PR) | T30 |
| Confirm or change decisions D6–D12 (DESIGN §16) | M3, M4 |
