---
title: ADR 0347 — Dispatched Codex runs get no write access to the repository's git folder
description: Codex's sandbox no longer lists the repository's git folder among its writable roots; a Dispatched Codex session commits through the reviewed escalation it already needed, and the folder's settings and hooks stay out of its reach.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its Codex command line: `writable_roots` no longer names the repository's git folder
  - [ADR 0324](0324-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md) — Codex gets the run's temp folder in `writable_roots` alone
- Related: [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) (Cursor CLI's sandbox), [ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md) (Codex's network profile), [ADR 0223](0223-dispatched-sessions-work-in-a-worktree-outside-the-project-and-never-push-or-merge.md) (worktrees)

## Context

A Dispatched Codex session runs in Codex's workspace-write sandbox, in a worktree of the project ([ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)).
The worktree's git data lives in the repository's git folder, outside the worktree, so the Codex command line named that folder in `sandbox_workspace_write.writable_roots` for the session's commits.

The git folder also holds the repository's settings and hooks.
Git reads them, and runs what they name, for every git command in the repository: the person's own commands in their checkout, their editor's, and Imprint's own fetches, merges and pushes, all outside any sandbox.
A sandboxed session should have no say in what runs outside its sandbox, so those files belong outside its writable roots.
The audit of 2026-12-05 (T-32wn6, follow-up T-7f4na) checked the current Codex release with Imprint's command line in a scratch repository.

That check also showed that the writable folder did not give the session its commits.
Codex keeps a worktree's own git data read-only whatever the writable roots say, so `git add` and `git commit` fail on `index.lock` and the session runs them again with escalated permissions, which Codex's automatic review approves for its own branch.
The runner's note has told sessions to do so since the first real run ([ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)).

Cursor CLI's sandbox keeps the repository's settings and hooks read-only on its own, with no flag from Imprint ([ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)).

## Decision

[`runners.py`](../../imprint/dispatch/runners.py) gives Codex only the run's temp folder in `sandbox_workspace_write.writable_roots` ([ADR 0324](0324-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md)), and no longer the repository's git folder.
A session's commits go through the reviewed escalation, as its note already says.

## Rejected alternatives

- **Name only the parts of the git folder commits write (objects, refs, logs and the worktree's own folder).**
  A commit worked without escalation then, but the worktree's own folder holds the links that tell git where the repository is, and those became writable too.
  Imprint runs git in a worktree again when the next run of its Task starts there.
- **Keep the folder writable and run Imprint's own git with hooks and exec settings turned off.**
  The person's own git, and their editor's, would still run what a session wrote, and the list of settings that start a program is long and grows.
- **Snapshot the settings and hooks before a run and restore them after.**
  The person's editor runs git in their checkout while the run is under way.

## Consequences

- A Dispatched Codex session can no longer change the repository's settings or hooks from its sandbox; a command that tries is refused.
- Its commits work as before, through the escalation its note asks for.
  Each one is a request that Codex's automatic review answers.
- A change a session makes to the repository's other branches, tags or the main checkout's HEAD reaches the person when its run ends ([ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md)), and replace refs no longer change what Imprint merges ([ADR 0349](0349-imprints-git-and-dispatched-sessions-read-objects-without-replace-refs.md)).

## Invalidation conditions

- If Codex stops keeping a worktree's own git data read-only, so that commits work inside the sandbox without escalation, then Imprint still gives it none of the git folder, and the runner's note no longer mentions escalation.
- If Codex gains a way to name read-only paths inside a writable root, then a narrower writable set may be reconsidered.

## Validation

On 2026-12-05, in WSL on Linux x64, with `codex-cli 0.174.0-alpha.17` (from the VS Code extension), in a scratch repository with a worktree laid out as the Dispatcher makes them:
- with the git folder and a temp folder as writable roots, the repository's hooks folder was among what the session could write, and its commit still needed escalation;
- with the temp folder alone, the hooks folder was read-only to the session, and the commit went through after the reviewed escalation, as before.

`tests/test_dispatch_run.py`'s `test_codex_never_gets_the_repositorys_git_folder_to_write` fails before this change and passes with it; the Codex command line tests in `tests/test_dispatch_run.py`, `tests/test_dispatch_run_temp.py` and `tests/test_dispatch_clients.py` pass.

Not verified: Codex on native Windows and macOS.
