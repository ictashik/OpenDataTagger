# Commit and pull request rules

For every agent and person working on the rebuild. A PR that breaks a rule is sent back unreviewed.

**This repository is public.** Branches, commits, PR text, issues and screenshots are all visible to anyone,
and stay visible after deletion.

## 1. Branches

| Branch | Holds | Who writes to it |
|---|---|---|
| `main` | v1, what people run today | pull requests only |
| `v2` | the rebuild | pull requests only (the reviewer may commit plan files under `docs/v2/`) |
| `fix/T0N` | one M0 task, from `origin/main` | its session |
| `task/TNN` | one v2 task, from `origin/v2` | its session |
| `design/short-name` | a change to DESIGN.md, from `origin/v2` | any session |

The branch name for a task is exactly `fix/T01` or `task/T11`, with nothing added. That is what makes
claiming work. (Git also cannot hold both `v2` and `v2/anything`.)

## 2. Work in your own worktree

Several sessions run at once. **Never switch branches, run tests or run the app in the main checkout.**

```bash
git fetch origin
git worktree add .worktrees/T11 -b task/T11 origin/v2      # M0: -b fix/T01 … origin/main
cd .worktrees/T11
```

These documents live on `v2`. A worktree of `main` (M0 tasks) does not have them, and any checkout can be
behind. Read the current copy with `git show origin/v2:docs/v2/RULES.md`.

## 3. Claim before you build

```bash
git ls-remote --heads origin task/T11        # M0: fix/T01
```

If it prints anything, the task is taken: stop and say so. Otherwise:

```bash
git commit --allow-empty -m "chore: claim T11" -m "Task: T11"
git push -u origin task/T11
git show origin/v2:.github/pull_request_template.md |          # main has no copy of the template
  gh pr create --draft --base v2 --title "feat(db): schema and repositories" --body-file -      # M0: --base main
```

If the push is rejected, another session got there first. Also check that every task you depend on is merged:
`gh pr list --state merged --head task/T10` (M0: `fix/T00`). The Status column can lag behind.

## 4. Commits

`type(scope): summary`, imperative, at most 72 characters, then a body saying **why**, then `Task: TNN`.

- types: `feat` `fix` `test` `refactor` `docs` `design` `build` `ci` `chore`
- scopes: `v1` `db` `domain` `providers` `engine` `ingest` `cli` `api` `web` `repo`

Small commits that each make sense. PRs are squash-merged, so **the PR title follows the same format**.

## 5. Never

1. Commit data (`.csv` outside `tests/fixtures/`, `.sqlite3`, uploads, media), `.env` files, tokens or keys.
2. Write a real IP address, host name, user name or anything from `fleet_client/` into any file, commit or PR.
3. Use `git add -A` or `git add .`. Stage files by path and read `git diff --staged` before committing.
4. Send requests to the GPU fleet, the router or any other machine. Use the fake server.
5. Stop a process you did not start, or use a port that is taken.
6. Change a contract in DESIGN.md (§5–§12) inside a task PR. Open a `design/…` PR and wait.
7. Edit files your task does not own without saying why in the PR.
8. Skip, delete or weaken a test, lint rule, type check or database constraint to get green.
9. Add a dependency without naming it and why in the PR.
10. Force-push once a review has started, or push to another session's branch.
11. Merge a PR, push to `main` or `v2`, or edit the Status column in PLAN.md.
12. Run `git pull`, or `git merge` with hooks on. A clone can have a `post-merge` hook, shared by all its
    worktrees, that **kills whatever is listening on the app's ports and starts a server from the directory
    you merged in**. Use `git fetch`, then `git rebase`, or the merge command in §6.

## 6. Ready for review

- [ ] Rebased on the latest base. After a review has started, merge the base in instead, with hooks off:
      `git -c core.hooksPath=/dev/null merge origin/v2` (M0: `origin/main`).
- [ ] v2: `make check` passes. M0: `python manage.py test tagger_app` passes (see M0 for the baseline).
- [ ] Every acceptance criterion of the brief is met, with the command and its output in the PR.
- [ ] New behaviour has a test that **fails without your change**.
- [ ] UI: screenshots at 1440×900 and 390×844, synthetic data only.
- [ ] The PR template is filled in, including what you did **not** do.

Then `gh pr ready`. Report failures as failures. "Works" without output does not count.

## 7. When blocked

Comment on your draft PR, starting with `BLOCKED:`, with the question and the options you see. Then stop.
Do not guess at a contract.

## 8. After review

The reviewer comments `REVIEW: CHANGES REQUESTED` or `REVIEW: APPROVED`. Read all of it
(`gh pr view N --comments`), push new commits, answer each finding (fixed in which commit, or why not), then
comment `READY FOR REVIEW`. **The operator merges**, not you.

## 9. Work in parallel with subagents

Use subagents whenever parts of the work do not wait for each other. Parts that edit the same files are done
one after another.

**Several tasks in one session.** Only the tasks you were given, and only once everything they depend on is
merged. Claim each one yourself (§3) and create its worktree, then start one subagent per task, all at once.
Each task keeps its own worktree, branch and draft PR.

**Inside one task.** Settle the shared names and types first, then give each subagent its own files: separate
modules or UI components, tests for a contract DESIGN already fixes, or read-only searching. They share your
worktree, so **only you run git** in it, and every server gets its own free port.

**Tell every subagent**, because it starts knowing nothing:

- the absolute path of its worktree, and which files it may edit;
- to read AGENTS.md, this file and its brief from `origin/v2`;
- that §5 applies to it in full, and that it must not use `git stash` (one stash is shared by all worktrees);
- what to report back: what changed, what it ran, what failed or was left out.

**You answer for the result.** Read the whole diff, run the checks yourself on the combined work, and only
then mark the PR ready. A subagent saying the tests pass is not output you can paste.

