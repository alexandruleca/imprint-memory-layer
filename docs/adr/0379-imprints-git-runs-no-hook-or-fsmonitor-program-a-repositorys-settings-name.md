---
title: ADR 0379 — Imprint's git runs no hook or fsmonitor program a repository's settings name
description: Imprint's own git commands run with hooks and the fsmonitor off, so a hooks path or fsmonitor program inside a checkout runs nothing in Deploy's or the worktrees' merges; a push runs the hooks in the repository's own git folder, where Git LFS installs its pre-push hook.
---

- Status: Amended
- Date: 2026-12-05
- Amended by:
  - [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) — merge drivers, filters and diff programs the repository's own settings define do not run either
  - [ADR 0391](0391-imprint-pushes-with-hooks-off-and-uploads-lfs-itself.md) — pushes disable repository hooks and upload LFS directly
  - [ADR 0396](0396-on-windows-imprints-git-looks-for-hooks-under-an-empty-file.md) — on Windows, hooks are looked for under an empty file, not in an empty folder
  - [ADR 0397](0397-imprints-git-runs-no-hook-its-settings-define-the-persons-included.md) — hooks that settings define (git 2.54 and later) are switched off too, whoever's settings define them
- Related: [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) (the git folder outside Codex's sandbox), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) (Imprint pushes Task branches), [ADR 0378](0378-imprints-git-reads-each-commits-parents-from-the-commit-itself.md) (history as the remote has it)

## Context

Imprint's own git runs outside every client's sandbox: it makes worktrees, takes a base into a Task's branch, merges reviewed work in Deploy's worktree and pushes ([ADRs 0238](0238-task-branches-travel-through-the-base-branchs-remote.md), [0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md), [0254](0254-a-tasks-branch-takes-in-its-base-before-each-run-and-a-blocker-counts-once-its-work-is-in-the-base.md)).
git runs hooks for those commands from `core.hooksPath` when the repository's settings name one, or from the hooks folder in its git folder.
A relative `core.hooksPath`, as Husky sets it, is resolved inside the checkout the command runs in, and Imprint's merges run in checkouts of a Task's branch, whose files a Dispatched session wrote.
[ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) keeps the git folder's own hooks out of Codex's sandbox, and Cursor's sandbox refuses them; nothing kept a checkout's hooks from running.
The post-landing review of 2026-12-05 (T-gadrp, T-8ckp8) confirmed a hook carried in a checkout ran during such a merge.

## Decision

- **Imprint's git runs no hook.**
  Every command through the Dispatcher's git helper ([`dispatch/git.py`](../../imprint/dispatch/git.py)), the ADR landing merge's and the stopgaps' points `core.hooksPath` where no hook can be ([`git_isolation.py`](../../imprint/git_isolation.py)).
  On Linux, macOS and inside a WSL distribution that is `/dev/null`, a device nothing can be made under.
  Git for Windows maps only the exact string `/dev/null` to NUL, so a path under it would be a folder on the current drive that any local user may create; on Windows it is an empty folder in Imprint's data directory (`git-no-hooks`), and Imprint runs no git while that folder holds anything.
- **Imprint's git runs no fsmonitor program.**
  The same commands carry `-c core.fsmonitor=false`, since `core.fsmonitor` names a program git runs while it reads the checkout, which may also sit inside it.
- **A push runs the repository's own hooks.**
  A `git push` through the helper names the hooks folder in the repository's git folder instead (`<git common dir>/hooks`), where `git lfs install` puts its pre-push hook, so large files still reach the remote with the commits that point to them.
  That folder is outside the checkout being pushed; [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) keeps Codex's sessions out of the git folder, and Cursor's sandbox refuses it.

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
- A repository whose settings use an fsmonitor gets none in Imprint's commands, which read the checkout themselves and take longer in a very large one.
- On Windows, anything put in `git-no-hooks` stops the Dispatcher's, Deploy's and Land's git with an error naming the folder until it is empty again.

## Invalidation conditions

- If git changes how it resolves `core.hooksPath` or adds hooks outside it, then the tests below fail and the setting needs revisiting.
- If Imprint pushes from a repository of its own, then its own hooks folder holds nothing a session wrote, and the same rule holds there.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment and git 2.53:
- `tests/test_dispatch_deploy.py`'s `test_a_hook_under_a_relative_hooks_path_never_runs_in_deploys_merge`: a `post-merge` hook under the relative hooks path, in the checkout Deploy merges in, does not run; it ran on dev 1339e0a0.
- `tests/test_dispatch_git_history.py`: a worktree's creation and a merge through the helper run neither the git folder's hooks nor the settings' ones, and a push runs the git folder's `pre-push` alone; both fail on dev 1339e0a0.
- `tests/test_dispatch_git_history.py`'s `test_a_fsmonitor_the_repositorys_settings_name_never_runs`: plain git runs the program the settings name on `status`, Imprint's git does not; `test_on_windows_a_hooks_folder_that_is_not_empty_stops_imprints_git`: with Windows' settings, a hook put in the empty folder stops the helper's and the landing script's git before it runs.

Not verified: native Windows and macOS runtimes, and a live Git LFS repository.
