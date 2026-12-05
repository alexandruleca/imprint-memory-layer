---
title: ADR 0355 — Imprint's git reads each commit's parents from the commit itself
description: Every git command of the Dispatcher, Deploy and Land reads no grafts file and no commit-graph file, as it reads no replace refs, so the ancestry Deploy checks before its lease's push is the one the remote has; Dispatched sessions read no grafts file either, and a grafts file a run leaves is named to the person.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0349](0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md) — grafts and commit-graph files join replace refs among what Imprint's git ignores
  - [ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md) — the repository's grafts file is recorded and compared with its refs
- Related: [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy), [ADR 0356](0356-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) (hooks), [ADR 0357](0357-a-failed-fetch-starts-work-from-the-tip-imprint-last-fetched.md) (a failed fetch)

## Context

Besides replace refs ([ADR 0349](0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md)), two files in a repository's git folder change which parents git reads for a commit without changing any commit id: the grafts file (`info/grafts`), and the commit-graph file (`objects/info/commit-graph`), which git trusts for parents when nothing disables it.
`--no-replace-objects` and `GIT_NO_REPLACE_OBJECTS` turn off neither, and some clients' sandboxes let a Dispatched session write the git folder ([ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md)).

Deploy decides from ancestry ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)): it fast-forwards when the reviewed commit descends from the base it just fetched, and requires its update to descend from that base before it pushes with a lease on it.
A lease's push is forced, and a remote that does not refuse non-fast-forward updates (`receive.denyNonFastForwards`, or a protected branch) takes any update whose lease holds.
So the ancestry Imprint reads must be the remote's.
The post-landing review of 2026-12-05 (T-gadrp, T-8ckp8) checked git 2.53: a grafts file still changed `merge-base --is-ancestor` under `--no-replace-objects`, and `rev-list` followed a commit-graph file's parents.

## Decision

- **Imprint's git reads parents from the commits.**
  Every command run through the Dispatcher's git helper ([`dispatch/git.py`](../../imprint/dispatch/git.py)) starts `git --no-replace-objects -c core.commitGraph=false`, and runs with `GIT_GRAFT_FILE` naming no grafts file ([`git_isolation.py`](../../imprint/git_isolation.py)).
  On Linux, macOS and inside a WSL distribution that is `/dev/null/no-grafts`: nothing can be made under a device.
  Git for Windows maps only the exact string `/dev/null` to its NUL device, so a path under it would be a folder on the current drive that any local user may create.
  On Windows the variable is `/dev/null` itself, which git reads as an empty grafts file, with git's notice about grafts files turned off (`advice.graftFileDeprecated=false`).
  The ADR landing merge's command line ([`adr_landing.py`](../../imprint/adr_landing.py)) and the stopgaps' ancestry checks use the same settings.
- **Dispatched sessions read no grafts file.**
  Their environment gets `GIT_GRAFT_FILE` as above, for the system their client runs on, beside `GIT_NO_REPLACE_OBJECTS`.
  A WSL distribution's Linux value is carried into it through `WSLENV`, never back to Windows; a session on Windows has the notice turned off through git's `GIT_CONFIG_COUNT` variables, after any of its own.
- **A grafts file a run leaves reaches the person.**
  The record a run starts with holds a digest of the repository's grafts file, and its end names one that was created, changed or deleted.
- **Deploy keeps its lease.**
  It pushes only an update that descends from the base it fetched, read as above, with a lease on that base, so a base moved after its fetch is refused and tried again.

## Rejected alternatives

- **Push without force and let the remote check fast-forwards.**
  Only a remote that refuses non-fast-forward updates checks them; any other takes what the client sends.
  Without the lease, a remote-tracking base moved after Deploy's fetch to a commit of a session's own, on top of the real base, would be pushed as a fast-forward (`test_a_base_a_session_forged_locally_or_after_the_fetch_is_never_pushed`).
- **Delete the grafts or commit-graph file.**
  They may be the person's own; Imprint's git ignoring them is enough, and the person is told of a grafts file a run wrote.
- **Name commit-graph changes to the person.**
  git rewrites the file whenever it collects garbage or fetches, so every run would report it.

## Consequences

- Deploy, Land, the Dispatcher's checks and Dispatched reviews read the history the commit ids name, whatever grafts, replace refs or commit-graph files the repository holds; the person's own git still uses them in their checkout.
- Without the commit-graph file, ancestry checks in a very large repository walk the commits themselves and take longer.
- A session can unset the variable for its own commands; that changes only what it reads.

## Invalidation conditions

- If git stops honouring `GIT_GRAFT_FILE` or `core.commitGraph=false`, or adds another file that supplies parents, then Imprint needs another way to read parents from the commits, and the tests below fail.
- If Deploy and Land come to merge in a repository of their own that takes objects only from the remote, then the settings stay harmless there.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment and git 2.53:
- `tests/test_dispatch_deploy.py`'s `test_a_graft_never_makes_deploy_rewind_the_remote_base`: a grafts file saying the reviewed commit descends from a base another copy moved leaves that copy's commit on the remote; it fails without `GIT_GRAFT_FILE`.
- `tests/test_dispatch_git_history.py`: the grafts file and a commit-graph file with a rewritten parent change no ancestry or `rev-list` Imprint reads, while plain git follows both; the landing script's git matches; sessions get the variable natively and through `WSLENV`; refguard names a grafts file created, changed and deleted. Each fails on dev 1339e0a0.
- `tests/test_dispatch_git_history.py`'s `test_git_for_windows_settings_read_no_grafts_and_say_nothing`: the settings used on Windows, run by Linux git, which reads `/dev/null` as Git for Windows reads NUL, ignore a grafts file and print nothing; `test_a_session_on_windows_reads_its_grafts_from_nul_and_keeps_its_own_git_settings` covers a session's variables.
- `tests/test_dispatch_folders.py` and `tests/test_dispatch_wsl.py`: the command lines, natively and in a distribution.

Not verified: native Windows and macOS runtimes, and Git for Windows' reading of `/dev/null`, which follows its documented mapping to NUL.
