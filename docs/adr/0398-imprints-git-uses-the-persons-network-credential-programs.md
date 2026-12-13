---
title: ADR 0398 — Imprint's git uses the person's network credential programs
description: Imprint uses SSH and credential programs from system and global Git settings, including the person's conditional includes.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) — the settings that can choose network credential programs
- Amended by:
  - [ADR 0422](0422-imprint-reads-a-wsl-distributions-network-program-variables-once-per-server.md) — when the environment of the WSL distribution that runs git is read
  - [ADR 0423](0423-imprints-git-takes-the-ssh-and-askpass-programs-in-gits-own-order.md) — the order of the person's settings and the inherited variables for the SSH command and askpass program

## Context

Imprint fetches bases, publishes branches and checks out worktrees outside the
client sandbox. A checkout can also start Git LFS. The repository and linked
worktree can supply their own SSH command, askpass program or credential helper.
Imprint needs to take these program choices from settings the person controls.
The person may still need a deploy key or a credential helper for one repository.

## Decision

Imprint's Git commands that can reach a remote, including Git LFS during
checkout, set `GIT_SSH_COMMAND` and `GIT_ASKPASS` on every invocation. Use the
person's effective system or global value when set. Otherwise, SSH uses an
inherited `GIT_SSH_COMMAND`, the shell-quoted inherited `GIT_SSH`, or `ssh`,
in that order. Askpass uses an inherited `GIT_ASKPASS`, `SSH_ASKPASS`, or an
empty value, in that order. For WSL, read the environment in the distribution
that will run Git.

Every invocation also clears Git's accumulated credential helpers before
replaying the system and global entries, in order. Preserve duplicate
entries, URL subsections and the person's own empty-list resets. These
overrides apply on every invocation, whatever the repository's own settings
hold.

Read configuration in the actual checkout. Git evaluates the person's
global `includeIf` rules using the directory it sees there. A per-repository
deploy key can be configured through a global `includeIf "gitdir:…"`.

## Rejected alternatives

- Let the person approve repository-selected programs once from the dashboard.
  This would add a permission prompt and saved approvals for program values
  that the repository can change.
- Keep the existing behavior and describe it as a residual risk. This would
  leave repository settings in control of programs that Imprint launches.

## Consequences

Existing system and global programs still apply. A deploy key selected only
by repository settings must be moved to a global conditional include for
Imprint to use it. These overrides apply to Imprint's Git subprocesses and
do not modify Git configuration on disk.

## Invalidation conditions

- If Git or Git LFS stops honoring these inherited overrides, reopen this
  decision and isolate configuration for the affected command.
- If the person's global conditional settings do not resolve for a supported
  worktree location, re-check Git's context there before claiming support.

## Validation

- Linux under WSL2, Git 2.53.0. Disposable system, global, repository and
  linked-worktree config files exercised Git's scoped reads and effective
  command settings. The regressions failed on the previous code and passed
  with the overrides. They check the effective settings computed for fetch, push, ls-remote,
  checkout and the explicit Git LFS command path. A
  checkout test also checked the settings inherited by a test LFS filter.
- Git LFS 3.7.1 also downloaded and checked out a fixture from an
  authenticated loopback server using a disposable global helper. The local
  configuration reset the helper list, and Imprint restored the global helper
  for the transfer. A real Git credential lookup kept the person's global
  helper whatever the repository's own settings held when the command ran.
  Native Windows and macOS were not exercised.
