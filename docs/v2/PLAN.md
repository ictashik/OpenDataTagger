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
| M2 | Web cockpit and phone status | a tagging job is done end to end without the terminal, and watched from a phone | `v2` |
| M3 | Trust: gold set, Arena, cascade, consensus, verify | a model is chosen on measured accuracy | `v2` |
| M4 | Parity: images, make-and-check, RAG, graph view, MCP | nothing v1 does is missing | `v2` |
| M5 | Release | a stranger installs it in ten minutes | `v2` → `main` |

## Task board

Tasks in the same **wave** can run at the same time. A task starts only when everything it depends on is merged.

| ID | Task | Brief | Wave | Depends on | Status |
|---|---|---|---|---|---|
| T00 | Make the v1 test suite pass | [M0](plan/M0.md) | 0a | | merged |
| T01 | A failed call is not an answer | [M0](plan/M0.md) | 0b | T00 | todo |
| T02 | One run, one server and model | [M0](plan/M0.md) | 0c | T01 | todo |
| T03 | Opening a page starts nothing; live log; badge | [M0](plan/M0.md) | 0d | T02 | todo |
| T04 | Turn thinking off for tagging calls | [M0](plan/M0.md) | 0e | T03 | todo |
| T05 | Settings hardening | [M0](plan/M0.md) | 0b | T00 | todo |
| T06 | Stop tracking runtime data **(operator present)** | [M0](plan/M0.md) | 0f | T05 | todo |
| T07 | Small open issues | [M0](plan/M0.md) | 0b | T00 | todo |
| T10 | v2 scaffold, contracts, checks, CI | [M1](plan/M1.md) | 1a | | todo |
| T11 | Database | [M1](plan/M1.md) | 1b | T10 | todo |
| T12 | Domain: prompts, types, parsing | [M1](plan/M1.md) | 1b | T10 | todo |
| T13 | Providers and fake server | [M1](plan/M1.md) | 1b | T10 | todo |
| T14 | Scheduler | [M1](plan/M1.md) | 1b | T10 | todo |
| T15 | Dispatcher and run lifecycle | [M1](plan/M1.md) | 1c | T11–T14 | todo |
| T16 | CSV in, export out, v1 import | [M1](plan/M1.md) | 1c | T11, T12 | todo |
| T17 | CLI | [M1](plan/M1.md) | 1d | T15, T16 | todo |
| T18 | Resilience exit test | [M1](plan/M1.md) | 1e | T17 | todo |
| T19 | `odt bench` and fleet smoke test | [M1](plan/M1.md) | 1e | T17 | todo |
| T20 | API, auth, live events, `odt serve` | [M2](plan/M2.md) | 2a | T18 | todo |
| T21 | Web scaffold, tokens, shell, routes | [M2](plan/M2.md) | 2b | T20 | todo |
| T22 | Projects, upload, column editor | [M2](plan/M2.md) | 2c | T21 | todo |
| T23 | Run grid | [M2](plan/M2.md) | 2c | T21 | todo |
| T25 | Fleet page and machine lanes | [M2](plan/M2.md) | 2c | T21 | todo |
| T26 | Phone status and pairing | [M2](plan/M2.md) | 2c | T21 | todo |
| T24 | Inspector, review, keyboard, palette | [M2](plan/M2.md) | 2d | T23 | todo |
| T27 | Notifications and packaging | [M2](plan/M2.md) | 2e | T22–T26 | todo |
| T28 | End-to-end exit test | [M2](plan/M2.md) | 2f | T27 | todo |

M0 and M1 touch different trees (`AthensMT/` and `src/`), so **they can run in parallel**.
M3–M5 are outlines in [M3-M5.md](plan/M3-M5.md); the reviewer expands them into tasks before they start.

## Starting an agent session

**Open now:** T01, T05 and T07 (v1 fixes, base `main`) and T10 (v2 scaffold, base `v2`). T00 is merged.

Open a new session in the repository and paste one of these.

**Session A, the v1 fixes:**

> Run `git fetch origin`. Read AGENTS.md, docs/v2/RULES.md and docs/v2/PLAN.md from origin/v2
> (`git show origin/v2:<path>`), because the local copy may be old. Take tasks T01, T05 and T07. Claim each,
> then run one subagent per task in parallel, each in its own worktree and branch (RULES §9). One draft pull
> request per task. Read each diff and run its checks yourself before marking it ready. Do not merge.

**Session B, the v2 scaffold:**

> Run `git fetch origin`. Read AGENTS.md, docs/v2/RULES.md and docs/v2/PLAN.md from origin/v2
> (`git show origin/v2:<path>`), because the local copy may be old. Take task T10. Use subagents for the parts
> that do not depend on each other (RULES §9). Open a draft pull request when you claim it and mark it ready
> when the brief's acceptance criteria are met. Do not merge.

**After T10 merges**, one session can take T11, T12, T13 and T14 together: use the Session A text with those
numbers. The same works for any tasks in one wave.

T01 and T05 both edit `urls.py`, and T05 and T07 may both edit the README. Whichever merges second brings the
base in (RULES §6). Do not give T06 to an unattended session.

## Waiting on the operator

| What | Needed for |
|---|---|
| Licence decision (DESIGN D5) | M5; the README says "licence pending" until then |
| Router batch lane (a separate private plan) | T19 through the router; not needed to build or test ODT |
| Back up data files, then pull | T06 |
| Set `ODT_ALLOWED_HOSTS` on the v1 server before pulling | T05 |
