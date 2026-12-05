---
title: ADR 0330 — Desktop reload restores person-acting; browser tabs stay read-only
description: After a reload the desktop app re-supplies the person-acting fragment so writes keep working; a browser tab that lost the secret stays readable and says how to reopen.
---

- Status: Amended
- Date: 2026-12-02
- Amends: [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) — credential lifetime across a reload of an already-authorised page
- Amended by: [ADR 0367](0367-desktop-seeds-person-acting-over-ipc-when-the-fragment-is-gone.md) — IPC seed when the fragment is not re-attached
- Related: [ADR 0025](0025-desktop-owned-background-service.md) (desktop-owned service), [ADR 0232](0232-agents-get-their-own-desktop-window-and-a-fourth-orb-action.md) (Agents window)

## Context

[ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) delivers the per-launch secret out-of-band in the URL fragment (`#dashboard=…`).
The React app reads it once into memory and strips it from the address so it is never sent on HTTP.
A reload of that page (F5 / Ctrl+R in the desktop window, or a browser tab) therefore opens without the fragment: person-acting writes fail with 403 until the person reopens through the desktop app or `imprint ui open`.
ADR 0320 covers a bare navigation to the port and the desktop app's opening and navigating of the Agents window; it does not say what a reload of an already-authorised page should do.
On 2026-12-02 the person chose: restore access on desktop reload.

## Decision

**Desktop app.** While the desktop window holds the launch secret, same-origin navigations and reloads (F5, Ctrl+R, Cmd+R) load the destination with `#dashboard=…` re-attached.
The main dashboard window and the Agents window both do this.
Person-acting keeps working after a reload without writing the secret to `sessionStorage` or any other durable store.

**Browser tabs.** A tab opened without the launcher, or that reloads after the fragment was stripped, stays fail-closed for person-acting.
The page shows a clear read-only notice that says to reopen from the desktop app or run `imprint ui open`.
A person-acting 403 from the server is shown with that same guidance, never only the bare "Only the person's dashboard may do this" detail.

## Rejected alternatives

- **Keep the secret in `sessionStorage` for the tab.** Survives a reload in every surface and is gone when the tab closes, but the browser profile on disk may hold it while the tab is open and local agents can read the profile.
  The person preferred restoring only where the launcher already holds the secret.
- **Leave the secret gone on every reload and only improve the 403 copy.** Clearer than today's bare error, but the desktop app already holds the secret in memory and can re-supply it without broadening exposure; dropping person-acting on every Ctrl+R in the app is worse than restoring there.

## Consequences

- Reloading the desktop dashboard or Agents window keeps answering prompts, starting hosted sessions and switching Dispatcher roles.
- A browser tab to the port remains a read-only view after reload; a compact note in the top bar (not a page banner) tells the person how to get a privileged window again, without changing `<main>` layout height.
- The secret still lives only in the launcher process and in page memory for the life of a load; it is not written to disk by this change.
- Keyboard reload (F5, Ctrl+R, Cmd+R) and same-origin navigations still re-attach the fragment; loads that never fire those hooks (including `location.reload()` and force reload) are covered by [ADR 0367](0367-desktop-seeds-person-acting-over-ipc-when-the-fragment-is-gone.md).

## Invalidation conditions

- If the desktop app can no longer re-attach the fragment on reload and the IPC seed in ADR 0367 also fails, choose another in-memory channel from the main process to the page, still without durable storage.
- If browser tabs must keep person-acting across reload without the launcher, reopen the `sessionStorage` option with a fresh security review.

## Validation

- `ui-electron/main.test.js`: after the page URL has lost the fragment, Ctrl+R / F5 and a same-origin `will-navigate` reload the dashboard and Agents windows with `#dashboard=` restored.
- `ui-electron/navigation.test.js`: `hasDashboardSecret` / `withDashboardSecret` round-trip.
- `imprint/ui/tests/person-acting.spec.ts`: a reload that re-supplies the fragment keeps the secret on API calls and hides the notice; a browser reload without the launcher shows the read-only notice.
- See also [ADR 0367](0367-desktop-seeds-person-acting-over-ipc-when-the-fragment-is-gone.md) for the IPC channel.
