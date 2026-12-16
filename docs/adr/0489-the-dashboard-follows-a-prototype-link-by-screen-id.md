---
title: ADR 0489 — The dashboard follows a prototype link by screen id
description: A sandbox can request a destination already linked from the current screen and the dashboard resolves it within the displayed board.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Playing and checking a canvas in the dashboard
- Related: [ADR 0470](0470-a-canvas-keeps-a-board-and-an-html-file-per-screen.md), [ADR 0487](0487-the-dashboard-draws-a-canvas-and-runs-the-screens-in-view.md), [Playing a prototype](../artifacts.md#playing-a-prototype)

## Context

A canvas already names links by CSS selector and destination screen id.
The dashboard cannot inspect an opaque screen's DOM, and agent code running there can send messages of its own.
An edit can remove a linked element without changing the board.

## Decision

The Artifact origin adds a script to a screen opened with `?prototype`.
The parent sends the screen's selectors as structured data after load.
In Play the script follows a matching click or keyboard activation and reports Escape.
The dashboard accepts requests only from the active opaque frame and resolves the requested id against both that screen's declared links and this board's screens.
Each transition replaces the frame, including a return to the same screen.
The parent keeps history and the board view.

Running board frames report missing selector indices for their own arrows.
The agent's read checks saved HTML with the existing HTML parser and CSS selector library without executing scripts.

## Rejected alternatives

Giving the frame a dashboard navigation URL would let untrusted code choose a location outside the prototype.
Using a static parser alone would miss elements created after load.

## Consequences

The sandbox and the saved files stay unchanged.
A screen can request one of its declared transitions without waiting for a real click.
Diagnostic reports from the frame are hints.
Scripts and browser-specific selectors can make the live and saved checks disagree.
Going back reloads the screen and discards its local interaction state.

## Invalidation conditions

If a flow needs to preserve form state across transitions, then revisit the lifetime of the frames and the source checks before keeping inactive frames alive.
If saved-markup diagnostics routinely misidentify dynamic controls, then distinguish a browser check from an unverified selector in the tool.

## Validation

On Linux, the canvas and origin unit tests covered removal, malformed selectors and injection without changing the sandbox.
Playwright in Chromium exercised three screens at 1440 × 900 and 390 × 844, ordinary handlers, keyboard operation, an unrelated frame and unlisted destinations.
Other browser engines and native touch devices were not tested.
