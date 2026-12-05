---
title: ADR 0396 — Imprint's git uses the person's network credential programs
description: Imprint uses SSH and credential programs from system and global Git settings, including the person's conditional includes.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md) — the settings that can choose network credential programs

## Context

Imprint fetches bases, publishes branches and checks out worktrees outside the
client sandbox. A checkout can also start Git LFS. The repository and linked
worktree can supply their own SSH command, askpass program or credential helper.
Imprint needs to take these program choices from settings the person controls.
The person may still need a deploy key or a credential helper for one repository.

## Decision

Imprint's Git commands that can reach a remote, including Git LFS during
checkout, replace repository and worktree choices for `core.sshCommand`,
`core.askPass` and credential helpers. For SSH and askpass, use the effective
system or global value when the person sets one. With neither, use `ssh`
and an empty askpass setting. When the repository specifies a credential
helper, reset Git's accumulated helper list and replay system and global
helper entries in order. Preserve duplicate entries, URL subsections and
the person's own empty-list resets.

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
  with the overrides. They cover fetch, push, ls-remote, checkout and the
  explicit Git LFS command path through the shared configuration layer. A
  checkout test also checked the settings inherited by a test LFS filter.
- Git LFS 3.7.1 also downloaded and checked out a fixture from an
  authenticated loopback server using a disposable global helper. The local
  configuration reset the helper list, and Imprint restored the global helper
  for the transfer. Native Windows and macOS were not exercised.
