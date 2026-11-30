---
title: ADR 0263 — A .git entry git passes over makes no repository
description: The scan and a session's project take a .git directory for a repository's only when it holds HEAD, and a root git finds no repository for is scanned as a plain folder; every other refusal of git still fails the scan.
---

- Status: Accepted
- Date: 2026-11-28
- Amends: [ADR 0107](0107-git-lists-a-repositorys-files-wsl-repositories-through-their-distribution.md) — what counts as a repository: a `.git` directory without `HEAD`, and a root git finds no repository for, are plain folders instead of failing the scan
- Related: [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) (a session's project is the nearest project file or git repository root), [indexing and retrieval](../indexing-retrieval.md)

## Context

On 2026-11-28 an empty directory `/tmp/.git` appeared (created at 16:47 by a process nobody identified). From then on 36 tests failed across `test_indexing_retrieval`, `test_restore`, `test_upkeep`, `test_projects`, `test_audio_ingestion`, `test_data_files` and `test_hooks`, on a clean `dev` as well, and all of them passed with `TMPDIR` outside `/tmp` (Task T-xty2y).

[ADR 0107](0107-git-lists-a-repositorys-files-wsl-repositories-through-their-distribution.md) decided that a root is in a repository when it or a folder above it holds any `.git` entry, found without running git, and that a repository git cannot list fails the scan. Every temporary folder under `/tmp` therefore looked like a repository. A session's project, which [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) defines as the nearest folder holding a project file or a git repository's root, was found by the same kind of check (`workspace_policy.Place`: any `.git` that exists), so a session started under `/tmp` got `/tmp` as its project and `test_hooks` failed on it. `git ls-files` there answered that it found none, `_git_tracked_files` raised `OSError("git could not list the files of …")`, and `ingest`/`refresh` stopped. Real ingest has the same fragility: an empty or half-made `.git` directory anywhere above a folder makes Imprint refuse to index it.

git itself does not take such a directory for a repository. Its discovery checks a `.git` directory with `is_git_directory` (a valid `HEAD`, then `objects/` and `refs/`), passes over one that fails, and keeps looking upward. A `.git` file is different: git reads it as a link to the repository and stops with an error when the link is broken. git 2.53.0 here answered, each time with exit code 128:

| Case | git's answer |
| --- | --- |
| Under the empty `/tmp/.git` (`/tmp` is its own mount) | `fatal: not a git repository (or any parent up to mount point /)` |
| Under a `.git` holding only `HEAD` | the same |
| `GIT_CEILING_DIRECTORIES` above a repository | `fatal: not a git repository (or any of the parent directories): .git` |
| A worktree link to a folder that is gone | `fatal: not a git repository: /nonexistent/wt` |
| An empty `.git` file | `fatal: invalid gitfile format: …/.git` |
| Dubious ownership | `fatal: detected dubious ownership in repository at …` |

The exit code is the same for all of them, so only the message tells "no repository here" from a repository git refuses.

## Decision

- A `.git` directory counts as a repository's only when it holds `HEAD`, the first thing git checks; a `.git` file (a worktree's or submodule's link) still counts whatever it holds, and a link to nothing does not, as for git. This stays a filesystem check without git, so a missing git still cannot make a repository look like a plain folder. One function ([`git_marker.py`](../../imprint/git_marker.py)) makes it for the scan and for a session's project, which ADR 0072 already defines as a git repository's root.
- When git, run inside what looked like a repository, answers that looking upward it found none (`not a git repository (or any of the parent directories)` or `(or any parent up to mount point …)`), the root is scanned as one outside any repository: the walk applies the built-in filters.
- git runs with `LC_ALL=C`, so that answer is in English whatever the user's locale. A repository in a WSL distribution does not get Windows' environment, so there git is started as `wsl.exe -d <distribution> --exec env LC_ALL=C git …`.
- Every other failure still stops `ingest` and `refresh`, as ADR 0107 decided: git missing or not answering within 30 seconds, dubious ownership, a broken worktree or submodule link (`not a git repository: <path>`), an invalid `.git` file.

## Rejected alternatives

- **Copy git's whole discovery into Python** (`HEAD`, `objects/`, `refs/`, `commondir`, the object directory variable, ceilings and mount points). It would decide without git and without reading its messages, but it reimplements what ADR 0107 deliberately leaves to git, and a copy stricter than git walks a real repository without its ignore rules, the failure ADR 0107 exists to prevent. The `HEAD` check alone errs the other way: every directory git accepts holds `HEAD`, and git decides the rest.
- **Keep any `.git` entry as the signal and rely on git's answer alone.** A folder under a stray `.git` directory would then start git on every scan, and a machine without git (a Windows runtime) would still refuse it with the install-git message. The existing test that no git runs outside a repository fails under the empty `/tmp/.git` this way.
- **Take every `not a git repository` answer for a plain folder, broken worktree links included.** A worktree whose repository was pruned is still a checkout with build output and caches; walking it without ignore rules indexes them.
- **Ask git a question whose answer does not depend on the locale.** `ls-files`, `rev-parse --git-dir`, `--is-inside-work-tree` and `--show-toplevel` all stop with exit code 128 outside a repository, the same code as a refusal, so the message has to be read; `LC_ALL=C` makes it readable.
- **Run the tests with `TMPDIR` elsewhere.** The suite would pass, and a user's ingest under a stray `.git` would still be refused.

## Consequences

- A folder under a stray or half-made `.git` directory is indexed with the built-in filters again, as before ADR 0107, and a `.git` directory without `HEAD` starts no git process. A session there gets the project its own folders give it, or none.
- A root git finds no repository for because of `GIT_CEILING_DIRECTORIES`, or because a filesystem boundary stops its search (a root that is a mount point inside a repository, ingested on its own), is a plain folder instead of failing the scan. This replaces those two cases in ADR 0107's consequences.
- git's error messages reach the user in English. Its `-z` listing is the same in every locale.
- Finding a `.git` directory costs one more filesystem check, for `HEAD`.

## Invalidation conditions

- If git changes the wording of its `not a git repository (or any …` messages, those roots fail the scan again as under ADR 0107; match the new wording. The test that runs the real git under a `.git` holding only `HEAD` catches it.
- If git gains a way to ask whether a folder is in a repository that does not stop with the code it uses for refusals, ask that instead of reading the message.
- If a git repository format stops keeping `HEAD` in its git directory, drop the `HEAD` check, or such repositories are walked without their ignore rules and their sessions get no project.

## Validation

- Linux (WSL2, Python 3.12 venv, git 2.53.0), with the empty `/tmp/.git` present: before the change `tests/test_indexing_retrieval.py` had 5 errors (`git could not list the files of …`); after it, the full suite passes: 1,849 tests, 10 skipped, run with this Dispatched session's own `IMPRINT_DISPATCH_RUN` and `IMPRINT_WORKSPACE` unset (with them set, 12 Dispatcher and Board tests fail for that reason alone, Backlog T-h8725). The first full run also showed a session under `/tmp` getting `/tmp` as its project, which led to the shared check. New tests cover a stray empty `.git` above the root (no git run, built-in filters applied), a session's project under a stray `.git`, one holding `HEAD` and a worktree's `.git` file (`test_workspace_directories`), git's two no-repository answers with `LC_ALL=C` in git's environment, the real git under a `.git` holding only `HEAD`, and a broken worktree link still failing the scan; the `wsl.exe` command line test now expects `env LC_ALL=C`.
- From WSL through Windows interop, `wsl.exe -d Ubuntu-26.04 --exec env LC_ALL=C git -C <dir> ls-files -z` printed git's English no-repository answer for a folder under `/tmp` and listed this repository's files.
- Not executed: a scan by the Windows runtime's Python, with or without Git for Windows; macOS; a machine with git's translations installed (none are here, so a translated answer was not observed).
