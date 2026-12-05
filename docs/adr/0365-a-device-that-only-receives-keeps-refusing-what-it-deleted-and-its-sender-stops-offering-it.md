---
title: ADR 0365 — A device that only receives keeps refusing what it deleted, and its sender stops offering it
description: On a one-way pairing the receiving device names its deletions to the sender as refused; the sender keeps its copies and stops offering those the refusal covers, and the receiving device keeps each refused deletion, without expiry, while the sender still holds the memory and the pairing lasts, never asking another device to delete it.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md) — on a one-way pairing, the receiving device's deletions outlast the 180 days while the sender holds the memory, and the sender stops offering it
- Amended by: [ADR 0385](0385-a-refused-recording-lasts-while-its-pairing-does-and-a-removed-pairings-refusals-are-swept.md) — a refused recording lasts while its pairing does, only exchanged datasets are refreshed, and a removed pairing's refusals are swept
- Related: [ADR 0353](0353-a-deletion-also-covers-the-copy-it-deleted-by-its-origins-time.md) (which copies a deletion covers), [ADR 0116](0116-paired-devices-send-only-what-the-other-lacks-in-stored-chunks.md) (the exchange), [ADR 0016](0016-sync-direction-and-workspace-sharing.md) (sync direction), [ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md) (deleted recordings), [sync](../sync.md)

## Context

