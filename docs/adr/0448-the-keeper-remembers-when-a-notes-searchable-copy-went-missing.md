---
title: ADR 0448 — The keeper remembers when a Note's searchable copy went missing
description: Each device keeps the time of its first unsuccessful check in the Notes store so an hour of waiting can span several dashboard sessions.
---

- Status: Accepted
- Date: 2026-12-16
- Related: [ADR 0441](0441-notes-are-the-persons-documents-with-a-redacted-searchable-copy.md) (the keeper), [ADR 0444](0444-notes-sync-by-which-edits-each-device-has-seen.md) (why the keeper waits an hour), [Notes](../notes.md#what-others-can-see)

## Context

A paired device can delete the searchable copy of a Note that another device still holds.
During a replacement the old copy disappears before the new one arrives.
Rebuilding it immediately can put the old words back into search.
The keeper therefore checks twice, an hour apart.
It held the result of the first check in memory, so a person running Istaryo for less than an hour at a time could wait indefinitely.

## Decision

Store the first time this device found an expected copy missing in the nullable `gone_at` column of `notes`.
The [keeper](../../imprint/person_notes.py) checks at startup and hourly.
Only a further check that still finds the copy missing at least an hour later requests a new copy.
Earlier checks leave the first time intact.
If the clock moves behind that time, start the wait again.

Clear the time when the copy returns, is indexed again or no longer belongs in search.
A [sync](../../imprint/person_notes_sync.py) that changes only metadata preserves this device's wait.
The timestamp stays on the device and never advances the Note's revision or sync stamp.

## Rejected alternatives

- Keeping the first result on the keeper lost it at shutdown.
- Remembering only that the copy was missing would let two starts seconds apart count as two hourly checks.
- Rebuilding on the first check risks restoring words that a paired device just replaced, as observed in the review recorded in ADR 0444.

## Consequences

Opening an existing store adds one nullable column.
The first check after the upgrade starts the wait for any missing copies.
The usual exclusions still apply to short, purged and trashed Notes.
A sync interrupted for an hour or more can still leave the keeper with only the old words to restore.

## Invalidation conditions

If a receiving device can reliably distinguish a permanent deletion of the copy from a replacement still in transit, use that signal to decide when to rebuild and retire the timer.

## Validation

On Linux under WSL with Python 3.12, `tests/test_person_notes_sync.py` starts fresh keepers after 60, 3,599 and 3,600 seconds.
Only the last one restores the searchable words.
Another test observes the copy returning between two deletions and checks that the second one starts its own wait.
A disposable store with the column removed reopened with the same Note and versions and passed SQLite's integrity check.

Native Windows Python 3.12 could not create the fixture tables on the WSL share.
A standalone SQLite database there also reported `database is locked` on its first table creation.
A local Windows filesystem and macOS remain unverified.
