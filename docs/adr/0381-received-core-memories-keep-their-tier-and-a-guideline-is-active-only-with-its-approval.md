---
title: ADR 0381 — Received core memories keep their tier, and a guideline is active only with its approval
description: A core memory a paired device sends keeps the tier this device holds and becomes an active guideline only with its approval stamp, and a core memory without an origin, or a skill whose origin is missing or unknown, is kept as an agent's, not the person's.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0129](0129-core-memories-are-user-approved-and-start-every-session.md) — a received version is kept only in a state a change on a device could give it: active only with its approval stamp, and an agent's when it names no origin
  - [ADR 0143](0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md) — a received version keeps the tier this device holds, and a received guideline is active only with its approval stamp
- Related: [ADR 0168](0168-skills-and-personas-are-kept-once-and-synced-to-paired-devices.md) (skills sync; an item without a known origin is kept as an agent's), [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) (the person's approvals on the dashboard need its secret), [sync](../sync.md), [threat model](../threat-model.md)

## Context

Core memories sync to paired devices one record at a time, and the newest change of each wins ([ADR 0129](0129-core-memories-are-user-approved-and-start-every-session.md)).
On a device, two rules hold for every change ([`core_memories.py`](../../imprint/core_memories.py)):

- **No change moves a core memory between tiers.** `record()` makes records, `add()` and `propose_guideline()` make guidelines, and `update()` changes text, kind, scope, covers and state but never the tier ([ADR 0143](0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md)).
- **Only the person makes a guideline active, and that stamps it.** `add()` (written by the person) and `update(state='active')` (the person's approval or restore on the dashboard) set `approved_at`; returning one to proposed clears it.

`import_records` stored what the sender sent instead: its tier, state, `approved_at` and origin, with a missing origin taken as `user`.
A newer version replaced the held row whole, its tier included.
So whether a guideline in every session's handshake had been approved by the person rested on the software of every paired device, not on this device's own rules.
The registry's import ([`registry.py`](../../imprint/registry.py)) likewise took a missing or unknown origin as `user`.
The audit of 2026-12-05 (T-32wn6) verified both on dev at 088a054b.

Paired devices are trusted as the person's own ([threat model](../threat-model.md)); this record keeps a faulty or outdated release on one of them from storing states here that no change on a device produces.

What every release sends, from the history of both modules:

- `export` in `core_memories.py` has returned every column, `origin` and `approved_at` included, since core memories were added (cbc4f625, 2026-11-04).
- Since that commit, `add()` and every move to active have stamped `approved_at`; since [ADR 0143](0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md) (b04ec5a8) only a guideline's move does.
  Rows from before [ADR 0143](0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md) that the person wrote were made by `add()`, so they carry the stamp too.
- The registry's `export` has returned the `origin` column since skills were added (baa1c6b4, 2026-11-09).

A guideline approved on any release therefore arrives with `approved_at`, and an item from any release arrives with its origin.

## Decision

`core_memories.import_records` keeps a received version only in a state a change on a device could give it:

- **A held core memory keeps its tier.** A newer version replaces its text, kind, scope, state, stamps and the rest, but not its tier.
  A record that arrives as a guideline stays a record, without `amends` or covers, and a guideline that arrives as a record stays a guideline.
  A core memory not held here takes the tier it was sent with, or, from a release before tiers, the tier its origin gives.
- **A guideline is active only with its approval stamp.** A guideline that arrives active without `approved_at` is kept as a proposal, which the person approves or rejects on the Core memories page.
  Records are kept as before: no session receives them, and one sent as a proposal is kept active.
- **No origin is not the person's.** A core memory with no origin, or one no release writes (anything but `user`, `agent` and `organize`), is kept as `agent`'s, and so is one that names `user` without `approved_at`.
- **Undoing a rewrite brings back only what was approved.** When the person undoes the approval of a rewrite, the guideline it replaced comes back active only if it carries an approval stamp; one that never had one comes back as a proposal.
  From a release before tiers such a version becomes a record.

`registry.import_records` keeps a skill or persona with a missing or unknown origin as `agent`, a new origin in the registry's vocabulary (`ORIGINS`); it gates nothing, and the Skills page shows it as written in Imprint, as it shows `user` and `client`.

The paired import in [`sync_ws.py`](../../imprint/sync_ws.py) is the only caller of both imports, so the rules hold for every sync.

## Rejected alternatives

- **Accept origin `user` as approval when `approved_at` is missing.**
  The audit suggested it as a fallback for releases that might not send the stamp.
  No release sends a guideline the person wrote without one (Context), so the fallback would admit only versions no release makes.
- **Skip a version that breaks these rules.**
  The held version would keep an older `updated_at` than the sender's, and `sync_delta.wanted` sends every key the other device holds older, so the same version would arrive on every sync.
  Keeping it as a proposal ends the exchange and shows the person its text.

## Consequences

- A guideline approved on a paired device activates here after sync, as before: its version carries the stamp.
- A guideline that arrives active without a stamp waits on the Core memories page as a proposal.
  Approving it stamps a newer version, which then syncs back to the sender.
  Until then the two devices hold it in different states with the same `updated_at`, and neither sends it again.
- A record cannot become a guideline through sync, and a guideline cannot become a record.
- Devices on earlier releases still import as before.
  They keep a skill or persona sent with the origin `agent` as `user`, by their own rule, as they kept one with no origin before; a device on this release sends `agent` for an item it received without an origin.
- A record that names `user` with a stamp keeps that origin; it reaches no session, and no release makes one.

## Invalidation conditions

- If a change on a device comes to move a core memory between tiers, for example promoting a record to a guideline, the import must carry that move, and the held tier rule is reopened.
- If the person's approval comes to be recorded other than by `approved_at`, for example as a signed approval, the import checks that instead.
- If a registry item's origin comes to decide what the item may do, its default for an unknown origin is reviewed with it.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:

- `tests/test_core_memories.py`:
  - `test_an_imported_version_keeps_the_held_tier`: a newer version that names the other tier, active and stamped, leaves a record a record and a proposal a proposal, and no guideline reaches `session_text` or `guidance`;
  - `test_an_imported_guideline_is_active_only_with_the_users_approval`: active guidelines without a stamp, one naming `user` among them, are kept as proposals; the person's approval here and stamped versions from a paired device make them active;
  - `test_an_imported_version_without_an_origin_is_an_agents`: versions without an origin, or naming `user` without a stamp, are kept as `agent`'s, and one from before tiers becomes a record.
- `tests/test_registry.py`, `test_an_item_received_without_a_known_origin_is_not_the_users`: missing and unknown origins are kept as `agent`, and `user` and `adopted` as sent.
- All four fail on dev at 4ce8f7e6 and pass with this change.
  Each guard was removed in turn (the held tier, the stamp check, the `agent` default, the `user` check, the registry's default), and at least one of them failed each time.
- `test_records_from_a_device_before_tiers_take_their_tier_from_their_origin` now gives the row the person wrote there the approval stamp every release sends.
- The full Python suite (`scripts/run-tests.py -j 2`) passes: 3,081 tests, 10 skipped.
- The dashboard's type check and ESLint pass with the registry's new origin in `SkillItem`.

Not verified: a sync between two devices on different releases.
