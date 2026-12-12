---
title: ADR 0408 — Artifacts sync to paired devices as an eager dataset
description: "Each Workspace's Artifacts travel as the dataset artifacts, on by default: events merge by union and every file a kept Version needs follows in resumable, checksummed pieces, so every paired device holds all of them."
---

- Status: Accepted
- Date: 2026-12-12
- Amends: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md) — an Artifact whose id another device also drew takes one derived from its identity, by a `reidentified` event
- Related: [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md), [ADR 0218](0218-imprint-renames-a-task-whose-id-another-device-gave-out.md), [ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md), [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md), [ADR 0116](0116-paired-devices-send-only-what-the-other-lacks-in-stored-chunks.md), [ADR 0384](0384-times-a-paired-device-sends-are-held-to-a-day-past-this-devices-clock.md), [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md)

## Context

The owner wants Artifacts an agent made on one device to be in the library on the others.
Paired devices already exchange datasets through the end-to-end encrypted delta sync ([ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md)): each side sends a manifest, a dataset goes only to a peer that offers it, and the Board's events travel and merge by union ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)).
Recordings are the only binary files that travel today: 1 MiB pieces in base64, each checked by SHA-256 and resumed from its offset, and off by default because audio runs to hundreds of megabytes ([ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md)).
Artifacts are capped at 25 MB a file and 50 MB a Version, and most are a few hundred kilobytes of HTML.

## Decision

Artifacts are the per-Workspace sync dataset `artifacts`, offered when the setting `artifacts.sync` is on, which it is by default; a device sends it only to a peer whose handshake offers it too.
Its manifest lists each event as `e:<event>`, and each file that a Version this device keeps needs (one not pruned, in an Artifact not deleted) as `f:<sha256>`, with the bytes it holds of that file: its size when whole, what a download in progress holds, or −1 when it holds none.
Events merge by union, as the Board's do: a device keeps every event it lacks, moves its clock past theirs within the bound of [ADR 0384](0384-times-a-paired-device-sends-are-held-to-a-day-past-this-devices-clock.md), and recomputes the Artifacts they touch.
Two Artifacts given the same id on two devices are told apart as Tasks are ([ADR 0218](0218-imprint-renames-a-task-whose-id-another-device-gave-out.md)): the one created first by the clock keeps it, and Imprint records a `reidentified` event that gives the other an id derived from its identity, the same on every device.

A device asks for a file by listing it with fewer bytes than the file holds.
The sender sends each file it holds whole that the other device asks for, from the offset that device holds, and the files of the Versions and thumbnails among the events it sends, which the other device cannot ask for yet.
No device lists a file of a pruned Version or a deleted Artifact, so none is asked for; a piece of a file that no kept Version needs when it arrives is dropped.
Files travel in pieces of at most 1 MiB, and each stream, which the receiving device stores and acknowledges before the next, holds at most 1 MiB of file bytes: one piece of a large file, or several small files whole.
A piece is appended to a partial file only where that file ends, and the file is kept only when its size and SHA-256 match, so an interrupted transfer resumes from its offset.
A thumbnail is a file and travels the same way.

A delete is an event and never expires, so no device brings a deleted Artifact back; when it arrives, the Artifact leaves the library and its files are removed.
A sender sends an exchange's deletions together, in its first stream, so the receiving device weighs them at once.
When they would delete more than half of the Workspace's Artifacts it holds, and at least 200 of them, it refuses all of them, stores the rest of the exchange, and reports the refusal the way memories' mass deletions are reported ([ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md)); the next exchange asks again and is refused again.

## Rejected alternatives

- **Fetching files only when the person opens an Artifact.** The library would show empty cards on a device whose peers are asleep, and search would find Artifacts the device cannot show; Artifacts are small enough to keep everywhere.
- **Off by default, like recordings.** Recordings default off because of their size; an Artifact's size is bounded to what a page or mockup needs, and the owner wants them on every device without a setting.
- **Deletions in the deletion log with its 180-day retention.** A device away for longer would bring a deleted Artifact back; a delete event kept for good costs a few hundred bytes.
- **Listing only the files a device holds, and sending every file the sender needs that the other lacks.** This was the first form of this record. A device that deleted an Artifact or pruned a Version cannot say so in such a manifest, so the sender would send those files every time; on a pairing where that device only receives, its deletion never reaches the sender and the files would cross on every exchange, to be dropped.
- **One stream per piece, as recordings send their audio.** The receiving side waits for a stream to finish storing in steps of a quarter of a second (`sync_ws._store`), so each small file would cost at least that: in the test of 50 Versions with a file each, one exchange took 13.9 s with a stream per file and 1.5 s with files gathered into streams of at most 1 MiB.

