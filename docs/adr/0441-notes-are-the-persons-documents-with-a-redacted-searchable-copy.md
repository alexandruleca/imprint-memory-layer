---
title: ADR 0441 — Notes are the person's documents with a redacted searchable copy
description: A Note keeps the person's exact words in a store of its own, and search, agents and the local model only ever see a redacted copy that each save replaces and the placement rules put in a project.
---

- Status: Amended
- Date: 2026-12-15
- Amends:
  - [ADR 0130](0130-reorganization-is-proposed-by-a-background-job-and-reviewed.md) — Organize also looks at the person's Notes in the project `notes`, and each Note is looked at soon after it is saved
  - [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) — reading Notes needs the dashboard's secret too, not only changing them
- Amended by:
  - [ADR 0443](0443-echo-may-take-a-new-note-by-voice-and-nothing-more.md) — Chat and Echo can add a Note without the dashboard's secret
  - [ADR 0479](0479-a-note-echo-took-says-so-on-the-page-and-beside-its-searchable-text.md) — the copy of a Note Echo took says so, and is not the person's own
- Related: [ADR 0036](0036-move-memories-between-projects.md) (placement rules), [ADR 0060](0060-redact-secrets-before-memories-are-stored.md) (redaction), [ADR 0131](0131-meetings-are-recorded-by-channel-and-transcribed-locally.md) (recordings, the nearest pattern), [ADR 0133](0133-strong-placements-apply-by-themselves.md) (strong evidence), [ADR 0372](0372-each-memory-carries-the-write-path-that-stored-it.md) (origins), [ADR 0399](0399-stored-notes-are-journaled-outside-qdrant.md) (the note journal, which is something else), [Notes](../notes.md)

## Context

Istaryo had no place for the person to write something down.
What it stores comes from files, conversations, agents and recordings, and every write is redacted, split into chunks and filed under a project.

Alex asked for notes they can type or dictate, with a title written by the local model, and for Organize and other background work to be able to move them between projects.
Asked how that should behave, they chose: a document of their own that agents can find but not edit; their exact words kept, secrets included; ten versions and thirty days in the Trash; only the local model, whatever Chat uses; clear matches moved by themselves even where background organizing is off; and a project they picked never changed by itself.

A memory cannot be that document.
Its text is redacted before it is stored, its identity is the hash of its content, and an edit is a new memory.

## Decision

A **Note** is a row in the workspace's own store, `person_notes[_<workspace>].sqlite3`, holding its exact words ([`person_notes.py`](../../imprint/person_notes.py)).
Everything else in Istaryo works from its **searchable copy**: the source `note/<id>`, replaced a few seconds after a save through the path every inline source takes, and so redacted, split and tagged like any other.

- **Access.** Only the person's dashboard reads or changes Notes: every route under `/api/notes`, `GET` included, needs the per-launch secret. There is no MCP tool for them. The copy carries the origin `note`, which search derives as the person's own.
- **Project.** A Note stores no project. Its copy is written under `notes`, and the placement rules say where it belongs, so a move by Organize, `istaryo move`, a synced rule or the person is one record, and the page shows what it says. Picking a project writes such a rule and marks the Note as picked.
- **Placement.** Once a Note has rested for 20 seconds, Organize looks at it by folder path and name, without the model and whether or not `organize.background` is on. Strong evidence moves it when `organize.auto_move` is on; weaker evidence waits on the Note as a suggestion. A picked Note is left alone, by Organize's own runs as well: a pick is also recorded as a decision of Organize's, which a run already under way checks before it moves anything, and which reaches paired devices. Only sources named `note/` and 32 hexadecimal digits are looked at in `notes`.
- **The local model** writes a title for a Note that has none, and Summarize and Tidy up on request. It reads redacted text only, is never downloaded for this, and no other provider is used. A title is written only while the Note is untitled and unchanged. Tidy up puts the hidden secrets back, and changes nothing when the answer dropped one or is much shorter or longer than the text.
- **Versions.** Saves less than ten minutes apart are one version, for at most an hour. The text before Tidy up and before restoring is always kept, and so is the longest text of a sitting once more than half of it is gone, however many saves deleted it, unless it is the latest version with one stretch taken out. What is gone is counted in runs of three words, or of three characters in text written without spaces, because single words turn up in any other text. Ten versions stay. The hour and the rule for large removals were settled by an agent while Alex was away, after three reviews showed that one long sitting could lose what was written in it; Alex has not confirmed them yet.
- **The copy and moves.** Storing the copy takes as long as embedding does, and the Note may be moved, deleted or restored meanwhile, by this process or by a queued job. So the copy is stored again when the Note's project changed during it, removed when the Note is gone, and a deletion for good takes only a Note that is still in the Trash. A move rewrites the chunks it read before the store, so whatever moves memories (the person, Organize, `istaryo move`, a synced rule) asks for the Note's copy again when it is done, and the copy's leftovers are found by its chunks, not by its snapshots.
- **A decision made during a move** by Organize wins: Organize puts the Note back where the person said.
- **Deleted words** are overwritten in the store (`secure_delete`), and Organize drops what it quoted from them. What the person searches for in their Notes is left out of the server's log.
- **The keeper**, one thread of the dashboard's server, does what is due. Due work is read from the store, so it survives a restart, and a step that fails is tried again later and shown on the Note. A title is tried five times.

