---
title: ADR 0400 — ADR landing commits are signed like the project's merges
description: When a project signs its commits, Imprint's published ADR renumbering and landing merge commits are signed the same way Deploy's merges are.
---

- Status: Accepted
- Date: 2026-12-06
- Amends: [ADR 0395](0395-deploy-and-land-merge-in-a-repository-of-imprints-own.md) — signing of published `commit-tree` commits ADR landing makes, not only Deploy's merge repository merges
- Related: [ADR 0394](0394-imprints-git-uses-only-its-own-transports-the-persons-signing-programs-and-gits-own-pack-programs.md), [landing](../dispatcher/landing.md)

## Context

Deploy's merge in Imprint's private merge repository signs with `merge_repo.signing` when the project has `commit.gpgSign` (ADR 0395).
ADR landing (`adr_landing.land`, `renumber`, and published picks) still made its pushed commits with bare `git commit-tree`, which signs only when asked (`-S`) and ignores `commit.gpgSign`.
A project that requires signed commits therefore refused Land's ADR renumbering tip even when Deploy's plain merges succeeded.

## Decision

Every `commit-tree` that ADR landing publishes — the renumbering commit, the landing merge, and a published pick — passes `merge_repo.signing`'s option for the repository the commit is made in.
Scratch commits (`_SCRATCH_IDENTITY`, `merge-file` one-file trees) stay unsigned and never invoke the signer.
The signing program remains the person's own, never one the repository names (ADR 0394).

## Rejected alternatives

- Signing every `commit-tree` including scratch merges: those commits are garbage-collected local helpers and must not call the person's signer.
- Leaving ADR landing unsigned and documenting a signing exception: remotes that require signed commits would still refuse the tip.

## Consequences

A project with `commit.gpgSign` gets signed ADR landing commits on the same terms as Deploy merges.
Projects without signing are unchanged.
Landing sessions that prepare a tip with picks sign those published picks too.

## Invalidation conditions

If git gains a `commit-tree` mode that honours `commit.gpgSign` without `-S`, drop the explicit option once every supported git has it.
If ADR landing moves into the merge repository, reuse that repository's existing signing path instead of signing in the project checkout.

## Validation

On Linux, a disposable signing stand-in signs the renumbering commit and the landing merge when `commit.gpgSign` is on, is not called for scratch commits or when signing is off, and a repository-named `gpg.program` never runs.
The existing ADR landing suite and Deploy merge signing test remain green.
