---
title: ADR 0424 — Imprint's git takes the SSH and askpass programs in git's own order
description: An inherited GIT_SSH_COMMAND or GIT_ASKPASS outranks the person's own core.sshCommand or core.askPass, which outrank GIT_SSH and SSH_ASKPASS, as git itself takes them.
---

- Status: Accepted
- Date: 2026-12-13
- Amends: [ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md) — the order of the person's settings and the inherited variables for the SSH command and askpass program
- Related: [ADR 0423](0423-imprint-reads-a-wsl-distributions-network-program-variables-once-per-server.md), [worktrees](../dispatcher/worktrees.md)

## Context

[ADR 0398](0398-imprints-git-uses-the-persons-network-credential-programs.md) put the person's system and global settings before the variables Imprint's server inherited.
Its SSH command was `core.sshCommand`, else `GIT_SSH_COMMAND`, else `GIT_SSH`, else `ssh`, and its askpass program `core.askPass`, else `GIT_ASKPASS`, else `SSH_ASKPASS`, else none.
git itself puts the variable first.
In git 2.53, `get_ssh_command` in `connect.c` returns `GIT_SSH_COMMAND` before `core.sshCommand`, and only then does `git_connect` take `GIT_SSH`, else `ssh`.
`git_prompt` in `prompt.c` takes `GIT_ASKPASS`, then `core.askPass`, then `SSH_ASKPASS`.
With both set, Imprint's fetches and pushes therefore authenticated differently from the person's own git and from Dispatched sessions' git in the same environment (T-tr0vz, from the re-review of T-8svax).
Both sources are the person's: the server's environment and their system and global settings.
The repository's own settings count in neither order.
The person chose to follow git's order on 2026-12-13.

## Decision

Imprint's git takes the SSH command as git does: an inherited `GIT_SSH_COMMAND`, else the person's `core.sshCommand`, else the inherited `GIT_SSH`, shell-quoted, else `ssh`.
It takes the askpass program as git does: an inherited `GIT_ASKPASS`, else the person's `core.askPass`, else the inherited `SSH_ASKPASS`, else none.
An empty `GIT_ASKPASS` means no askpass program, as it does to git.
The inherited variables are those of the process that runs Imprint's git: the dashboard server, or for the fetches that attaching a Task's landing starts in the background, the agent client's Imprint MCP server or the `imprint` CLI.
For a WSL project they are the distribution's ([ADR 0423](0423-imprint-reads-a-wsl-distributions-network-program-variables-once-per-server.md)), in landing's git too, to which Deploy hands them (`adr_landing.configure`).
The person's settings are still the system and global ones, read in the checkout with their includes; the repository's own local and worktree settings never count.
Imprint still passes its choice as `GIT_SSH_COMMAND` and `GIT_ASKPASS` on every invocation, so no setting git reads later can replace it.
This holds for the Dispatcher's git and landing's git (`_network_programs` in [`git_isolation.py`](../../imprint/git_isolation.py)).

## Rejected alternatives

- **Keep the person's settings first, as ADR 0398 had them.** Imprint's git would keep authenticating differently from git in the same environment, since git 2.53's `connect.c` and `prompt.c` take the variable before the setting. Both sources are the person's, so no security reason favours that difference, and the person chose to match git.

## Consequences

- When the dashboard server's environment holds `GIT_SSH_COMMAND` or `GIT_ASKPASS`, it now wins over the person's `core.sshCommand` or `core.askPass`.
- That includes a deploy key named in a global `includeIf "gitdir:…"` include, as ADR 0398 advises: an inherited `GIT_SSH_COMMAND` outranks it in Imprint's git, as it does in the person's own git, so such a key needs an environment without that variable in every process that runs Imprint's git.
- `GIT_SSH` and `SSH_ASKPASS` still rank below the person's settings, so a setup with only those variables, or none, is unchanged.
- For a WSL project the variables are the distribution's, which Windows' own `GIT_SSH` never reaches.
- **Migration:** none.
- **Rollback:** an earlier release puts the person's settings first again.

## Invalidation conditions

- If a release of git changes the order in which it takes `GIT_SSH_COMMAND`, `core.sshCommand` and `GIT_SSH`, or `GIT_ASKPASS`, `core.askPass` and `SSH_ASKPASS`, follow that order here.
- If Imprint's server starts to set `GIT_SSH_COMMAND` or `GIT_ASKPASS` in its own environment, that value would outrank the person's settings, so leave it out of the inherited variables.

## Validation

- On 2026-12-13, in Linux under WSL2 (Ubuntu 26.04, git 2.53.0), `tests/test_dispatch_git_programs.py` checks each slot of the order on a real repository, through the Dispatcher's git and landing's git, and through the `wsl.exe … env` argument list of a WSL project in the Dispatcher's git and in landing's git as Deploy configures it, while the repository's own settings name other programs:
  - an inherited `GIT_SSH_COMMAND` outranks the person's `core.sshCommand`;
  - an inherited `GIT_ASKPASS`, an empty one included, outranks `core.askPass`;
  - the person's settings outrank `GIT_SSH` and `SSH_ASKPASS`;
  - `GIT_SSH`, quoted, and `SSH_ASKPASS` come next;
  - with nothing set, `ssh` runs and no askpass program.
- The first two failed under ADR 0398's order on both paths; the others passed before and after, as the two orders agree there.
- Every WSL case through landing's git failed until Deploy handed it the distribution's variables: Windows' own `GIT_SSH_COMMAND` and askpass program reached git in the distribution.
- Through the real `wsl.exe` back into the same distribution, with `GIT_SSH_COMMAND` and a global `core.sshCommand` each naming a program that records its run, Imprint's `ls-remote` over ssh ran the person's program before the change and the inherited one after, as git 2.53's own `ls-remote` did in the same setup.
- Native Windows and macOS were not exercised.
