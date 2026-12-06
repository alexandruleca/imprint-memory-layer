---
title: ADR 0391 — Imprint pushes with hooks off and uploads LFS itself
description: Imprint disables hooks on every push and uploads Git LFS objects itself before publishing a ref.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0379](0379-imprints-git-runs-no-hook-or-fsmonitor-program-a-repositorys-settings-name.md) — pushes use the same hooks isolation as other Imprint Git commands
- Related: [ADR 0387](0387-imprints-git-runs-no-merge-driver-filter-or-diff-program-a-repositorys-own-settings-define.md) (Git LFS program settings), [threat model](../threat-model.md), [dispatcher worktrees](../dispatcher/worktrees.md)

## Context

Review, Deploy and Land publish commits through Imprint's Git helper.
The push needs the same hooks isolation as other Git commands, while repositories configured for Git LFS need their objects uploaded with the commits that reference them.

## Decision

Imprint pushes with hooks disabled, including when it deletes a remote branch.
For an LFS-configured checkout, Imprint resolves the commit, invokes Git LFS directly to upload its objects, and publishes that same commit only after the upload succeeds.
The upload uses built-in transfers and refuses configured extension or transfer programs, following ADR 0387's rule against running programs selected by repository settings.

## Rejected alternatives

Recognizing and running the installed Git LFS hook would make the boundary depend on the hook contents shipped by each Git LFS version.
Keeping the previous push behavior would leave push and the other Git operations with different hooks guarantees.

## Consequences

The person's Git configuration stays in place, so their own pushes still use their configured hooks.
Automatic LFS uploads require Git LFS installed and the LFS filter configured in the checkout's effective Git settings.
A missing object or failed upload stops the ref update.
An upload can finish before Git rejects the ref update, for example when a Deploy lease has become stale.

## Invalidation conditions

If Git LFS changes how transfer programs are selected, revalidate the push boundary before adopting that version.

## Validation

On Linux, the push command test checks the hooks path and a normal push checks the person's hook.
The Git LFS 3.7.1 test observes an uploaded object in a local bare remote and verifies an upload failure leaves the new ref unpublished.
Native Windows, WSL from a Windows service, macOS and hosted LFS endpoints remain unverified.
