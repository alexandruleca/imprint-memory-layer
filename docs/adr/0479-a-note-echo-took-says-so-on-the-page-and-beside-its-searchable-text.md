---
title: ADR 0479 — A Note Echo took says so on the page and beside its searchable text
description: The Notes page marks a Note Echo took, and each chunk of its searchable copy carries the recorded maker, which search, recall and get_memory show and which lowers its trust.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0441](0441-notes-are-the-persons-documents-with-a-redacted-searchable-copy.md) — its "Access": the copy of a Note Echo took is not derived as the person's own
  - [ADR 0443](0443-echo-may-take-a-new-note-by-voice-and-nothing-more.md) — its consequence that nothing shows that Echo made a Note
- Related: [ADR 0372](0372-each-memory-carries-the-write-path-that-stored-it.md) (origins and trust), [ADR 0444](0444-notes-sync-by-which-edits-each-device-has-seen.md) (Notes sync), [Notes](../notes.md#asking-echo)

## Context

A Note records who made it, the person or Echo ([ADR 0443](0443-echo-may-take-a-new-note-by-voice-and-nothing-more.md)), but nothing showed it.
Every searchable copy had the origin `note` and the trust band T4, approved by the person.
So an agent that found a Note Echo took, misheard or asked for by text Echo had read, took it for words the person had typed.

A copy is split into chunks, and a search result shows the part of one that matches.
Whatever stands in the first line is missing from most of them.

## Decision

**The maker is kept beside the text, in every chunk.**
The copy of each Note stores `made_by` in its chunks' `doc_metadata`, taken from the Note's own record.
[`origin.taken_by`](../../imprint/origin.py) is the one place that reads it, and only for a source `note/<id>`.

- **What agents see.** A result's header says `origin:note (taken by Echo)` in compact search and recall, and `taken by Echo` in full search. `get_memory` and `neighbors` return `taken_by`, and `file_chunks` says it above the chunks.
- **Trust.** Such a copy is T1, as what an agent wrote, not T4. A Note the person wrote stays T4, whatever its text says.
- **The page.** The list, the open Note and the Trash show **Taken by Echo**. It follows the Note's record, so an edit, a new title or a move leaves it. A title by the local model is another thing and has its own mark.
- **Copies from before.** The keeper has the copies of the Notes Echo took stored again, once for each workspace, recorded in the store's `user_version`. Their text is the same, so nothing is embedded again. A Note in the Trash has no copy and gets one with its maker when it is restored.

## Rejected alternatives

- **A first line in the copy, "Taken by Echo".** It would be missing from every chunk but the first and from most excerpts, and a person can write the same words in a Note.
- **An origin of its own, such as `echo-note`.** A paired device with an older release stores an origin it does not know as `sync-legacy` ([`origin.for_write`](../../imprint/origin.py)), so the copy would lose even that it is a Note. `doc_metadata` is passed on as it is.
- **Looking the maker up in the Notes store when a result is shown.** It needs no change to the copies. A device that gets the copies but not the Notes, as with `sync.notes` off, has nothing to look up.

## Consequences

- A paired device without Notes sync sees the mark on copies that reach it from now on. One it already holds stays unmarked until the Note's text changes, since sync does not send a memory again for its metadata.
- A Note the person rewrote entirely still says that Echo took it. The record says who made the Note, not whose words are in it now.
- The mark says nothing about whether the person asked for the Note.

## Invalidation conditions

- If the person regularly takes over Echo's Notes and wants them to count as their own, let them say so on the page, and raise the trust with it.
- If trust bands start to filter or rank results, decide again whether T1 is right for words the person dictated to Echo.

## Validation

- `tests/test_echo_notes.py`: a long Note taken by voice and one taken in Chat, read through compact and full search, recall, `get_memory`, `file_chunks` and `neighbors` at the first and the last chunk; a Note of the person that contains the same phrase.
- `tests/test_person_notes.py`: the maker in the copy after an edit, a new title, a move, and the Trash and back; copies without a maker that gain it once, without embedding, while the Notes, their versions and projects stay the same.
- `tests/test_person_notes_sync.py`: the copy alone on a paired device, and an unmarked one there that gains the mark once the Note arrives.
- `imprint/ui/tests/notes.spec.ts` in Chromium: the list, the open Note, the Trash and a 390-pixel screen, for both makers.
- All on Linux (WSL) with Python 3.12 and an in-memory Qdrant. Not run: a real Qdrant server, a real pair of devices, Windows and macOS.
