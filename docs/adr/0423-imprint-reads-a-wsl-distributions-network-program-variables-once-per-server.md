---
title: ADR 0423 — Imprint reads a WSL distribution's network program variables once per server
description: The SSH and askpass variables of the WSL distribution that runs Imprint's git are read once per distribution and kept for the life of the process that runs Imprint's git, as that environment cannot change while it runs.
---

- Status: Accepted
- Date: 2026-12-13
- Amends: [ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md) — when the environment of the WSL distribution that runs git is read
- Related: [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md), [worktrees](../dispatcher/worktrees.md)

## Context

[ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md) takes the inherited `GIT_SSH_COMMAND`, `GIT_SSH`, `GIT_ASKPASS` and `SSH_ASKPASS` of a WSL project from the distribution that runs git.
Imprint read them with one more `wsl.exe` on every command that replaces the repository's settings: status, checkout, merge, fetch, push and content reads (T-tr0vz, from the re-review of T-8svax).
Those commands share deadlines such as the 3 s of a checkpoint's git reads (`checkpoint_git`) and landing's reads.
On 2026-12-13, in WSL2 through Windows interop, that read took a median 171 to 176 ms, as long as `wsl.exe --exec true`, and a `status` on a WSL project took a median 531 to 565 ms.
A distribution's `wsl.exe --exec` environment is WSL's own defaults plus the variables `WSLENV` carries from the environment of the process that starts `wsl.exe`.
It reads no shell profile and no `/etc/environment`: the `PATH` there, which adds `/snap/bin`, was absent from it.
Nothing in Imprint's server changes `WSLENV` or those four variables in its own environment while it runs.

## Decision

Imprint reads the four variables once per distribution and keeps them for the life of the process that reads them, as it keeps the distribution's home folder (`wsl.home`; `_wsl_programs` in [`git.py`](../../imprint/dispatch/git.py)).
The values are keyed by the distribution's name and never dropped while the process runs.
A change to `WSLENV` or to those variables on Windows reaches Imprint's git when the process that runs it restarts, as it reaches that process's own environment: the dashboard server, or for landing's background fetches the agent client's Imprint MCP server or the `imprint` CLI.
A read that fails is not kept, so the next command reads again.
The rest of ADR 0398 stands: the person's system and global settings are still read in the checkout for every command, and every invocation still sets the SSH command and askpass program.

## Rejected alternatives

- **Read on every command, as before.** It costs one `wsl.exe` of about 170 ms per command for values that cannot change while the server runs.
- **Skip the read only for commands that reach no remote.** Fetch, push, checkout and merge can all reach one, through git-lfs or a lazy fetch, so they would still pay on every call, and the list of commands that reach none would be one more list to keep right.

## Consequences

- A command that replaces the repository's settings on a WSL project starts one `wsl.exe` fewer, except the first per distribution: a `status` took a median 324 to 396 ms instead of 531 to 565 ms.
- A person who changes `WSLENV` or those variables on Windows restarts the dashboard server and their agent clients for Imprint's git to see the change.
- A distribution removed and installed again under the same name keeps the values read before, which come from the same Windows environment.

## Invalidation conditions

- If WSL's `--exec` environment starts to include variables the distribution sets itself, such as from a profile, `/etc/environment` or systemd, read them on every command again or drop the kept values when the distribution restarts.
- If Imprint's server starts to change `WSLENV` or those variables in its own environment while it runs, drop the kept values when it does.

## Validation

- On 2026-12-13, in Linux under WSL2 (Ubuntu 26.04, git 2.53.0), the server's code ran `wsl.exe` through Windows interop back into the same distribution, on a throwaway repository, in two interleaved rounds of 20 runs before and after the change:
  - `wsl.exe --exec true`: a median 167 to 185 ms;
  - the read of the four variables: a median 171 to 176 ms before, 0 ms after its first run (164 to 166 ms);
  - `status` on a WSL project: a median 531 to 565 ms before, 324 to 396 ms after.
- `wsl.exe --exec env` in that distribution listed WSL's defaults and `WSLENV`'s variable only.
- `tests/test_dispatch_git_programs.py`: a distribution is read once across commands, a failed read is read again, and a kept read needs no time left; the distribution's values reach the `wsl.exe … env` argument list of a fetch, and Windows' own `GIT_SSH`, `GIT_SSH_COMMAND` and askpass programs do not, which fails when the server's own environment is taken instead.
- Not run from a native Windows runtime, where the server starts `wsl.exe` itself rather than through interop and the cost of each call may differ.