## Consequences

Every paired device stores every kept Version of every Artifact in the Workspaces it pairs.
A file a device needs but no paired device holds whole stays listed as asked for; the exchange that finds it does not repeat for that reason alone, since the digest of the manifest does not change.
The fold of an Artifact's events understands one more kind, `reidentified`; the Board's merge and the Artifacts' share the code that moves the clock past received events (`event_clock.observe`).
The refusal threshold counts the deletions that remove an Artifact this device holds; the memories' rule refuses only above 200, this one at 200.
A device that turns `artifacts.sync` off keeps what it has and neither sends nor receives Artifacts. The memory source `artifact/<id>`, the text search holds of an Artifact's latest Version, is a memory like any other and syncs with the workspace's memories either way, as a recording's transcript does with `sync.recordings` off; a peer that receives it without the Artifact names the hit by its id and link alone, without a title.
A peer on an older release ignores the dataset, as it ignores any key it does not know.
The sync's per-dataset progress shows `artifacts` with no change to the sync page.

## Invalidation conditions

- If a Workspace's Artifacts pass a size where eager copies hurt (a report of a device running out of space for them), add on-demand files for old Versions.
- If the delta sync gains a general way to move large files, move Artifact files onto it.

## Validation

On Linux (WSL, Python 3.12), `tests/test_artifacts_sync.py` passed its 13 tests, with two workspaces of one data directory as two devices and most exchanges run through `sync_delta.reconcile` on both ends of an in-memory channel: the dataset offered by default and not with `artifacts.sync` off, and none sent to a peer whose handshake does not offer it, whose manifest lacks it, or that reads only the datasets it knows; the manifest's events and the bytes held of each needed file; two devices holding the same Artifacts, files and manifests after one exchange, with each side's progress counted to its total and nothing sent by the next; Versions published from one base on both devices both appearing as v2 with the same ids after one exchange; received events moving the clock past a peer ten minutes ahead, and an event stamped near the end of the format kept without moving it; two Artifacts given the same id ending with the same two ids on both devices; malformed events skipped, a Version whose id or file type is not in the forms a device draws among them, and an event of an unknown kind kept; a transfer cut after four streams of 64-byte pieces resuming from the bytes held, not from 0, with no stream over a piece's bytes; tampered, oversized and unsafe pieces kept nowhere; a pruned Version's file neither planned nor sent; a deleted Artifact's files neither listed nor kept, also on a pairing where that device only receives; a delete removing the Artifact and its files on the other device, sent ahead of an older rename; 150 of 400 deletions applied, then 250 of the 250 left refused with the `deletions_refused` event and asked again by the next exchange.
Seven mutations were each caught by these tests: no clock advance, every held file sent, files always sent from offset 0, no refusal, no checksum, no telling ids apart, and deletions sent in the order of the other events.
After the changes the sync suite (`test_sync*.py`, 168 tests), the Board's (`test_tasks*.py`, 222 tests, its merge now calling `event_clock.observe`), the Artifacts' (`test_artifacts.py`, `test_artifacts_first_pick.py`), and the recordings, placements, core memories, skills, tagging backlog, configuration and ADR record tests passed.
An independent review then found three faults, each fixed with a test that fails without its fix: a whole download whose replace failed was listed with every byte and never sent again, and is now kept as the file at the next manifest (a partial that cannot become the file is dropped and asked for again); two devices sending one file at once could keep a truncated file, and pieces of a workspace's files are now stored one at a time and checked again under the store's write lock before they are kept; a `published` event whose entry is not text stopped the import, and is now skipped.
Two real devices over the relay, Windows (a file open while it would be replaced) and macOS, and the dashboard's sync page showing the `artifacts` progress and a refusal have not been run.
