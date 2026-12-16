---
title: ADR 0469 — A canvas keeps a board and an HTML file per screen
description: A canvas Version carries its screen layout, notes and links in board.json and the content of each screen in an individual HTML file.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Publishing, reading, search and paired-device storage of canvas Artifacts
- Amends:
  - [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md) — agents may publish the reserved canvas Kind and search includes its board text
  - [ADR 0410](0410-agents-publish-artifacts-through-two-core-mcp-tools.md) — a canvas publish validates the complete design and get lists its screens
- Related: [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md) (unchanged sync format), [ADR 0457](0457-a-deck-is-html-slides-shown-one-at-a-time.md) (explicit Kind), [canvas format](../artifacts.md#canvases)

## Context

A design can contain dozens of screens.
Changing one screen should leave the others and their shared assets intact.
Moving a screen or changing its title should preserve links to it.
T-qghfs records the person’s choice of separate HTML files and one JSON board, with ordinary Artifact history and compatibility with v0.78.0.

## Decision

Publish with `kind="canvas"` and the fixed entry `board.json`.
Keep the board, screens and shared assets in the Version’s ordinary file manifest.
The [format](../artifacts.md#canvases) assigns stable ids to screens and positioned notes.
The page label groups screens and notes.
A link names an element selector on its source screen and a destination screen id.
The optional start id defaults to the first screen.

Validate the complete resulting board and its HTML files before saving a Version, including carried files.
Reject unknown fields, ambiguous ids, repeated JSON keys, invalid dimensions, missing files and missing destinations.
Treat labels and notes as plain text and leave selector resolution to the viewer.
Read the board as data again on a receiving device.
Use the normal credential checks before a write and index redacted board text and readable HTML of listed screens only.
The MCP get reply lists each screen’s id, title, page, dimensions and file.

## Rejected alternatives

One HTML document for the whole design would force a small screen change to replace the entire board and couple layout to executable content.
A separate Artifact per screen would lose the single Version that pins the layout and every screen together.
A new sync record for positions would require older devices to understand it before they could preserve a design.

## Consequences

The existing latest-Version check protects concurrent publications.
The file count and byte limits apply to all screens and shared assets together.
Removing a screen from the layout removes it from search, while an unused file stays in the Version until explicitly removed.
Notes travel with the design.
Devices without a canvas viewer can preserve the files and show the JSON source.
This decision leaves interactive viewing, prototype navigation and sharing to their respective Tasks.

## Invalidation conditions

If moving a screen requires changing its id, then revise how references identify screens before supporting such a move.
If a supported peer discards the board or a screen, then suspend canvas publication to that peer until it preserves the complete Version.
If a common design exceeds the ordinary file limits, then revisit the packaging before increasing those limits for all Artifacts.

## Validation

Tests on Linux under WSL exercised MCP publication and readback, changing a single screen, layout edits, refusal of stale writes, validation, credential handling and replacement of indexed text.
Two temporary workspaces exchanged two Versions.
The actual v0.78.0 source imported both Versions and retained every file by hash.
No native Windows or macOS run or live presentation was performed.