## Rejected alternatives

- **Storing a Note as a memory.** It would lose secrets the person meant to keep, get a new identity with every edit, and could be changed or deleted by any agent with `store` and `delete`.
- **Redacting the Note itself.** Simpler, and one text instead of two. Alex chose to keep their exact words: a note is often where a code or a password is written down.
- **Adding `notes` to Organize's catch-all projects.** Anyone with a project of their own named `notes` would have its files proposed for other projects, or moved.
- **Keeping the project on the Note.** Recordings do, and a move by Organize or `istaryo move` changes the transcript's memories but not the recording's own field.
- **Placing Notes only when Organize runs.** Background organizing is off by default, so on most devices no Note would ever move.
- **One lock around the keeper's steps and the page's actions.** It would make picking a project wait for an embedding, and it would not stop the queue's jobs, which move memories from another process.
- **Asking the local model where a Note belongs after each save.** It takes seconds of the GPU per save, and what rests on the model's quote always waits for the person anyway. Organize still asks it when it runs.

## Consequences

- A Note's secrets are stored in clear text in a file only the user's account can read, and shown on the page. The copy, its snapshot and every prompt hold placeholders.
- A browser tab without the dashboard's secret shows no Notes.
- The copy is a few seconds behind the Note.
- The dashboard's server loads the local helper model the first time a Note needs a title, and keeps it, about 2.6 GB for the default one, unless Chat already had it loaded.
- Short Notes often name a project once, which is a suggestion, not a move.
- Deleting a workspace deletes its Notes, and so does `istaryo wipe`.
- An agent can still overwrite or delete the searchable copy, as it can any source. The Note itself is untouched, such a copy carries the agent's origin, and the next save puts it right.
- A copy moved to another workspace with `istaryo migrate` no longer follows its Note.
- Notes travel between paired devices in their exact words ([ADR 0444](0444-notes-sync-by-which-edits-each-device-has-seen.md)), and their searchable copies as memories.

## Invalidation conditions

- If moves by strong evidence are undone more often than they are kept, offer them as suggestions only.
- If Notes must be readable where the dashboard's secret cannot reach, such as a phone, decide again how their exact words are protected there.
- If the helper model held by the dashboard's server crowds out Chat or embeddings on a device with little memory, release it after a title, or title Notes in the queue's idle slot.

## Validation

- `tests/test_person_notes.py`, run on Linux (WSL) with Python 3.12: the store, versions, Trash, the copy's replacement and redaction, titles, summaries and tidying with a stand-in for the model, placement in every case above, a project picked, a Note deleted and a Note restored while the keeper or Organize works on it, a move while a job holds the lock, and the API with and without the secret. Independent reviews found those races, the last ones after the first fixes; the tests for them fail on the code before. 360 projects picked at moments spread over a save, against the running keeper and an in-memory vector store, ended with one copy in the right project and the newest words.
- `tests/test_organize.py`, `test_placement_sync.py`, `test_projects.py` and `test_dashboard_auth.py` pass unchanged.
- Not run: titles and Tidy up with the real local model, Windows and macOS.
