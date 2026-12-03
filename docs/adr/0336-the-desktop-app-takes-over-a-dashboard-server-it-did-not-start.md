---
title: ADR 0336 — The desktop app takes over a dashboard server it did not start
description: When the desktop app starts and a dashboard server already answers, it stops that server through its registration and starts its own, so its window always holds the person-acting secret; a server that keeps answering is reported instead of opened read-only.
---

- Status: Accepted
- Date: 2026-12-02
- Amends: [ADR 0025](0025-desktop-owned-background-service.md) — an existing API, including one started by `imprint ui start`, is no longer reused and left running on Quit; the app stops it and starts its own
- Related: [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (the per-launch secret), [ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md) (reloads keep it), [ADR 0050](0050-registered-dashboard-server-and-supervised-restart.md) (the registration in `imprint_ui.json`)

## Context

Since [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md), only a window that holds the secret its server was started with can act for the person: switch the Dispatcher's roles, answer prompts, start hosted sessions.
The desktop app reused a server that was already running ([ADR 0025](0025-desktop-owned-background-service.md)) and so held no secret for it; only `imprint ui open` took the port over.
On 2026-12-02, after installing v0.68.0-dev.3 on Northrend, the server an earlier window had started outlived that window, the app opened from the Start menu reused it, and every Dispatcher switch was refused (`PUT /api/tasks/dispatch` 403 in `imprint_ui.log`) while the page said to reopen it from the desktop app, which it already was.

## Decision

When the desktop app starts and a dashboard server already answers on its port, it stops that server by the pid in `imprint_ui.json`, waits up to five seconds for the port to clear and starts its own server with its own secret, as `imprint ui open` already did.
If a server still answers after that, the startup screen says so and names `imprint ui stop`, with **Try again**, instead of opening a window whose actions that server refuses.

## Rejected alternatives

- **Keep reusing the running server, read-only.** That is the state this record removes: a desktop window that cannot act, with no step inside the app that fixes it.
- **Write the secret to a file the app can read back.** Every process of the person's account could read it, including the agents [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) keeps from acting for the person.
- **A "Take control" button in the read-only window.** It would make the person act on a state the app can resolve on its own, and the takeover stops the same things either way.

## Consequences

- A desktop window can always act for the person, after an update, a crash of an earlier window or `imprint ui start`.
- Opening the app stops a server someone else started: work it was doing ends as on `imprint ui stop` (hosted Cursor sessions, Dispatched runs it watched), and a browser tab on the port reconnects to the app's server.
- Quit stops the server the app started; a daemon that `imprint ui start` started is no longer left running by the app, which replaced it.

## Invalidation conditions

- If a server that should outlive the app (one serving another person or a container) has to share the port with it, then the app needs a way to tell such a server apart before it stops it.
- If stopping by registration misses servers that answer on the port (an older release that does not register), then the report on the startup screen shows it, and the app should find the listener by port instead.

## Validation

`ui-electron/main.test.js`: a server already answering is killed by its registered pid and replaced by the app's own service, also when the runtime comes from the bundled CLI; Quit stops that service; a server that keeps answering leaves the startup screen naming `imprint ui stop` and opens no dashboard. With the previous `main.js`, those tests fail. Not yet run in a packaged app on Windows, macOS or Linux.
