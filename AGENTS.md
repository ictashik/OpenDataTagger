# Working in this repository

OpenDataTagger fills columns of a CSV using language models on your own machines.

- `AthensMT/` is **v1** (Django), the version people run today.
- **v2** is being rebuilt on the `v2` branch: `src/odt/` (engine, API) and `web/` (UI).
- `sd_server/` is the image generation server, unchanged for now.

## Read, in this order

These files live on `v2` and change as work merges. Read the current copy:
`git fetch origin`, then `git show origin/v2:<path>`.

1. [docs/v2/RULES.md](docs/v2/RULES.md): branches, worktrees, claiming, commits. **Required.**
2. [docs/v2/PLAN.md](docs/v2/PLAN.md): the task board.
3. Your task's brief in [docs/v2/plan/](docs/v2/plan/).
4. The sections of [docs/v2/DESIGN.md](docs/v2/DESIGN.md) it names. §2 (invariants) always.

Reviewing? [docs/v2/REVIEW.md](docs/v2/REVIEW.md).

## The short version

- Public repository: no data, secrets, addresses or names in anything you push.
- Your own worktree; never the main checkout.
- One task, one branch, one PR. You do not merge it.
- Use subagents for independent work, one per task or per set of files
  ([RULES §9](docs/v2/RULES.md)). You still answer for what they produce.
- Never `git pull`, and never `git merge` with hooks on: a hook here restarts the running app (RULES §5).
- Never call other machines; use the fake server.
- A failure is never stored as a value.
- If the design is wrong or silent, ask. Do not improvise a contract.

Without a task number from the person you are working for, do not pick one: ask.
