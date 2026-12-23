# Handoff, 23 December 2026

The build was stopped on the owner's request. Nothing is running. 35 of the 49 tasks on [PLAN.md](PLAN.md)
are built.

## Where everything is

| | |
|---|---|
| v1 fixes (M0) | merged into `main` (#51) |
| v2, everything finished | branch `integration/v2`, one roll-up PR into `v2` |
| Unfinished M4 groundwork (T40) | branch `task/T40`, draft PR. **Do not merge** |

`integration/v2` stacks one branch and PR per task, because nothing was merged into `v2` while building.

## Merging

1. Merge the roll-up PR with a **merge commit, not squash**. The stacked PRs then close as merged.
2. Bring `main` into `v2` afterwards. One conflict is expected, in `.gitignore`: both sides added the same
   three data-file lines; keep one copy.

## Running it

```bash
make setup && make check            # Python, web, the resilience test
cd web && npx playwright install chromium && cd ..
make web-e2e                        # the whole job in a browser, computer and phone
uv run odt host add local http://127.0.0.1:11434 --kind ollama
uv run odt serve                    # web app and engine, http://127.0.0.1:8600
```

The sign-in token is printed at start and kept in the data directory. For opencode, see [MCP.md](MCP.md).

## What is built

| Milestone | State |
|---|---|
| M0 v1 fixes | done, merged |
| M1 engine and CLI | done (T10–T19, T29) |
| M2 web and phone | done (T20–T28) |
| PlanSpec and local MCP server | done (T31, T30) |
| M3 trust | gold set, Arena, cascade, consensus, verify and PlanSpec keys done (T32–T35, T37). **T36 not started** |
| M4 parity | **T40 part built; T41–T49 not started** |
| M5 release | **T50–T52 not started** |

On the last `integration/v2` head: 1,143 Python tests, the resilience test and 155 web tests passed. The three
browser journeys passed before the last engine fix (cloud models) and were not rerun after it.

## How far to trust it

- It has **not** run on a real fleet or a real router. Everything was tested against fake servers, plus one
  five-row job through the MCP server on a local Ollama with a 1B model.
- Most PRs were checked only by the agent that wrote them. The database, parsing, provider and scheduler work
  had a second review; those reviewers' own fixes were not reviewed again. No person has reviewed any of it.
- Docker was built only in CI. `pipx` was not tried. The phone pairing QR code was not scanned by a phone.

## Picking up

**T36, quality settings on screen.** Branch `task/T36` holds only the claim commit; reuse it. It was also
going to close two gaps: a run-preview route over `engine.preview_run` for the start dialog (the web app has
its own copy of the machine rule in `features/projects/machines.ts`), and a `dataset_id` on `POST …/gold`, so
that replacing data while labelling cannot put a label on the wrong rows.

**T40, parity groundwork.** Holds migrations `0005`–`0007`, `domain/extra.py`, `domain/schedule.py` and edits
across the engine, providers and database. 8 of 1,086 tests failed when it was saved, among them the
exact-list tests for migrations and contract fields that the task is expected to extend. It conflicts with
`integration/v2` in `engine/runs.py`, `providers/ollama.py` and `providers/router.py`.

Then T41, T43, T45, T46, T42, T47, the optional T44, T48, T49, and M5.

Follow [RULES.md](RULES.md). Merge with `git -c core.hooksPath=/dev/null merge`.

## Known gaps

- A host that fails instantly can still cost a cell two of its three tries. It is now rested; a guarantee needs
  a change to DESIGN §10 rule 5 (proposal in #43).
- A run started when no machine was trusted follows the project's live machine list.
- Run grid: the arrow keys do nothing until the grid has been clicked. A removed column cannot be restored
  later. Arena runs use up run numbers. `odt gold` cannot remove a label.
- `odt bench` has only run against fake servers.

## Decisions for the owner

- **Cloud models are refused** (`-cloud`, `:cloud` tags) unless `ODT_ALLOW_CLOUD_MODELS=1`, because a local
  Ollama would otherwise send rows off the machine.
- DESIGN §16, D6–D12, and the "decided without the design" note in each PR.
- The licence (D5), and when v2 replaces v1 on `main`.
