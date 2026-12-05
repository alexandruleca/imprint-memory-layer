---
title: ADR 0350 — Fact ends sync between capable peers
description: Paired devices that can update a held fact reconcile its end time as a version and keep the latest end.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0116](0116-paired-devices-send-only-what-the-other-lacks-in-stored-chunks.md) — fact end times become manifest versions between peers that can apply them
- Related: [Sync](../sync.md), [ADR 0060](0060-redact-secrets-before-memories-are-stored.md)

## Context

T-wwseb found that ending a fact on one device left it active in the peer's knowledge graph and wake-up context. The manifest compared fact membership with version zero, and the importer skipped the held copy. The Board recorded the decision to propagate fact endings.

## Decision

Keep the fact key based on subject, predicate, object and `valid_from`. When both devices advertise `fact_ends`, an open fact has version zero and an ended fact has its end timestamp as the version. An incoming end updates the held copy only if it is newer. If redaction replaces the held text, the replacement keeps the latest end from either copy.

Peers without `fact_ends` still compare fact membership and receive missing facts in the existing record format. The capability changes the device's digest so a peer upgrade triggers reconciliation even when the records themselves have stayed the same.

## Rejected alternatives

- Keep endings local and document the limitation. This leaves stale facts in the peer's active context after the person or an agent ended them.
- Always compare end timestamps. A previous release would ask for the ended record again during reconciliation because its manifest cannot represent the updated version.

## Consequences

Ending a fact makes it disappear from the active view on capable peers when paired sync runs. Its history and original identity remain. If peers record different end times, the later timestamp wins. There is no graph schema change or requirement to upgrade both devices at once.

## Invalidation conditions

If the graph adds an explicit operation to reopen or edit facts, revise the end-only ordering to represent those transitions. If mixed-version pairs resend facts that the receiver already has, check the negotiated membership-only comparison before changing retry behavior.

## Validation

Linux tests cover exporting and importing an ended fact through the paired manifest and chunk path, keeping an end after older copies arrive, and mixed-version exchanges through the local test relay. Native Windows and macOS execution remains unverified.
