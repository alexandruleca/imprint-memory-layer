---
title: ADR 0445 — A client without a full sandbox runs inside Istaryo's
description: On Linux and in WSL, Istaryo can confine a client's whole process with bubblewrap, check before each run that nothing leads out, and pass its own tools in over two named pipes.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: the sandbox and its check. No client runs in it until a runner of its own record uses it. Linux and WSL only.
- Amends: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its rejected alternative of a sandbox of Istaryo's own: a client that brings no sandbox, or one with ways out, can be eligible inside this one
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

**What a run can write.** Its worktree, its temp folder, the folders its runner names, and what a commit writes in the repository's git folder: `objects`, `refs`, `logs`, `reftable`, `lfs` and the worktree's own folder.
The rest of the system is read-only.
The repository's `config` and `hooks` are not among them, since git runs what they say outside the sandbox.
The worktree's `.git` link, `commondir`, `gitdir` and `config.worktree` are held read-only for the same reason.

**What a run cannot see.** `/tmp` and `/run` are empty folders of its own, which takes away Docker's socket, the person's systemd and D-Bus, and the sockets WSL starts Windows programs through.
The Windows drives are empty.
Keys, sign-ins and the folders of other clients under the home folder are empty, except the names the runner shows because they are the client's own.
Variables that hold a credential or lead to such a socket are removed, except a client's own `*_API_KEY`.

**What stays open.** The network, which the client needs to reach its model, and reading whatever is not hidden.
Cursor CLI's and Grok's own sandboxes leave the same two open.

**Istaryo's tools.** The server runs outside.
The client's MCP entry is a script in the run's temp folder that joins it to the server through two named pipes.
That folder is mounted read-only inside, where a pipe can still be written to, so a session cannot replace a pipe with a link and choose what the server outside writes to.
No port is opened and no token exists.
The server ends with the run.

**A check before each run.** `check` starts the sandbox where the client is about to start and tries each way out: a file in the home folder, one in the repository's git folder, the sockets and the Windows drives.
It first makes the same file in the home folder from outside, since a refusal inside proves nothing where nobody may write.
A tool the check needs and does not find counts as a way out.
Only an answer without any finding passes. Otherwise the client is unavailable, with the reason.

## Rejected alternatives

- **The client's own sandbox alone.** Grok's lets Windows programs and Docker's socket through, and OpenCode has none.
- **The repository's git folder writable, with `config` and `hooks` read-only inside it.** A read-only mount over one file ends when someone outside replaces that file, and `git config` replaces it (measured 2026-12-16). From then on the session writes the file git reads outside.
- **Istaryo's server on a local port with a token.** The token would sit in a file the session can read, and other programs on the device could reach the port.
- **A container per run.** It needs Docker or Podman on the device and an image that has the client and the project's own tools.

## Consequences

- bubblewrap must be installed where the client runs. Without it, or where the system forbids its namespaces, the client is unavailable and says why.
- A session can read most of the home folder, including other projects. It can also send what it reads over the network, as with the other clients' sandboxes.
- A tool that needs Docker, systemd or a Windows program does not work in a run.
- Git's own upkeep is switched off in a run, because packing refs needs a part of the git folder that stays read-only.
- On native Windows and on macOS there is no such sandbox, so a client that depends on it is not started there.

## Invalidation conditions

- If a way out of the sandbox is found that `check` does not try, stop dispatching the clients that depend on it until the check tries it and the sandbox closes it.
- If OpenCode gains a sandbox, or Grok's closes these ways out and allows a commit in a worktree, compare it with this one and drop this one where it adds nothing.
- If WSL starts Windows programs through something other than its sockets in `/run`, review what is hidden.

## Validation

- `tests/test_sandbox.py` runs the real sandbox in WSL's Ubuntu 26.04 with bubblewrap 0.11.1, with a home folder, a repository and a worktree of its own: the work and its commit succeed, ten other writes are refused, keys and sign-ins are out of sight, the sockets and credentials are gone, and the pipes reach a server that ends with the run. Seven deliberate breaks of the script each made a test fail or hang.
- On the same system `check` passed for a linked worktree and for a plain folder with the Windows drives mounted.
- The real-sandbox tests are skipped where bubblewrap is missing or may not make its namespaces.
- Not verified: native Linux outside WSL, distributions other than Ubuntu 26.04, and a home folder on a network drive.
