---
title: ADR 0350 — Checkpoints identify missing commits
description: A checkpoint keeps a missing commit as recorded with a local observation, and expands a commit abbreviation when Git resolves it.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0287](0287-agent-checkpoints-record-local-git-observations.md) — local commit resolution, warnings and evidence for Landing
- Related: [The Board](../tasks.md), [ADR 0306](0306-landing-judges-a-tasks-own-changes-and-only-a-fresh-copy-says-what-waits.md)

## Context

T-jddjh recorded a Dispatched checkpoint that contained a guessed full hash. Imprint kept the checkpoint and gave no feedback. The correct commit existed, but its hash differed after the first eight characters, so Review and later Landing could not use the recorded commit.

## Decision

Resolve the checkpoint commit with the local repository's Git object check inside the existing three-second budget. A resolved commit is recorded with its full hash. A definitive missing result preserves the supplied hash and records `commit_missing` on its checkpoint event. The reply asks the holder to take the hash from `git rev-parse HEAD`. A missing folder, ambiguous hash, Git failure or timeout leaves commit evidence unspecified.

Landing can use the missing observation on the device that recorded it when Git still cannot locate the Task's work. A peer can use its own repository evidence. The observation follows the checkpoint that supplied the Git location, including when a later progress note has no branch or commit.

## Rejected alternatives

- Reject a checkpoint with an unresolved commit. Its progress note is still valuable and a missing local object may exist on another device.
- Treat every Git failure as a missing object. A timeout or inaccessible checkout cannot establish that the object is absent.

## Consequences

Workers can correct a missing or mistyped hash while they hold the Task. Checkpoints written by older clients still replay and lack the optional field. The operation reads local objects and starts no fetch.

## Invalidation conditions

If the Git object query starts treating other repository failures as missing, tighten the distinction before using it as Landing evidence. If projects regularly checkpoint from separate clones on the same device, revisit how the checker chooses their repository.

## Validation

Linux tests use temporary repositories to exercise missing hashes, an expanded short hash, a Dispatched checkpoint, an absent project folder, and the existing Git deadline. Landing tests exercise the local-only interpretation of the observation. Native Windows and macOS execution remains unverified.
