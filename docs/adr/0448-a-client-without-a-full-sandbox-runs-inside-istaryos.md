---
title: ADR 0448 — A client without a full sandbox runs inside Istaryo's
description: On Linux and in WSL, Istaryo can confine a client's whole process with bubblewrap, check before each run that nothing leads out, and pass its own tools in over two named pipes.
---

- Status: Amended
- Date: 2026-12-16
- Scope: the sandbox and its check. No client runs in it until a runner of its own record uses it. Linux and WSL only.
- Amends: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its rejected alternative of a sandbox of Istaryo's own: a client that brings no sandbox, or one with ways out, can be eligible inside this one
- Amended by:
  - [ADR 0455](0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md) — its "Istaryo's tools": the server starts before the client, which starts only once the server answers
  - [ADR 0476](0476-istaryos-sandbox-trusts-nothing-a-client-left-behind.md) — its "What a run can write": which branch that is, what makes a folder a worktree, and what is done with the folders before and after a run
  - [ADR 0492](0492-native-windows-has-a-sandbox-of-istaryos-own.md) — its consequence that native Windows has no such sandbox
- Related: [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (what a Dispatched session may not do), [ADR 0260](0260-dispatched-codex-sessions-may-reach-loopback-addresses.md) (Codex's own sandbox), [ADR 0322](0322-a-hosted-cursor-session-runs-inside-cursors-own-sandbox-helper.md) (a hosted Cursor session's sandbox)

## Context

Alex asked for Grok and OpenCode as full clients, started by the Dispatcher like the others (2026-12-16).
ADR 0222 starts only clients with a sandbox or a check of each action, and set a sandbox of Istaryo's own aside as "a project of its own".

What both clients do on their own was tried in Ubuntu 26.04 on WSL, with Grok 2.0.15 and OpenCode 2.5.1:

- OpenCode has no sandbox. Its rules can refuse an action by name, and a shell command can do the same thing under another name.
- Grok's sandbox refuses writes outside the folder, and still starts `cmd.exe` and reaches Docker's socket. Each of the two runs anything with the person's full rights.
- Under Grok's sandbox a commit in a linked git worktree fails, because the repository's git folder is elsewhere. Every Dispatched session works in one.

A sandbox around the client has to let Istaryo's tools through.
Istaryo's MCP server cannot run inside it: with the runtime on Windows it is a Windows program, and on Linux it writes the data folder that the sandbox protects.

## Decision

[`sandbox.py`](../../imprint/sandbox.py) wraps a client's command line in bubblewrap.
[`sandbox.sh`](../../imprint/sandbox.sh) builds the mounts where the client runs, natively on Linux or inside the WSL distribution, so the paths it resolves are the ones the client sees.

**What a run can write.** Its worktree, its temp folder, the folders its runner names, and what a commit writes in the repository's git folder: `objects`, `lfs`, the folder its branch is in (`refs/heads/task` for `task/…`) with that folder's logs, and the worktree's own folder.
A repository that keeps its refs in `reftable` has them in one place, so there the whole of it is writable.
The rest of the system is read-only: `main`, the other branches outside that folder and the tags cannot be moved.
The repository's `config` and `hooks` are read-only too, since git runs what they say outside the sandbox.
The worktree's `.git` link, `gitdir` and `config.worktree` are held read-only for the same reason.

**Git's stand-in folder.** Git makes a lock file beside `packed-refs` whenever it ends a commit, a merge or a rebase, and leaves a rebase half done when it cannot.
Inside, the worktree therefore names a folder of the run's own as the repository's git folder, with a link to everything in the real one.
The lock lands in the stand-in, what is read is the real file, and git outside never sees the stand-in.
A run cannot pack the refs: its branch would go into a file that ends with the run.
Git outside may pack them meanwhile, so a file holds the branch's folder in place until the run ends.

**What a run cannot see.** `/tmp` and `/run` are empty folders of its own, which takes away Docker's socket, the person's systemd and D-Bus, and the sockets WSL starts Windows programs through.
The Windows drives are empty.
Istaryo's data folder, with its keys and pairings, and the temp folders of other runs are empty.
Known places of keys and sign-ins under the home folder, the folders of other clients, browsers' profiles and the shells' start and history files are empty, except the names the runner shows because they are the client's own.
Variables that hold a credential or lead to such a socket are removed, except a client's own `*_API_KEY`.

**What stays open.** The network, which the client needs to reach its model, and reading whatever is not hidden.
Cursor CLI's and Grok's own sandboxes leave the same two open.

**Istaryo's tools.** The server runs outside.
The client's MCP entry is a script in the run's temp folder that joins it to the server through two named pipes.
That folder is mounted read-only inside, where a pipe can still be written to, so a session cannot replace a pipe with a link and choose what the server outside writes to.
No port is opened and no token exists.
The server ends with the run.
It starts in the run's folder, which names the project, so Python is told to load no code from there, and a server whose own files lie where the run may write is refused.

**A check before each run.** `check` starts the sandbox where the client is about to start and tries each way out: a file in the home folder, one in the repository's git folder and one among its tags, Istaryo's data, the sockets and the Windows drives.
It first makes the same file in the home folder from outside, since a refusal inside proves nothing where nobody may write.
A tool the check needs and does not find counts as a way out.
Only an answer without any finding passes. Otherwise the client is unavailable, with the reason.

## Rejected alternatives

- **The client's own sandbox alone.** Grok's lets Windows programs and Docker's socket through, and OpenCode has none.
- **Show nothing of the home folder but what a run needs.** It would not depend on a list of sign-ins. Compilers, package caches and version managers live there under names that differ for each project, and a build fails without them.
- **The whole of `refs` writable.** A run could move `main` or a tag. Istaryo tells the person of such a change when a run ends ([ADR 0348](0348-imprint-tells-the-person-when-a-dispatched-runs-repository-changed-outside-the-task-branches.md)), but the commands they run meanwhile would already use it.
- **The repository's git folder writable, with `config` and `hooks` read-only inside it.** A read-only mount over one file ends when someone outside replaces that file, and `git config` replaces it (measured 2026-12-16). From then on the session writes the file git reads outside.
- **Istaryo's server on a local port with a token.** The token would sit in a file the session can read, and other programs on the device could reach the port.
- **A container per run.** It needs Docker or Podman on the device and an image that has the client and the project's own tools.

## Consequences

- bubblewrap must be installed where the client runs. Without it, or where the system forbids its namespaces, the client is unavailable and says why.
- A session can read most of the home folder, including other projects and a sign-in kept in a place the list does not name. It can also send what it reads over the network, as with the other clients' sandboxes.
- A session can reach programs that listen on the device, and a program that asks for nothing is open to it.
  The memory store asks for its key and the dashboard asks for its secret before it acts for the person ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)); both are in the data folder the session cannot see.
  What the dashboard shows without that secret, the session can read.
