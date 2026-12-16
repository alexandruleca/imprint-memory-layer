---
title: ADR 0482 — Desktop reloads fetch a new document
description: A desktop reload fetches a fresh document and uses the existing trusted IPC channel for the dashboard secret.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0368](0368-desktop-seeds-person-acting-over-ipc-when-the-fragment-is-gone.md) — use its IPC path for keyboard and page reloads alike
- Related: [ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md)

## Context

The workspace switch succeeded on the server while the first reload in Electron 45 left the previous workspace on screen.
The navigation handler replaced the reload with a load of the same URL with a new fragment.
Chromium treated that as a change within the current document.

## Decision

Let same-address page reloads proceed after the origin check.
Use the web contents' reload method for F5, Ctrl+R and Cmd+R.
The trusted main frame obtains the secret from the existing preload channel when the new document has no fragment.
A different same-origin destination still receives the fragment on navigation.

## Rejected alternatives

A second reload could repeat a request and leave other callers and keyboard shortcuts with the same problem.
Changing only the workspace picker would also leave the update button affected.

## Consequences

The application can switch workspace on the first attempt without storing a secret in the browser.
The existing origin, frame and window checks still apply and unsaved changes can still prevent leaving.

## Invalidation conditions

If Electron changes its navigation or preload timing so a reload cannot obtain the secret before the first authorized action, revisit the reload path and repeat the workspace trial.

## Validation

Two regression tests failed before the change.
The desktop tests passed on Windows and Linux.
In a real Electron 45 on Linux with the dashboard export and a disposable loopback API, the original switch reached the API without fetching a new document.
After the change the switch, F5 and Ctrl+R each fetched a document and switching back was authorized.
A native macOS keyboard trial remains unverified.
