---
title: ADR 0368 — Desktop seeds person-acting over IPC when the fragment is gone
description: A trusted desktop window that reloads without #dashboard= asks the launcher for the secret in memory; browser tabs stay read-only.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md) — how the desktop restores person-acting after a reload that never re-attaches the fragment
- Amended by: [ADR 0482](0482-desktop-reloads-fetch-a-new-document.md) — keyboard and page reloads fetch a fresh document
- Related: [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (person-acting secret), [ADR 0232](0232-agents-get-their-own-desktop-window-and-a-fourth-orb-action.md) (Agents window), [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) (Echo's Companion settings)

## Context

[ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md) re-attaches `#dashboard=` on keyboard reload (F5 / Ctrl+R / Cmd+R) and same-origin `will-navigate`.
It left `location.reload()` from page script (workspace switch, update button) and Ctrl+Shift+R unintercepted: the page opens without the fragment, shows Read-only, and opening the window again from the floating menu only shows that same loaded page.
ADR 0330's invalidation condition already named the fix: an in-memory channel from the main process to the page, still without durable storage.

## Decision

Trusted desktop windows (the main dashboard, the Agents window, and Echo) may ask the launcher for the per-launch secret over a synchronous IPC channel when the address holds no `#dashboard=` and page memory has none yet.
The preload exposes `electronAPI.personActingSecret()`; the main process answers only for those windows' main frames on the dashboard origin, and returns the same secret `authorizeURL` already puts in the fragment on open.
Browser tabs have no preload channel and stay fail-closed as in ADR 0330.
Keyboard reload and `will-navigate` still re-attach the fragment; the IPC path covers every other load of an already-authorised window.

## Rejected alternatives

- **Only change `location.reload()` callers to `loadURL(authorizeURL(…))` via IPC.** Fixes workspace switch and the update button, but not force reload, renderer recovery, or any future scripted reload; the gap ADR 0330 left would remain.
- **`sessionStorage` for the secret.** Rejected in ADR 0330; still writes into the browser profile while the tab is open.
- **Re-navigate with the fragment on every `did-finish-load` that lacks it.** Double-loads the page and flickers; seeding page memory is enough for person-acting headers.

## Consequences

- Switching workspace or finishing an update in the desktop app keeps person-acting without reopening from the tray.
- Force reload and any other load that bypasses `before-input-event` keep person-acting in trusted windows.
- The secret still lives only in the launcher process and in page memory for the life of a load; it is not written to disk.
- A browser tab to the port remains a read-only view after reload.

## Invalidation conditions

- If Electron's sandbox or context isolation can no longer carry a sync IPC answer into the page before `ensureDashboardSecret` runs, choose another in-memory injection that still refuses untrusted windows and durable storage.
- If a window that must not act for the person (orb, halo, wake listener) can invoke the channel and receive the secret, close the channel until the trust check is fixed.

## Validation

- `ui-electron/main.test.js`: a trusted dashboard or Agents sender gets the secret over IPC; the launcher / an untrusted sender gets `null`.
- `imprint/ui/tests/person-acting.spec.ts`: with `electronAPI.personActingSecret` and no fragment on reload, person-acting stays; without the API, the read-only notice remains.