- A session commits on the branch it starts on. Making another branch or a tag, stashing, fetching and changing the repository's settings are refused.
- Inside, `git rev-parse --git-common-dir` and `git worktree list` name the stand-in folder.
- A run that is killed may leave its `istaryo-….lock` file in the branch's folder. Git ignores it.
- A tool that needs Docker, systemd or a Windows program does not work in a run.
- Git's own upkeep is switched off in a run, because packing refs needs a part of the git folder that stays read-only.
- On native Windows and on macOS there is no such sandbox, so a client that depends on it is not started there.

## Invalidation conditions

- If a way out of the sandbox is found that `check` does not try, stop dispatching the clients that depend on it until the check tries it and the sandbox closes it.
- If OpenCode gains a sandbox, or Grok's closes these ways out and allows a commit in a worktree, compare it with this one and drop this one where it adds nothing.
- If a git release stops following exactly five links from `packed-refs` before it makes the lock, then commits inside report that they cannot make it, and the stand-in needs another shape.
- If WSL starts Windows programs through something other than its sockets in `/run`, review what is hidden.

## Validation

- `tests/test_sandbox.py` runs the real sandbox in WSL's Ubuntu 26.04 with bubblewrap 0.11.1, with a home folder, a repository and a worktree of its own: the work and its commit succeed, fourteen other writes are refused, keys, sign-ins and Istaryo's data are out of sight, the sockets and credentials are gone, and the pipes reach a server that ends with the run.
- The same tests end a rebase with a conflict, a cherry-pick and a merge inside, pack the refs outside during a run and try to pack them inside: the branch moves, stays in the repository, and `main` and the tags do not change.
- Each of twenty deliberate breaks of the script and its wrapper made a test fail or hang.
- On the same system `check` passed for a linked worktree and for a plain folder with the Windows drives mounted.
- The real-sandbox tests are skipped where bubblewrap is missing or may not make its namespaces.
- A security review on 2026-12-16 found no way out. What it found open is closed here, except the programs that listen on the device (see Consequences).
- Not verified: native Linux outside WSL, distributions other than Ubuntu 26.04, a home folder on a network drive, and reaching the Windows host over vsock from inside.
