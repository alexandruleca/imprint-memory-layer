---
title: ADR 0406 — Artifacts are versioned records each Workspace keeps
description: An Artifact is a log of immutable events in its Workspace's store, with its files kept once by SHA-256; every publish adds a numbered Version, agents publish and only the person deletes.
---

- Status: Amended
- Date: 2026-12-12
- Scope: the store, Versions and the agents' changes through MCP; the person's actions in the dashboard and CLI and the `artifact/<id>` search source arrive with their Tasks of Feature T-grphc
- Amended by:
  - [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md) — an Artifact whose id another device also drew takes one derived from its identity, by a `reidentified` event
  - [ADR 0457](0457-a-deck-is-html-slides-shown-one-at-a-time.md) — Kind `deck` is published: HTML slides, with speaker notes named apart from the Version's files
  - [ADR 0469](0469-a-canvas-keeps-a-board-and-an-html-file-per-screen.md) — Kind `canvas` is published with a JSON board and one HTML file per screen
- Related: [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md), [ADR 0168](0168-skills-and-personas-are-kept-once-and-synced-to-paired-devices.md), [ADR 0005](0005-source-lifecycle-and-hybrid-retrieval.md), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)

## Context

The owner asked on 2026-12-12 for agents to make artifacts the way Claude's do: pages, documents, diagrams and design mockups the person looks at, kept by Imprint and found again in a library.
Imprint has no place for such work today.
Memories are chunked, redacted text for retrieval, not files to show; the Board holds Tasks; source snapshots hold redacted text of indexed files.
Agents revise what they make, often several times in one conversation, and the person wants to see each state, open it and share a chosen one.
Two agents on two devices can change the same work while the devices cannot reach each other, and the Board already settles that case with an event log merged by union ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)).

## Decision

An **Artifact** belongs to one Workspace and may belong to a Project.
Its id is `A-` and five characters of Crockford's base32, drawn like a Task's.
Its **Kind** is one of page (HTML, one or more files), document (Markdown), diagram (Mermaid), svg, image or code; canvas and deck are reserved for design mockups and slides.
Every Artifact has a title and a description of two to four sentences.

Each Workspace keeps its Artifacts in `data/artifacts[_<ws>].sqlite3` as a log of immutable events stamped with the Board's hybrid logical clock: created, published, renamed, described, moved to a Project, tagged, pinned, kept, thumbnail and deleted.
A projection keeps each Artifact's current state.
File contents are stored once per Workspace under `data/artifacts/<ws>/` by their SHA-256, so Versions that share a file share its bytes.

A **Version** is one published event: its own stable id, a number, the Version it was made from, a manifest of files (path, SHA-256, size, media type), the entry file, a change note, and who made it (device, client, agent name, session, and the Task its session held).
A Version never changes.
Publishing names the Version the publisher read; when it is no longer the latest this device holds, the publish is refused with the latest, and the publisher reads again.
A Version's number is the highest number the publishing device knows plus one.
Two Versions published from the same one on devices that could not reach each other both keep their number; the history shows them side by side, and the latest is the one with the higher number, then the later clock.
Links name a Version by its id, never by its number.
Every Version after the first carries a one-line change note.
Restoring an old Version publishes a copy of it as the newest.

An Artifact keeps its 50 newest Versions.
A Version the person marked Keep, and one a live Public link shows, are never pruned.
Pruning drops a Version's files and keeps its line in the history, by the same rule on every device, so no device asks another for files it pruned.

Agents create, publish, edit, rename, describe, tag, pin and move Artifacts.
Only the person deletes one, or marks a Version Keep, from the dashboard (behind the dashboard secret, [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)) or the CLI.
A delete is an event: the Artifact leaves the library and its files are removed ([ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)).

The latest Version's readable text is the replaceable source `artifact/<id>` in the Workspace's memory, with its own `artifact` origin, so `search` and `recall` find Artifacts and the library searches them the same way; a delete purges the source.

## Rejected alternatives

- **One store for every Workspace, like skills ([ADR 0168](0168-skills-and-personas-are-kept-once-and-synced-to-paired-devices.md)).** Artifacts carry a Project's work, and Workspaces exist to keep that apart; one shared store would show a client's mockups in another Workspace.
- **A row per Artifact whose newest change wins, with a history table, like the skills registry.** Two devices publishing at once would lose one Version; the Board's event log keeps both without a merge rule of its own.
- **Renumbering Versions after a sync so numbers stay unique.** The person's "v4" would point at different work after a sync; stable numbers with Version ids in links keep every reference true.
- **Keeping every Version.** Each Version may hold up to 50 MB and syncs to every paired device; 50 covers a long revision session, and Keep covers the ones worth more.
- **Letting agents delete.** The Board lets only the person delete Tasks for the same reason: an agent tidying up should not remove the person's work on every device.

## Consequences

The Board's clock, actor and id code is reused rather than copied.
Published bytes are never rewritten, so links, Public links and thumbnails can rely on them.
Storage grows with Versions until pruning; the dashboard shows the total.
A delete removes files on every paired device as its event arrives, so it cannot be undone from a peer.
The `artifact` origin needs a trust tier next to the others in `origin.py`.

## Invalidation conditions

- If agents need to publish Artifacts larger than 50 MB a Version, such as video, reopen where files live and whether they sync whole.
- If the person wants Artifacts shared across Workspaces, such as a design system used by several, add a cross-Workspace reference rather than moving the store.
- If concurrent Versions with the same number confuse people in practice (two reports of it), reopen the numbering.

## Validation

On Linux (WSL, Python 3.12), `tests/test_artifacts.py` passed: creating, publishing, find-and-replace edits and refusals of a stale base; two Versions made from one base on two devices keeping the same number, with links by Version id; the 50 newest Versions keeping their files beside a Version marked Keep, and pruned files removed; the person's Keep, restore and delete refused to agents; Workspaces kept apart.
The Board's tests passed after its clock moved to `imprint/event_clock.py`, which both stores share.
On Linux (WSL, Python 3.12), with an in-memory Qdrant and fake embeddings, `tests/test_artifacts_search.py` passed for the search source ([`imprint/artifacts/search.py`](../../imprint/artifacts/search.py)).
Indexing replaces `artifact/<id>` in the Artifact's Workspace and Project with its title, description, Kind, latest change note and readable text: a page's text without markup, scripts or styles, Markdown, Mermaid, an SVG's text and a code Artifact's code; an image gives only its title and description.
Its chunks carry the origin `artifact`, trust tier T1 (agent-authored); a new Version or a move to another Project leaves no chunk of the old one, and a delete purges the source, by the person's purge or by catch-up.
`search` (compact and full) and `recall` (with and without a plan) name a hit's Artifact with its title and its link in its Workspace, and `rank` orders only the library's live Artifacts by the same hybrid search and relevance rule.
An agent's change indexes in a background worker and never fails for it; without the embedding model on the device the Artifact is left to upkeep.
Upkeep's `artifacts` step decides what is due without reaching the vector store, waits for a Version's files to arrive, retries a failure after a week or a change, and ends the run without marking anything when the store is too busy.
The search, recall, MCP output, origin, upkeep, recordings and Artifact suites passed with these changes on 2026-12-12.
Windows and macOS have not run these tests yet, and indexing has not been measured with the real embedding model on a large Artifact.
