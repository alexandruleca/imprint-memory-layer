---
title: ADR 0490 — The person saves canvas edits in one Version
description: The dashboard sends changes to positions, sizes and notes by id and the store applies them to the latest board in a single write.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Editing a canvas as the person in the dashboard
- Related: [ADR 0470](0470-a-canvas-keeps-a-board-and-an-html-file-per-screen.md), [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)

## Context

An Artifact retains its 50 newest Versions and the Versions protected from pruning.
A drag can produce many intermediate positions.
An agent can publish while the person arranges the canvas and even remove some of its screens.

## Decision

Keep a round of edits in the viewer, with local undo and redo, until the person chooses Save.
The editor keeps its own snapshot when a refresh replaces the displayed Version.
Send only the fields changed since that snapshot to the dashboard's secret-protected arrange POST.
The server accepts screen positions and sizes, changes to note positions and text, new notes and note removals.
Read the latest canvas inside the existing workspace write transaction.
Apply those fields by stable id, preserving every other field and file.
On the same field the person's edit wins.
Report items that no longer exist and new notes whose page vanished.
Validate the resulting board with the existing publish checks, including the credential scan.
Record a single Version by the person with a summary of the applied changes, or none if no changes remain.
Agent publishes keep the existing strict base check.

## Rejected alternatives

Publishing once per gesture spends the retention budget on intermediate layouts.
Replacing the board wholesale from the browser discards concurrent work and gives the endpoint more authority than arranging requires.

## Consequences

There is no new file format or sync event.
The round lives in memory until Save.
A failed request keeps the edits, but a crash can lose them.
The merge assumes ids continue to identify the same items.
The ordinary Version history retains the agent's previous layout.

## Invalidation conditions

If screen ids are reused for unrelated designs across Versions, then detect identity changes before applying edits.
If people need crash recovery, then revisit the lifetime and protection of local drafts.

## Validation

On Linux the arrangement tests exercise the secret, field restrictions, a newer publish, a removed screen, unchanged files, one Version by the person and rejection of an agent's stale base.
The dashboard tests exercise the editor in Chromium at desktop and phone sizes.
Native touch hardware and other browser engines remain unverified.
