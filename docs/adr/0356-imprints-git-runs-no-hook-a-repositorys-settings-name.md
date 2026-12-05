---
title: ADR 0356 — Imprint's git runs no hook a repository's settings name
description: Imprint's own git commands run with hooks off, so a hooks path inside a checkout runs nothing in Deploy's or the worktrees' merges; a push runs the hooks in the repository's own git folder, where Git LFS installs its pre-push hook.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) (the git folder outside Codex's sandbox), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) (Imprint pushes Task branches), [ADR 0355](0355-imprints-git-reads-each-commits-parents-from-the-commit-itself.md) (history as the remote has it)

## Context

Imprint's own git runs outside every client's sandbox: it makes worktrees, takes a base into a Task's branch, merges reviewed work in Deploy's worktree and pushes ([ADRs 0238](0238-task-branches-travel-through-the-base-branchs-remote.md), [0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md)).
git runs hooks for those commands from `core.hooksPath` when the repository's settings name one, or from the hooks folder in its git folder.
A relative `core.hooksPath`, as Husky sets it, is resolved inside the checkout the command runs in, and Imprint's merges run in checkouts of a Task's branch, whose files a Dispatched session wrote.
[ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) keeps the git folder's own hooks out of Codex's sandbox, and Cursor's sandbox refuses them; nothing kept a checkout's hooks from running.
The post-landing review of 2026-12-05 (T-gadrp, T-8ckp8) confirmed a hook carried in a checkout ran during such a merge.

## Decision

- **Imprint's git runs no hook.**
  Every command through the Dispatcher's git helper ([`dispatch/git.py`](../../imprint/dispatch/git.py)'s `GIT`), the ADR landing merge's and the stopgaps' carries `-c core.hooksPath=/dev/null`, natively and inside a WSL distribution.
- **A push runs the repository's own hooks.**
  A `git push` through the helper names the hooks folder in the repository's git folder instead (`<git common dir>/hooks`), where `git lfs install` puts its pre-push hook and where no Dispatched session may write, so large files still reach the remote with the commits that point to them.

## Rejected alternatives

- **Turn hooks off for pushes too.**
  A Git LFS repository's pushes would then carry pointers without their files, and reviewers and other devices could not check them out.
- **Honour a hooks path the settings name when it is absolute.**
  Telling the person's own absolute folder from one a session's worktree settings point to needs the settings' origin; the repository's own folder needs no judgement.
- **Run the person's hooks from the main checkout.**
  The main checkout's files can be written by a session whose client has no sandbox, and a pre-merge hook there would run outside every sandbox.

## Consequences

- Hooks a repository's settings name run for the person's own git, never for Imprint's: a Husky project's hooks do not run on Imprint's merges or pushes, and an LFS setup that lives only in such hooks does not upload from Imprint's pushes.
- Hooks a repository keeps in its git folder's `hooks` run for Imprint's pushes as they did, and for nothing else of Imprint's.

## Invalidation conditions

- If git changes how it resolves `core.hooksPath` or adds hooks outside it, then the tests below fail and the setting needs revisiting.
- If Imprint pushes from a repository of its own, then its own hooks folder holds nothing a session wrote, and the same rule holds there.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment and git 2.53:
- `tests/test_dispatch_deploy.py`'s `test_a_hook_under_a_relative_hooks_path_never_runs_in_deploys_merge`: a `post-merge` hook under the relative hooks path, in the checkout Deploy merges in, does not run; it ran on dev 1339e0a0.
- `tests/test_dispatch_git_history.py`: a worktree's creation and a merge through the helper run neither the git folder's hooks nor the settings' ones, and a push runs the git folder's `pre-push` alone; both fail on dev 1339e0a0.

Not verified: native Windows and macOS runtimes, and a live Git LFS repository.
