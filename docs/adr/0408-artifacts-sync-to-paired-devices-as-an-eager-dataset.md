---
title: ADR 0408 — Artifacts sync to paired devices as an eager dataset
description: "Each Workspace's Artifacts travel as the dataset artifacts, on by default: events merge by union and every file a kept Version needs follows in resumable, checksummed pieces, so every paired device holds all of them."
---

- Status: Proposed
- Date: 2026-12-12
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md), [ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md), [ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md), [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md)

## Context

The owner wants Artifacts an agent made on one device to be in the library on the others.
Paired devices already exchange datasets through the end-to-end encrypted delta sync ([ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md)): each side sends a manifest, a dataset goes only to a peer that offers it, and the Board's events travel and merge by union ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)).
Recordings are the only binary files that travel today: 1 MiB pieces in base64, each checked by SHA-256 and resumed from its offset, and off by default because audio runs to hundreds of megabytes ([ADR 0177](0177-recordings-travel-between-devices-that-both-turned-it-on.md)).
Artifacts are capped at 25 MB a file and 50 MB a Version, and most are a few hundred kilobytes of HTML.

## Decision

Artifacts are the per-Workspace sync dataset `artifacts`, offered when the setting `artifacts.sync` is on, which it is by default.
Its manifest lists each event as `e:<event>` and each file a device holds as `f:<sha256>`.
Events merge by union, as the Board's do, and each device recomputes its projection from them.
A device asks for every file that a Version it keeps needs: one not pruned, in an Artifact not deleted.
Files travel in 1 MiB pieces, each acknowledged before the next; a partial file resumes from its offset and is kept only when its size and SHA-256 match.
A thumbnail is a file and travels the same way.

A delete is an event and never expires, so no device brings a deleted Artifact back.
An exchange that would delete more than half of a Workspace's Artifacts, and at least 200 of them, is refused and reported, as memories' deletions are ([ADR 0176](0176-deletions-reach-paired-devices-that-hold-the-memory.md)).

## Rejected alternatives

- **Fetching files only when the person opens an Artifact.** The library would show empty cards on a device whose peers are asleep, and search would find Artifacts the device cannot show; Artifacts are small enough to keep everywhere.
- **Off by default, like recordings.** Recordings default off because of their size; an Artifact's size is bounded to what a page or mockup needs, and the owner wants them on every device without a setting.
- **Deletions in the deletion log with its 180-day retention.** A device away for longer would bring a deleted Artifact back; a delete event kept for good costs a few hundred bytes.

## Consequences

Every paired device stores every kept Version of every Artifact in the Workspaces it pairs.
A device that turns `artifacts.sync` off keeps what it has and neither sends nor receives Artifacts.
A peer on an older release ignores the dataset, as it ignores any key it does not know.
The sync's per-dataset progress shows `artifacts` with no change to the sync page.

## Invalidation conditions

- If a Workspace's Artifacts pass a size where eager copies hurt (a report of a device running out of space for them), add on-demand files for old Versions.
- If the delta sync gains a general way to move large files, move Artifact files onto it.

## Validation

Nothing is implemented yet; this records the design agreed on 2026-12-12.