ADR 0176 sends deletions only in the direction data may flow: a device names its deletions to the other only when the pairing lets it send.
A device that receives from another and never sends to it cannot tell it what it deleted.
`sync_delta.reconcile` computed `mine = … if sends else {}`, so the sender kept offering the memory.
Joining is receive-only by default ([sync](../sync.md#direction-who-sends)), so this is the default pairing.

The receiving device refused the memory only through its own deletion record, kept for `RETENTION`, 180 days.
`held` and `blocked` read only records within it.
The audit of 2026-12-05 (T-32wn6, finding E6) reproduced the consequence: the sender still lists the memory to send, the receiving device refuses it that day, and 181 days later it refuses nothing and stores the memory again.
Until then the memory and its vector were sent on every sync that ran, and skipped on arrival.
ADR 0176's consequences named only devices offline for more than 180 days.

## Decision

- **A device names as refused what it receives and does not ask the other device to delete.**
  In the deletion swap, a device whose sync receives from the other names, of the other's own manifest, keys it deleted and does not hold again, chosen as ADR 0176 chooses deletions.
  They go in a new field of the same frame, `refused`, with the deleted copies' times in `refused_copies` (ADR 0353).
  When it only receives, these are all such deletions, and `data` stays empty: on a one-way pairing the receiving device's deletions never change the sender's data.
  When it also sends, they are those it keeps only as refusals (below), past their 180 days; `data` carries the rest, as before.
- **The sender stops offering what a refusal covers.**
  It leaves out of what it sends each refused key whose copy the refusal covers (`sync_deletions.covers`): the memory and its wait for tagging, the recording and its audio.
  It keeps its copy and records nothing.
  A copy recorded later than the one refused, and no earlier than the deletion, is still sent, and the receiving device stores it.
- **The receiving device keeps what it refused while the sender holds it.**
  Each sync of the pairing replaces what was kept for that pairing with what it refused, with each deletion's time and its copy's, in a table of its own (`refusals` in `data/sync-deletions.sqlite3`, keyed by the pairing).
  These are kept without expiry, and the importer refuses the copies they cover, from any sender.
  One ends when a sync of its pairing no longer names it (the sender no longer holds the key, or this device holds it again), or when the pairing is removed or replaced by pairing the device again.
  A pairing on which this device also sends keeps none: its deletions reach the other device, which deletes its copy or sends a newer one back (ADR 0176).
- **A deletion kept only as a refusal is never asked of another device.**
  `data` carries only deletions within their 180 days, as before.
  A device that applied an older one would record it under its original time, already expired, and keep nothing to refuse the memory with.

## Rejected alternatives

- **Ask other devices to delete what a refusal keeps, like any deletion held.**
  The first version of this change did, past the 180 days too.
  The review of T-094b2 found a loop with three devices: B refuses a memory from A and sends to C, which also receives from A.
  C deletes its copy, records the deletion already expired, takes the memory back from A, and is asked to delete it again at every sync.
  `test_a_refusal_past_its_retention_is_not_asked_of_a_device_this_one_only_sends_to` fails on that version.
- **Keep a pairing's refusals after the pairing is removed.**
  The first version did; nothing would ever drop them, since a pairing that is gone never syncs again.
  A pairing's direction is set when it is made, so sending to the device later means pairing it again.
- **Send the deletions in `data` on a one-way pairing.**
  The sender would delete its copies, so a device that may not send would change the sender's data.
  ADR 0176 rules that out, and `test_a_device_that_may_not_send_cannot_make_the_other_delete` holds it.
- **Keep every deletion without expiry.**
  ADR 0176 set a retention rule, and two-way pairings do not need more: the other device deletes its copy.
  A device also records a deletion for every chunk of its own that a newer version of a source replaces, so the records would grow with every refresh, for good.
- **Keep a refused deletion for 180 days after the last sync that offered the memory.**
  A paired sync runs only when either manifest changed (`sync_pairs.exchange` compares digests).
  A pairing quiet for 180 days would let the deletion lapse, and the next change would bring the memory back.
- **Keep refusals per device rather than per pairing.**
  Deleted recordings are kept once per device (ADR 0177).
  Two pairings with one device, one in each direction, would replace each other's rows at every sync.
- **Let the sender remember what was refused.**
  The sender would keep state about the receiving device's deletions, which would need an expiry of its own.
  A sender on an older release ignores refusals, so the receiving device has to keep refusing anyway.
- **Raise the exchange's version, or add a handshake flag.**
  As for ADR 0353, an older release reads only `data` and ignores the new fields, and a newer release that receives none withholds nothing.
  Both directions keep the older behaviour without a negotiation.

## Consequences

- On a one-way pairing, a memory the person deleted on the receiving device stays deleted there for as long as the sender holds it.
  The sender no longer sends it, or its vector, on each sync, and keeps its own copy.
- Kept refusals hold keys and times only.
  They grow with the person's deletions of memories a one-way sender still holds, and go with their pairing.
- Removing a pairing, or pairing the device again, drops what was kept for it.
  A deletion older than 180 days that only it kept no longer holds, and the memory can come back from that device.
- Past its 180 days, a deletion kept only as a refusal is asked of no other device: a device this one sends to keeps its copy.
  A device this one also receives from is told the memory is refused, and stops sending it.
- A sender on an older release ignores `refused` and sends the memory on every sync that runs, as before; the receiving device still keeps it out, without expiry.
  A receiving device on an older release sends no refusals, and its deletions expire after 180 days, as before.
  A sender older than ADR 0176 swaps no deletions, so nothing is refused or kept.
- A device that does not sync with the sender within 180 days of a deletion keeps nothing for it: ADR 0176's limit for devices that are away.
- The receiving device no longer counts refused keys among what it expects to receive.
  An older sender that sends them anyway shows more received than expected, counted as skipped.
- Migration: none.
  The table is created on first use, and the first sync of a one-way pairing keeps the deletions still within their 180 days.
- Rollback: an earlier release ignores `refusals` and the new fields, and its deletions expire after 180 days as before; a memory kept out only by a refusal then comes back from the sender.
  The `deletions` and `deleted_copies` tables are unchanged, so an earlier release still writes them.
  After an update, the table resumes with the rows it held.

## Invalidation conditions

- If a one-way pairing comes to let the receiving device delete the sender's copies with the sender's consent, send those deletions in `data` and keep no refusals for that pairing.
- If paired devices come to sync on a schedule even when nothing changed, a refusal kept for 180 days after the last sync that offered the memory suffices, and the rows need no lifetime of their own.
- If the kept refusals grow enough to slow imports or syncs, bound them.
- If a device that applies a deletion comes to keep it for 180 days from when it applied it rather than from when it was made, a deletion kept only as a refusal can be asked of other devices like any other.
- If store-and-forward lets devices converge without being online together, refusals must travel through it too, naming only keys the sender listed.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_sync_pairs.py`, two devices through a local relay:
  - `test_a_receive_only_device_keeps_its_deletion_and_the_sender_stops_offering_it`: the receive-only device deleted a memory the other holds; the other no longer sends it, keeps its copy and records no deletion, and the receive-only device does not expect it; 181 days later the receive-only device still refuses it and the other still leaves it out; stored again later on the sender, it is sent and taken.
    It fails on the code before this change at the first check (the memory is sent), and, with the checks of what is sent removed, at the refusal 181 days later.
  - `test_a_refusal_past_its_retention_is_not_asked_of_a_device_this_one_only_sends_to` and `…_is_named_as_refused_to_a_device_that_sends_both_ways`: a deletion kept only as a refusal, past its 180 days, is not asked of a device this one sends to, which keeps its copy; one that also sends stops sending it; this device still refuses it and keeps nothing for that pairing.
    Both fail on the first version of this change, which asked the other device to delete it.
  - `test_removing_a_pairing_drops_what_was_kept_for_it`: pairing the device again, and removing the pairing, drop what was kept for it and nothing kept for another pairing.
    It fails on the first version.
  - `test_a_device_that_sends_keeps_nothing_refused_for_the_pairing`: a sync on which a device sends drops what it kept for the pairing.
- `tests/test_sync_deletions.py`'s `OneWayTests`: a refused deletion is kept past its retention while the sender holds the memory and is dropped once it does not; past its retention it is named as refused and never asked as a deletion; each pairing keeps its own, and a removed pairing's go; a deletion no sender offers still expires; refused recordings are kept for every workspace; the sender withholds only the copies a refusal covers, recordings included, and deletes and records nothing.
- `tests/test_recording_sync.py`: a recording a receive-only device refused is still refused on import 181 days later.
- `tests/test_sync_delta.py`: a refused memory's wait for tagging and a refused recording's audio are left out too.
- Each of these changes, made one at a time, fails at least one of those tests: sending no `refused`, keeping no refusals, the importer or the recordings' importer ignoring them, the sender ignoring refusals, withholding copies a refusal does not cover, keeping refusals without the copy's time, keeping them for a pairing on which the device sends, naming refusals only on one-way pairings, asking a kept refusal as a deletion, counting refused keys among those expected, keeping a removed or replaced pairing's refusals, sending a refused memory's wait for tagging.
- The full suite: 3,049 tests, no failures.

Not verified: two real installations, a chain of three devices, an older release paired with this one, native Windows and macOS.
