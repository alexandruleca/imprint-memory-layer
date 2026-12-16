---
title: ADR 0444 — Notes sync by which edits each device has seen
description: Paired devices exchange Notes in their exact words, and each Note carries when each device last edited it, so that only words the other device never saw are kept as a version.
---

- Status: Accepted
- Date: 2026-12-15
- Related: [ADR 0441](0441-notes-are-the-persons-documents-with-a-redacted-searchable-copy.md) (what a Note is), [ADR 0134](0134-placement-rules-and-organize-proposals-sync.md) (a picked project travels as a placement rule), [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md) (deletions of memories), [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (the Board's events), [ADR 0384](0384-times-a-paired-device-sends-are-held-to-a-day-past-this-devices-clock.md) (times another device sends), [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md) (Artifacts), [sync](../sync.md), [Notes](../notes.md#on-your-other-devices)

## Context

Notes stayed on the device they were written on.
Their searchable copies reached paired devices as memories, so an agent there found what a Note says while the person could not open it.

Alex decided that Notes sync by default, that the newest words win, and that the other device's words go to the Note's versions, so that nothing written is lost.

Comparing two copies by their last change alone cannot do that.
A device that receives a newer text cannot tell whether its writer had seen the older one.
Either every edit made in turn on two devices leaves a version, and ten versions are soon ten copies of one sitting, or words written apart are lost.

## Decision

Notes are the per-workspace dataset `notes` of the delta sync ([`person_notes_sync.py`](../../imprint/person_notes_sync.py)), offered in the handshake while `sync.notes` is on, as it is by default.
A Note travels in its exact words, with its versions and its place in the Trash, over the end-to-end encrypted link between paired devices.

- **Which edits a side has seen.** Each Note carries, for each device, when that device last edited its words. A side whose times are all at least the other's has seen everything the other holds: its words are the newer ones and replace the others without a version. When each side holds an edit the other lacks, the words edited last win and the others become a version with the reason `elsewhere`.
- **What is not words** follows its own latest change: the Trash, a picked project, and the summary. So a title or summary the local model writes on one device never beats words the person writes on the other.
- **The same result on both.** A merge does not depend on which device makes it. An exchange sends only the newer of two copies. The device that held the older one merges, and when the result says more than what arrived, such as a version of its own words, that goes back with the next exchange; then both hold the same Note and nothing more is sent.
- **Deleting for good** leaves a marker for 180 days: the edits the Note held, when the person last did something else with it (the Trash, a picked project, a summary), and when it was deleted. A Note elsewhere that the person did nothing more to is deleted too, also when the local model gave it a title since. One they restored or placed later stays. Words the marker's edits do not cover are not deleted: the Note goes to the Trash there, and back to the device that deleted it. A marker travels on as it came and keeps the time of the first deletion, so it says the same on every device, ends everywhere and is not handed back and forth.
- **Stamps and clocks.** A change is stamped with the time, or just after the Note's last stamp when that came from a clock ahead of this one, so a later change always has the later stamp. Versions are kept in the order of these stamps. What a device does by itself (when a sitting ends, when the searchable copy and a title are due) follows its own clock and no stamp.
- **The thirty days in the Trash** are counted by each device's own clock, from when it first saw the Note there (again, for one restored and deleted once more), so another device's wrong clock neither deletes a Note early nor keeps it for years.
- **An open page** notices words, a typed title, or a trip to or from the Trash that arrive from another device, because those move the Note's revision. The title the local model gives a Note without one, and a summary, do not.
- **The searchable copy** is made on each device from the Note it holds. When a paired device that does not sync Notes deletes the copy, a device that still has the Note makes it again once the copy was gone at two hourly looks. Not at once: a replaced copy is deleted before the new one arrives, and this device's Note may hold the replaced words. A Note that arrives without a title waits five minutes before this device titles it, since the device it was written on usually does.

## Rejected alternatives

- **Newest change wins, the replaced text always becomes a version.** The rule for skills. With two devices used in turn it fills the ten versions with texts the writer had already read and changed.
- **Newest change wins, no version.** It loses what was written on the other device while the two were apart, which Alex ruled out.
- **Events that merge by union, as the Board and Artifacts do.** A Note is saved every few seconds while it is written, and an event log would keep every save, and every secret in it, on every device after the person deleted it.
- **Merging the two texts.** Sentences from two drafts mixed into one are harder to put right than two whole texts, and the person did not write the result.
- **Sending only the redacted text.** The Note on the second device would show placeholders where the first shows a code, and an edit there would destroy it on both.
- **A limit on how many Notes one sync deletes**, as memories and Artifacts have. A marker exists only for a Note the person or its thirty days in the Trash deleted, and it deletes only words that deletion had seen.

## Consequences

- A paired device holds the Notes' exact words, secrets included, in a file only the user's account can read. Turn `sync.notes` off on a device that should not.
- An earlier release does not offer the dataset and is sent no Notes; it goes on receiving the searchable copies.
- Whichever words were edited last is decided by the devices' clocks. With a clock far off, the wrong text may be on top, and the other is a version.
- A device away for more than 180 days can bring back a Note deleted for good meanwhile.
- Where a pairing sends one way only, a Note deleted for good on the receiving device stays on the sender, and arrives again once the marker ends. Memories keep such a refusal for as long as the pairing lasts ([ADR 0365](0365-a-device-that-only-receives-keeps-refusing-what-it-deleted-and-its-sender-stops-offering-it.md)); Notes do not yet.
- On such a pairing a deletion on the sender can be lost too: when the receiving device's local model titled the Note after it was deleted, its copy has the later stamp, is never asked for, and stays.
- A Note longer than 4 MiB with its versions travels without its oldest versions. Each device then keeps the ones it has.
- Turning `sync.notes` off on one device leaves the Notes already there. A Note deleted for good on the other device stays too, and its words are found on both devices until it is deleted there as well.
- A sync that breaks off after a replaced copy was deleted and before the new one arrived, and stays broken off for both hourly looks, puts the replaced words back into search. The next exchange corrects it; with `sync.notes` off on one device, only turning it on again does.

## Invalidation conditions

- If words are found lost after two devices edited apart, stop the dataset (`sync.notes` off by default) until the cause is known.
- If Notes are shared between people, this rule is not enough: decide again who may read, change and delete one.
- If `elsewhere` versions appear for edits made in turn, the per-device times are not carried correctly: correct that before changing the rule.

## Validation

- `tests/test_person_notes_sync.py`, run on Linux (WSL) with Python 3.12, with two workspaces as the two devices: edits in turn and apart, whichever sends first; 54 orders of editing, deleting and restoring on both sides, each ending the same on both; a title or summary written later than the person's words; the Trash, a picked project and deleting for good; words a deletion never saw; a marker's end; a clock 90 days behind and 400 days ahead; a Note too long for its versions; malformed records; the setting off; a peer that does not offer the dataset; the paired stream; and the searchable copy on the receiving device.
- An independent review of the first version found that a version made on a device whose clock was behind was cut at once, that a title by the local model brought a deleted Note back, that days in the Trash were counted from the first of two deletions, and that turning `sync.notes` off on one device could take Notes out of search on the other. Each has a test that fails on that version.
- A second review found that storing a deleted copy again at once put replaced words back into search on both devices, in two processes with `sync.notes` off on one of them. With the two hourly looks the same run finds only the new words. The look took 0.16 s for 1,205 Notes on Qdrant 1.17.1.
- A third review found that a copy stored again for a source the person had purged on the other device made every later exchange of the pair fail. Such memories are now left out on arrival, also those of ordinary documents, for which the fault was older than Notes.
- A simulation of three devices with random edits, deletions, titles and broken-off exchanges: 3,500 runs of 10 to 45 steps, 2,000 of them with clocks up to 26 hours apart, ended with no words lost, no Note deleted that the deletion had not seen, and the same Note everywhere. With clocks apart, the first version failed 29 of 300 such runs.
- Not run: two real paired devices. The review ran the handshake against v0.77.0, which was sent no Notes and went on syncing memories.
