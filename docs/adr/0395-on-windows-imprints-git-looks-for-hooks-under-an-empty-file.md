---
title: ADR 0395 — On Windows, Imprint's git looks for hooks under an empty file
description: On Windows, Imprint's git points core.hooksPath at an empty file in Imprint's data directory instead of an empty folder, so no program a command starts, git-lfs's filter included, can put a hook where Imprint's git looks.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) — on Windows, hooks are looked for under an empty file, not in an empty folder
- Related: [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) (git-lfs's filter stays in Imprint's git), [ADR 0391](0391-imprint-pushes-with-hooks-off-and-uploads-lfs-itself.md) (pushes use the same hooks path), [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) (a push to a repository on this machine runs receive-pack with the same hooks path)

## Context

[ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) points `core.hooksPath` of Imprint's git where no hook can be.
On Linux, macOS and inside WSL that is `/dev/null`, a device nothing can be made under.
On Windows it was an empty folder in Imprint's data directory (`git-no-hooks`), and Imprint ran no git while that folder held anything.

A program a command starts can write into that folder.
git-lfs installs its hooks wherever `core.hooksPath` points each time its smudge filter or filter process runs (`installHooks` in git-lfs 3.7.1's `filter-process` and `smudge` commands, with no setting consulted), and [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) keeps git-lfs's filter in Imprint's git so checkouts hold the files.
On native Windows with Git for Windows 2.56.0 and its bundled git-lfs 3.8.1, Imprint's own `worktree add` of an LFS checkout left `post-checkout`, `post-commit`, `post-merge` and `pre-push` in the folder, and every later Imprint git command refused to run (T-gp4fc).
A hook put there during a command also runs within that same command: git looks for `post-checkout` after the checkout's filters ran, before Imprint's check before the next command could see it.

## Decision

On Windows, Imprint's git points `core.hooksPath` at an empty file in Imprint's data directory (`git-no-hooks-file`), made when missing.
git looks for each hook under that path and finds none, since nothing can exist under a file, and a program that tries to create the hooks folder there fails, as it does under `/dev/null` elsewhere.
Imprint runs no git while that path holds anything other than a plain file, such as a folder or a link, and its error names the path.
Linux, macOS and git inside a WSL distribution keep `/dev/null`.

## Rejected alternatives

- **Keep the empty folder and refuse while it holds anything.**
  git-lfs's filter filled it during Imprint's own checkout of an LFS repository on Windows, after which Imprint's git refused every command, and the hooks it wrote could run within the command that wrote them.
- **Turn off git-lfs's hook installation.**
  git-lfs 3.7.1's filter installs its hooks unconditionally; `git lfs install --skip-repo` applies only to that command.
  A switch would also cover git-lfs alone, not other programs a command starts, such as the person's own global filters.
- **A fresh temporary folder per command, or removing what appears in the folder after each command.**
  A hook put there during a command runs within that command, before anything Imprint does afterwards: in the regression test's control, a filter that installs a `post-checkout` hook into an empty folder named by `core.hooksPath` has it run at the end of the same checkout.
- **Turn off git-lfs's filter in Imprint's git.**
  Worktrees and merges would hold pointers instead of files, which [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) keeps git-lfs's filter to avoid.

## Consequences

- Imprint's checkouts, worktrees, merges and pushes of Git LFS repositories work on Windows; git-lfs's attempt to install its hooks into Imprint's hooks path fails, and git-lfs carries on.
- The `git-no-hooks` folder of earlier releases is no longer read, so a device whose folder git-lfs already filled runs Imprint's git again without the person emptying it; the folder can be deleted.
- A folder or link put in place of the file stops the Dispatcher's, Deploy's and Land's git with an error naming the path until it is removed or a plain file again.
- What the file holds does not matter to git; Imprint makes it empty.

## Invalidation conditions

- If Git for Windows gains a `core.hooksPath` value that names no folder at all, as `/dev/null` does elsewhere, or a setting that turns hooks off, then Imprint's git uses it and the file is retired.
- If git starts reading or making hooks beside or in place of a file at `core.hooksPath`, then the file no longer guarantees anything: the regression test below fails and the hooks path needs revisiting.
- If git-lfs, or another program a command starts, replaces a file at `core.hooksPath` with a folder, then Imprint's git refuses its next command as described, and the decision needs revisiting to keep Imprint's git usable.

## Validation

On 2026-12-05, in WSL on Linux x64 with git 2.53, and natively on Windows with Git for Windows 2.56.0 and its bundled git-lfs 3.8.1, with the repository's virtual environment:
- `tests/test_dispatch_git_history.py`'s `test_on_windows_a_program_imprints_git_starts_cannot_put_a_hook_where_it_looks`, with Windows' settings: the person's filter, which installs a `post-checkout` hook where `core.hooksPath` points as git-lfs does, has its hook run at the end of a plain checkout that names an empty folder; under Imprint's git, a checkout and a new worktree through the same filter run no hook, the next command runs, and an earlier release's folder full of hooks stops nothing.
  It fails when Imprint's git names an empty folder.
- `test_on_windows_a_folder_in_place_of_the_no_hooks_file_stops_imprints_git`: a folder holding a hook in the file's place stops the helper's and the landing script's git before it runs.
- `test_imprint_uploads_lfs_objects_before_publishing_the_ref`, natively on Windows with the real git-lfs: Imprint's worktree of an LFS checkout and its push from it work.

Not verified: macOS, which keeps `/dev/null`, and a live Windows Dispatcher.
