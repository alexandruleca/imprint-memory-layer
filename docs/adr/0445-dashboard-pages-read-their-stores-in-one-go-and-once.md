---
title: ADR 0445 — Dashboard pages read their stores in one go and once
description: A report the dashboard shows fetches each result from SQLite in one step, reads each store and setting once, and is computed once for everyone asking, so a page answers while the server is busy.
---

- Status: Accepted
- Date: 2026-12-16
- Related: [ADR 0152](0152-dashboard-summaries-are-served-stale-while-they-refresh.md) (summaries served stale), [ADR 0337](0337-a-dispatcher-switch-answers-with-the-switch-alone-off-the-event-loop.md) (a switch answers at once), [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) (Live), [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md) (Needs you), [architecture](../architecture.md#pages-that-answer-while-the-server-is-busy)

## Context

On Alex's Windows PC the dashboard showed "Local service is unavailable" now and then, and Live, Board, Features and Needs you took from 10 seconds to over 90.
The same reports over the same data took 0.2 to 3.4 seconds in a process of their own.

The difference is Python's lock, which one thread holds while it runs.
`sqlite3` gives it up for every row it fetches and then waits to get it back.
A waiting thread asks for the lock after 5 ms, and Windows rounds that up to its timer of about 15 ms.
One row took 11 ms beside one thread that computes and 66 ms beside three, and the server's event loop woke 41 ms late.

The reports made this worse in four ways:

- They read thousands of rows one at a time: 929 Task states, 2,865 leases for one held Task, 20,910 event ids for a sync.
- They asked the same thing again and again. Needs you read the whole Board 24 times, and the Dispatcher's status opened its store 134 times and read `config.json` 69 times.
- Every window computed its own copy at the same time, and a copy whose caller had given up was finished all the same.
- Live asked Windows about 1,220 sessions whose processes had ended long ago, at every read.

## Decision

A report that the dashboard, the desktop app or a paired device asks for again and again follows three rules.

- **One fetch per result.** [`sqlite_rows.fetch`](../../imprint/sqlite_rows.py) has SQLite put a whole result into one JSON text, so a result of any size waits for the lock once. Times keep all their digits.
- **One reading per page.** Inside [`page_reading`](../../imprint/page_reading.py) a store keeps its connection, and the Board, a Task's history, the settings, the workspaces and this device's identity are read once. A change made inside is seen by what is read after it. Code that decides on a claim or changes something reads outside it.
- **One computation for everyone asking.** [`shared_reads`](../../imprint/shared_reads.py) lets a request for Live, Needs you, the waiting count or the Dispatcher's status join the one that is being computed. A request made after a write through the API never joins one that began before it.

Three smaller changes belong to it:

- On Windows the dashboard server asks for a 1 ms timer and switches threads every millisecond ([`thread_switching.py`](../../imprint/thread_switching.py)).
- A session whose process is gone is marked as ended the first time it is found, and not asked about again.
- The health check answers on the event loop, and the outage notice shows after three missed checks in a row instead of one.

## Rejected alternatives

- **Serving these reports stale while they refresh**, as the Home summaries are (ADR 0152). The person acts on these pages: an answered question or a moved Task that still shows reads as a click that did nothing.
- **Switching threads faster without the Windows timer.** At 0.5 ms a row took 0.1 ms beside three busy threads, but four busy threads together did 2.58 million steps instead of 3.83 million. With the 1 ms timer they did as many as before.
- **Only the faster switching.** A row still took 5.8 ms beside three busy threads, so 929 states would take over 5 seconds.

## Consequences

- Measured on a copy of Alex's data on that PC (900 Tasks, 1,230 session records), in seconds, before and after:

| Page | Alone | Beside one busy thread | Beside three |
| --- | --- | --- | --- |
| Board | 0.35 → 0.25 | 75.35 → 0.57 | not measured → 1.37 |
| Features | 0.20 → 0.13 | 35.54 → 0.27 | not measured → 0.60 |
| Live | 0.17 → 0.22 | 58.57 → 0.78 | not measured → 2.39 |
| Needs you | 2.71 → 0.87 | over 1,200 → 2.68 | not measured → 8.73 |
| Dispatcher status | 4.72 → 2.55 | not measured → 3.21 | not measured → 12.66 |
| Waiting count | 3.41 → 0.99 | not measured → 3.04 | not measured → 11.03 |

- The earlier release's Needs you had not finished after 20 minutes beside one busy thread when its measurement ended, so the pages after it have no earlier figure.
- `fetch` returns text, integers, floats and NULL only, needs every column to have its own name, and holds the result twice in memory while it is read.
- Rows read inside one page reading may be shared, so a caller that changes one copies it first.
- A change another process makes while a page is being read shows at the next read, as it would have had it come a moment later.
- A 1 ms timer costs a laptop some battery while the dashboard server runs. How much was not measured.

## Invalidation conditions

- If Python without the global lock becomes the runtime, rows no longer wait: the faster switching and `fetch` can go, and the one reading stays for its own sake.
- If a page shows something from before the person's own change, a write does not count as one for `shared_reads`: fix that write, or stop sharing that report.
- If these pages take over 3 seconds again beside background work, profile them beside a busy thread on Windows; alone or on Linux the cause does not show.

## Validation

- `tests/test_board_reading.py` runs a thread that never waits beside a Board of 900 Tasks, counts the reads of the Board, the settings and the connections, and checks that a change made inside or through the API is seen.
- The table's figures come from the installed release and this change, each in a process of its own on Windows 11 with Python 3.13, over the same copy of the data.
- `test_board_reading.py`, `test_agent_activity.py`, `test_tasks.py`, `test_tasks_api.py`, `test_tasks_sync.py`, `test_needs_you.py` and `test_agents_live.py` also pass on native Windows with the installed runtime (283 tests).
- Not verified yet: the pages in Alex's own dashboard server, which runs the change only after an update, and macOS.
