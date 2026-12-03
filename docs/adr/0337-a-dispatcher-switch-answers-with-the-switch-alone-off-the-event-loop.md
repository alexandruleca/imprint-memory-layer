---
title: ADR 0337 — A Dispatcher switch answers with the switch alone, off the event loop
description: The Board's role, client and Keep switches (`PUT /api/tasks/dispatch`) switch in a worker thread and answer with the switch's own state; the strip shows that at once and fetches the whole status in the background, so a switch no longer waits seconds for the status or holds the dashboard's ping.
---

- Status: Accepted
- Date: 2026-12-03
- Related: [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) (the roles), [ADR 0307](0307-the-dispatchers-status-answers-from-what-the-device-knows.md) (the status's cost), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (the secret first blamed), [ADR 0152](0152-dashboard-summaries-are-served-stale-while-they-refresh.md) (the strip's cached reads)

## Context

On 2026-12-03 at 06:55, after Northrend restarted, each role switch on the Board's strip took seconds, and meanwhile the dashboard said "Local service is unavailable. Start Imprint or wait for it to reconnect."
`imprint_ui.log` shows both switches answered 200, so the person-acting secret ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)) was not refusing anything.
The `PUT /api/tasks/dispatch` handler was `async` and answered with the whole Dispatcher status, built on the server's event loop.
On Northrend's live data that status took 11.6 s on the first call after the restart and 4.0 s warm (a cProfile run: Board history for about 200 Done Tasks' symptoms, landing, `gh` budget calls, git subprocesses); `GET /api/tasks/dispatch` took 2.3–3.4 s.
While the event loop built it, no other request was answered, and the page's heartbeat, which pings `/api/ping` every 5 s with a 4-second timeout, reported the service down.
The strip then fetched the whole status again before it let the person switch anything else.

## Decision

The switch reads its JSON body on the event loop and does the rest in a worker thread (`run_in_threadpool`).
It answers with `status.switch_state`: `workspace`, `on`, `roles`, `refine`, `role_clients`, `keep`, `keeping` and `stopgaps`, read from the stores alone (83 ms cold, 8 ms warm on Northrend's data).
The whole status builds its own copy of those fields from the same function.
The strip merges the answer into the status it shows, re-enables its switches and fetches the whole status in the background.

## Rejected alternatives

- **Make the whole status fast enough to answer a switch.** [ADR 0307](0307-the-dispatchers-status-answers-from-what-the-device-knows.md) cut it from over 40 s to about 7 s on 2026-12-01, and it costs 4 s again; its parts (symptoms, landing, the GitHub budget, project folders) keep growing with the Board. A switch does not need any of them, so it should not wait on them. Making the status cheaper is still worth doing for its own sake.
- **Keep the whole status in the answer, built in a worker thread.** That would stop the false "unavailable" notice, but each switch would still wait 4–12 s, and the strip's second read would add as long again.
- **Remove the person-acting secret.** It was not involved: the log shows the switches answered 200.
- **Lengthen the heartbeat's timeout.** That hides the notice, while every other request would still wait behind the event loop.

## Consequences

- A switch shows within the time the store writes take. What the switch changes elsewhere (the next Tasks, what is paused, the symptoms) appears with the next status, a few seconds later.
- The person can flip several roles in a row without waiting for the status between them.
- A client that wants the whole status after a switch reads `GET /api/tasks/dispatch`. In this repository only the strip calls the switch.
- The Board's other writes in `tasks_api.py` (create, move, comment, answer, dismiss) are still `async` handlers doing their store work on the event loop. They take milliseconds today; they need the same treatment if they ever reach the status's cost.

## Invalidation conditions

- If the switch's own reads become slow (`tasks.keeping` reads the Board's settings), then the switch holds a worker thread for that long, though the event loop stays free.
- If a client needs the whole status atomically with the switch, then the switch would need to answer with it again, built in the worker thread.

## Validation

`tests/test_dispatch_roles.py`: a switch runs `set_roles` with no running event loop in its thread, never calls `status.status`, answers exactly `switch_state`, and the whole status shows the same fields. It fails on the previous handler ("the whole status").
`imprint/ui/tests/board.spec.ts`: with the whole status taking 8 s, a role switch shows pressed and the strip is enabled again within 2 s, keeping the rest of the status shown; it fails on the previous strip.
Not yet measured on Northrend's packaged app.
