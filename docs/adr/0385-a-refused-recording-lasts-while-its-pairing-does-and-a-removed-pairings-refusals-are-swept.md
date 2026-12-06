---
title: ADR 0385 — A refused recording lasts while its pairing does, and a removed pairing's refusals are swept
description: A receiving device refreshes the refusals it keeps for a pairing only in the datasets both devices exchange, keeps a refused recording while the sender does not list it until it holds the recording again or the pairing ends, and sweeps the refusals of pairings that no longer exist; dropping them never fails a pairing.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0365](0365-a-device-that-only-receives-keeps-refusing-what-it-deleted-and-its-sender-stops-offering-it.md) — when a kept refusal of a recording ends, which datasets a sync refreshes, and what happens to the refusals of a removed pairing
- Related: [ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md) (recordings sync between devices that both turned it on), [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md) (deletions), [sync](../sync.md#automatic-sync-between-paired-devices)

## Context

A device that only receives from another keeps its deletions as refusals for that pairing, for as long as the sender holds the key ([ADR 0365](0365-a-device-that-only-receives-keeps-refusing-what-it-deleted-and-its-sender-stops-offering-it.md)).
It learns what the sender holds from the sender's manifest, and each sync replaced the pairing's refusals with those the manifest still names.
- The recordings manifest lists finished recordings only, and none at all while either device does not sync recordings ([ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md)). A recording the sender is transcribing, or holds while recordings are off, was missing from it, so its refusal ended although the sender still held it.
- A sync under way while its pairing is removed can keep a refusal after the removal has dropped the pairing's refusals. A removal whose clean-up failed leaves them too. Nothing removed those rows later.
- Pairing a device again drops what the replaced pairing kept, and a failure there stopped the new pairing's handshake after the pairing was saved.

## Decision

- **Only the datasets both devices exchange are refreshed.** Memories always; recordings only when both devices sync them. A sync between devices that do not exchange recordings leaves recording refusals as they are.
- **A refused recording lasts while its pairing does.** It ends when this device holds the recording again or the pairing ends, not when the sender leaves it out of its manifest.
  A refused memory ends, as before, when the sender's manifest no longer lists it: that manifest lists every memory the sender holds.
- **Refusals of pairings that no longer exist are swept** each time a sync keeps refusals for a pairing.
- **Dropping a replaced or removed pairing's refusals never fails the pairing.** A failure is logged, and the next sweep removes what is left.
- Nothing about refusals leaves this device but the keys the sender lists now, named as refused, as before.

## Rejected alternatives

- **List every held recording in the manifest, whatever its status.** The manifest also decides what is sent; a recording being transcribed would be offered and sent before it is finished.
- **Keep the time each refusal was last seen listed and end it after a grace period.** It needs a new column. A release with ADR 0365 but without this record inserts refusals by position and would fail on the wider table after a rollback.
- **Sweep only in `imprint sync remove`.** The sync that outlived the removal writes after the removal ends, so only a later write can see that its pairing is gone.

## Consequences

- A refused recording stays refused for the life of the pairing, even when the sender has deleted it. That costs one row with an id; it is never sent anywhere.
- A device paired again keeps its new pairing even when the old pairing's refusals could not be dropped at once.
- **Migration:** none. The refusals table is unchanged; rows of pairings that no longer exist go at the next sync that keeps refusals.
- **Rollback:** an earlier release reads and replaces the same rows as before.

## Invalidation conditions

- If the recordings manifest comes to list every recording a device holds, then a refused recording can end when the sender no longer lists it, as a memory does.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:

- `tests/test_sync_deletions.py`, `OneWayTests`:
  - `test_a_refused_recording_stays_refused_while_the_sender_does_not_list_it`: a recording missing from the sender's manifest, or a sync that does not exchange recordings, keeps its refusal past 180 days. It is still named as refused when listed again, and the refusal ends once this device holds it.
  - `test_what_a_removed_pairing_kept_is_swept_by_the_next_refusal`.
- `tests/test_sync_pairs.py`, `test_a_pairing_is_saved_even_when_dropping_what_its_predecessor_kept_fails`.
- The three tests fail on the code before this record. The tests that pair a device again or remove a pairing now register the pairings they keep refusals for.
- `test_sync_deletions`, `test_sync_pairs`, `test_recording_sync` and `test_sync_delta` pass.
