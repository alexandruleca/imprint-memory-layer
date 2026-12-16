---
title: ADR 0459 — A dashboard update attempts one automatic reload
description: Once the server runs the new release, the dashboard stops polling and offers a manual reload if the person decides to stay.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0050](0050-registered-dashboard-server-and-supervised-restart.md) — how the update dialog handles a reload that the person declines
- Related: [Notes](../notes.md#writing), [dashboard](../dashboard.md)

## Context

An unsaved Note can ask the browser or desktop app to confirm a reload.
After an update the dashboard checked the server every two seconds and reloaded on every answer naming the new version.
Dismissing the question left the checks running and interrupted the person again while they tried to save their words.

## Decision

The [update dialog](../../imprint/ui/src/components/update-button.tsx) ends its wait when the first check reports the target release.
It ignores later answers from checks already in flight and attempts one automatic reload.
If the person stays, the top bar offers **Reload** and the dialog offers **Reload dashboard**.

## Rejected alternatives

- Continuing to poll until the page actually unloads repeated the question after the person declined.
- Disabling the check for unsaved words during an update could discard a draft whose save failed.

## Consequences

The person can close the dialog, finish saving and reload when ready.
Until then the old page runs against the updated server.
The manual reload still asks about words at risk and never starts another installation.

## Invalidation conditions

If a release cannot serve the previous dashboard long enough for a person to finish saving, revisit when the dashboard may start that update.

## Validation

On Linux under WSL, Chromium running `imprint/ui/tests/update.spec.ts` showed three `beforeunload` prompts for one update after the server refused a Note.
With the change it showed one prompt, kept the draft after dismissal, saved it on retry and reloaded on request.
The test for automatic reload when the installer hands over also passed.
The native desktop confirmation dialog and a real installation were not exercised.
