---
title: ADR 0348 — Imprint tells the person when a Dispatched run's repository changed outside the Task branches
description: Imprint records the repository's branches, tags, replace refs and main checkout HEAD when a Dispatched run starts, compares them when it ends, and comments every change on the Task to the person, restoring nothing.
---

- Status: Amended
- Date: 2026-12-05
- Amended by:
  - [ADR 0372](0372-imprints-git-reads-each-commits-parents-from-the-commit-itself.md) — the grafts file is recorded and compared
- Related: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) (clients' sandboxes), [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (worktrees, never push or merge), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (Deploy), [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) (Cursor CLI's sandbox), [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md) (Codex and the git folder), [ADR 0349](0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md) (replace refs)

## Context

A Dispatched session commits on its Task's branch in a worktree of the project ([ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md)).
Its commits are written to the repository's git folder, which every worktree and the person's own checkout share, and the repository's other branches, tags and the main checkout's HEAD live there too.
Whether a session can change those depends on its client's sandbox, which Imprint does not control and which changes with the client's releases.
Since [ADR 0347](0347-dispatched-codex-runs-get-no-write-access-to-the-repositorys-git-folder.md), Codex's sandbox refuses it; the clients were checked on 2026-12-05 (T-gadrp, follow-up of the audit T-32wn6).

Deploy was already safe against a moved base.
It merges onto the base it has just fetched from the remote, in a worktree of its own, and pushes with a lease on that commit ([ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)), so neither a moved local base nor a moved remote-tracking base reaches the remote through it.
The person's own checkout was not safe.
A branch moved to a commit of a session's own, a new tag, or a HEAD switched to another branch is work the person may push, release or commit on top of, and nothing on the Board said a session had done it.

Imprint's own git does not change these refs while runs are under way.
Its fetches write remote-tracking refs and take no tags, Deploy pushes from a detached worktree, and Land's sessions prepare `land/` branches (as of dev at e8471e8c: `dispatch/git.py`, `deploy.py`, `landing_session.py`).

## Decision

- **When a run starts**, just before its client, Imprint records in the run's row (`guard`, JSON) the project's branches, tags and replace refs (`refs/heads`, `refs/tags`, `refs/replace`), except the branches Imprint and its sessions make and move (`task/` and `land/`), and the main checkout's HEAD ([`refguard.py`](../../imprint/dispatch/refguard.py)).
  If git cannot read them, the run does not start.
- **When the run ends**, however it ends, Imprint reads them again and compares.
  Each ref that moved, was created or was deleted, and a changed HEAD, is one line of a comment from `system` to `user` on the run's Task, which Needs you shows.
  The lines are in a code block, so a ref name addresses no one and formats nothing; the first 50 are listed, each at most 300 characters, and the rest are counted.
  The comment says Imprint did not make the changes, and where to check them before pulling, pushing or committing.
  When the comparison fails, the comment says so with git's reason.
  A run without a Task, or whose comment the Board refuses (its Task was deleted meanwhile), logs the lines instead; the run's end is recorded either way.
  Once compared, the record is cleared from the run's row, and lists of runs never read it.
- **Nothing is restored.**
  The person decides what each change is.

## Rejected alternatives

- **Restore the recorded refs when the run ends.**
  The person keeps working in their checkout while runs are under way: commits, branch switches and fetched tags look the same as a session's changes, and the reflog that might tell them apart is in the same writable folder.
  Restoring would undo the person's own work.
- **Report only changes the remote does not have.**
  This would leave out the person's pushed work, but the remote-tracking refs it would be judged by are in the same folder a session could write, and asking the remote itself at every run's end costs a network call per run.
  A session's change made to look published would be hidden.
- **Dispatch only clients whose sandbox refuses writes to the repository's refs.**
  Which clients those are changes with their releases, and Deploy's lease already keeps a moved base from the remote.
  Telling the person covers what is left, whichever client ran: changes in their own checkout.

## Consequences

- A session's change to a branch, tag, replace ref or the main checkout's HEAD reaches the person on the Task when its run ends, whichever client it ran in.
- The person's own changes during a run are listed too, once for each run under way at the time.
  The comment says to check only the changes they did not make.
- The check runs after the fact: until the person reads it, a moved ref can be acted on.
- The run store gains the `guard` column, added to an existing `data/dispatch.sqlite3` with `ALTER TABLE … ADD COLUMN`.
  An earlier release ignores it, and a run it started has none, so nothing is compared for it.
- Replace refs are among the refs compared; [ADR 0349](0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md) keeps them from changing what Imprint merges.

## Invalidation conditions

- If every client Imprint dispatches refuses writes to the repository's refs from its sandbox, then the check may go.
- If the comments about the person's own changes prove too many to read, then compare against the remote's refs asked over the network, not the remote-tracking refs.
- If Imprint starts changing other refs of the project while runs are under way, then it excludes them from the record, or the comment's "Imprint did not make these changes" is no longer true.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_dispatch_refguard.py`: what the record holds and leaves out (`task/` and `land/` branches), each kind of change named, a replace ref named, HEAD named or detached, no record, and a repository git cannot read.
- `tests/test_dispatch_run.py`'s `RefGuardTests`: a run whose session moves another branch, deletes one, creates a tag and switches the main checkout's HEAD leaves one comment to the person on its Task listing each change; a run that commits only on its own branch leaves none.
  Both fail without the change.
  Added later on 2026-12-05 (T-nc44j): a Task deleted during the run, 400 new tags and ref names that read as mentions each leave the run's end recorded and its claim released, and each failed before.
- `tests/test_dispatch_deploy.py`'s `test_a_base_a_session_forged_locally_or_after_the_fetch_is_never_pushed`: a local base and a remote-tracking base moved to an unreviewed commit after Deploy's fetch are never pushed, and the next pass deploys the reviewed work.
  It passes before and after this change; without the lease it fails.
- The check of the clients' sandboxes is recorded on T-gadrp.

Not verified: native Windows and macOS runtimes, and a WSL project driven from the Windows runtime (git runs inside the distribution there as for every other Dispatcher git command).
