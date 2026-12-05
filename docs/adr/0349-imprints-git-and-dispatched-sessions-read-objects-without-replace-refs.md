---
title: ADR 0349 — Imprint's git and Dispatched sessions read objects without replace refs
description: Every git command the Dispatcher, Deploy and Land run carries --no-replace-objects, and every Dispatched session gets GIT_NO_REPLACE_OBJECTS=1, so what a review reads and what Imprint merges and pushes are the objects the commit ids name.
---

- Status: Amended
- Date: 2026-12-05
- Amended by:
  - [ADR 0355](0355-imprints-git-reads-each-commits-parents-from-the-commit-itself.md) — grafts and commit-graph files are ignored too
- Related: [ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md) (refs a run must leave alone), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy), [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md) (Land), [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) (Dispatched reviews)

## Context

Git honours replace refs (`refs/replace/<id>`) in most commands: a checkout, a merge or a diff in that repository reads the replacement wherever the replaced id appears.
The id itself does not change, and the remote and other clones know nothing of the replacement.

Deploy and Land merge in worktrees of the project's own repository ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)), and a Dispatched review reads the Task's branch in a worktree of it.
A replace ref in that repository can therefore make the merge Imprint pushes differ from the work that was reviewed, while the merge's parents still name the reviewed commit.
A Dispatched session whose sandbox can write the repository's refs can add one ([ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md)).
The check of 2026-12-05 (T-gadrp) confirmed this with Deploy's own code in a test repository.

## Decision

- **Imprint's git ignores replace refs.**
  Every git command run through the Dispatcher's git helper ([`dispatch/git.py`](../../imprint/dispatch/git.py)'s `GIT`), which Deploy, Land, Mend and the Dispatcher's checks use, starts `git --no-replace-objects`, natively and inside a WSL distribution.
  So does the ADR landing merge's own command line ([`adr_landing.py`](../../imprint/adr_landing.py)) and the ancestry checks of the stopgaps ([`stopgaps.py`](../../imprint/dispatch/stopgaps.py)).
- **Dispatched sessions do too.**
  Each session's environment has `GIT_NO_REPLACE_OBJECTS=1`, which also crosses into a WSL distribution, so a reviewing session reads the same objects Deploy merges.
- **A new replace ref reaches the person.**
  `refs/replace` is among the refs [ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md) records and compares.

## Rejected alternatives

- **Delete replace refs when a run ends.**
  The person may keep replace refs of their own, such as grafts that join two histories, and their checkout would change under them.
- **Refuse to land while the repository has replace refs.**
  A person's own grafts would stop every landing in that project, for something the flag makes harmless to Imprint.

## Consequences

- Imprint reads history as the remote has it, whatever replace refs the repository holds; the person's own git still honours them in their checkout.
- A session can unset the variable for its own commands.
  That changes only what it reads, never what Imprint merges or pushes.

## Invalidation conditions

- If git stops honouring `--no-replace-objects` or `GIT_NO_REPLACE_OBJECTS`, then Imprint needs another way to read objects as they are, and the tests below fail.
- If Deploy and Land come to merge in a repository of their own that takes objects only from the remote, then the flag stays harmless there, and the sessions' variable still keeps reviews reading what was pushed.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment and git 2.53:
- `tests/test_dispatch_deploy.py`'s `test_a_replace_ref_on_the_reviewed_commit_changes_nothing_deploy_merges`: with a replace ref that puts an unreviewed file in the reviewed commit's place and a base that moved on, Deploy's merge commit on the remote names the reviewed commit and holds no unreviewed file.
  Without `--no-replace-objects` the file reached the remote and the test fails.
- `tests/test_dispatch_run.py`'s `test_a_ready_task_is_worked_in_its_own_worktree_and_reaches_review`: the session's environment carries `GIT_NO_REPLACE_OBJECTS=1`; it fails without it.
- `tests/test_dispatch_wsl.py`: the variable crosses into the distribution; `tests/test_dispatch_folders.py` and `tests/test_dispatch_wsl.py`: the command lines start `git --no-replace-objects`.
- `tests/test_dispatch_refguard.py`'s `test_a_replace_ref_is_named`.

Not verified: native Windows and macOS runtimes.
