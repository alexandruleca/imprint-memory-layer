---
title: ADR 0371 — Imprint's git in a linked worktree uses that worktree's own git-dir
description: When a folder is a linked worktree, Imprint's git runs with an explicit --git-dir and --work-tree after checking that the link names this folder; a link that does not is refused.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0349](0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md) (Imprint's git helper), [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (Task worktrees), [ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md) (refs a run must leave alone)

## Context

Deploy, Land and the Dispatcher's own checks run git through [`dispatch/git.py`](../../imprint/dispatch/git.py) in Task worktrees and other linked worktrees of the project's repository ([ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md)).
A linked worktree's checkout holds a `.git` file that names its private git directory under the repository.
`git -C <worktree>` follows that file on every call.
Imprint must use the worktree that belongs to that folder, not another repository a rewritten link could name, so merges and pushes keep that project's objects and config.

## Decision

- **Check, then bind.**
  When the folder's `.git` is a worktree link file, Imprint reads the named git directory and requires that directory's own `gitdir` record to name this folder's `.git` link (or the folder).
  It then runs `git --git-dir=<that directory> --work-tree=<folder>`, so later calls do not re-read the link.
- **Refuse a mismatch.**
  When the link is empty, not a worktree link, or names a git directory whose record is not this folder, `command` raises `GitError` and no git process starts.
- **Main checkouts and other `.git` files unchanged.**
  A folder whose `.git` is a directory keeps `git -C <folder>`.
  A `.git` file whose target has no worktree `gitdir` record (a submodule or a separately managed git directory) also keeps `git -C <folder>`, **except** under an agent worktree root (`.imprint/worktrees` or `.claude/worktrees`): those folders must be linked worktrees, so a `.git` file without a matching `gitdir` record is refused.
  Callers that already pass `--git-dir` keep that form.

## Rejected alternatives

- **Resolve the expected git-dir only from the main repository's `worktree list`.**
  Callers often have only the worktree path.
  Checking the link against the private directory's own record, then binding, reaches the same folder without threading the main checkout through every helper.
- **Leave `git -C` and trust the link.**
  A rewritten link would make Imprint's merges and pushes use another repository's objects and config.

## Consequences

- Imprint's git in a linked worktree always targets the git directory that records this folder.
- A main checkout and an explicit `--git-dir` from the caller behave as before.
- The check reads two small files on each linked-worktree call; no extra git process.

## Invalidation conditions

- If git stops writing a `gitdir` file under each linked worktree's private directory that names the worktree path, then the check needs another source of truth and the tests below fail.
- If Deploy and Land merge only in repositories that have no linked worktrees, then the bind stays unused there and the main-checkout path remains enough.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment and git 2.53:
- `tests/test_dispatch_git_worktree.py`: a linked worktree's argv uses `--git-dir` and `--work-tree`; a main checkout keeps `-C`; a link that names another linked worktree's git directory raises `GitError`; a `.git` file without a worktree `gitdir` record (submodule-style) keeps `-C` outside agent worktrees and is refused under `.imprint/worktrees`.
- `tests/test_dispatch_folders.py`'s argv checks for non-existent paths still use `-C`.
- `tests/test_dispatch_deploy.py` (48 tests) and `tests/test_dispatch_run.py` (45 tests) with this change; `tests/test_dispatch_refguard.py`.

Not verified: native Windows and macOS runtimes; WSL folders from a Windows runtime (the bind uses the same path translation as the rest of the helper).
