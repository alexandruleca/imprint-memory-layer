---
title: ADR 0248 — Needs you shows one entry per Task, on its own tab
description: The Needs-you list groups its rows into one entry per Task, shows the first five on Home and the Board and the whole list on a tab of the Agents page with filters and pages of ten, dismisses an entry or everything the filters show in one call, and the orb and tray count entries and open that tab.
---

- Status: Amended
- Date: 2026-11-29
- Amends: [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) — where and how the list shows: grouped per Task, a preview on Home and the Board, the whole list on its own tab; the count the orb and tray show, and where it leads
- Amended by: [ADR 0288](0288-landing-is-shown-on-done-tasks-and-needs-you-lists-what-waits-to-land.md) — the list's reasons: Waiting to land is a filterable kind; escalated entries sort ahead of ordinary ones
- Related: [ADR 0217](0217-the-simple-dashboard-lists-the-board-as-tasks.md) and [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) (the Agents page's tabs, in both dashboards), [ADR 0232](0232-agents-get-their-own-desktop-window-and-a-fourth-orb-action.md) (the Agents window), [ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md) (agents waiting for an answer)

## Context

ADR 0241 put one row per reason on Home and above the Board's columns. On 2026-11-29, a copy of the owner's live Board held 28 rows:

- On the Board they took about 1,700 px. The columns started 2,200 px down, below the bottom of a 1440×900 window and of the 2,400 px screenshot.
- One Task appeared three times (T-kh600: an Imprint comment and two agents' comments), and two others three times each.
- "Assigned to you." was written fourteen times.
- No row said its project, though two projects' Tasks were mixed.
- Clearing the list took 28 clicks.

The owner asked for "at least pagination and a better way to view things". In this session's question round, they chose:

- a grouped list with a tab of its own, with Home and the Board showing the first five;
- dismissing per Task, plus "Dismiss all shown" after a confirmation.

## Decision

- **One entry per Task.** The rows of one Task in one workspace (comments, assignment, review, the person's move, stale) are one entry. It shows the newest reason, and the others sit behind "N more". A row without a Task (the Dispatcher, an agent asking without a Task) is an entry of its own. Entries whose agent waits for an answer come first, as that agent is blocked; then the newest. Each row now carries its Task's `project`, and an entry shows it when the list spans projects.
- **Home and the Board show a preview.** Each shows the first five entries, one line each, with a count per reason that opens the tab filtered to that reason, and "See all N". The Board's preview folds as before. An empty Board shows it too, since rows can come from other workspaces and from the Dispatcher.
- **The whole list is the Agents page's Needs-you tab** (`/agents/#needs-you`), in both dashboards, with the count of entries on the tab. It filters by reason (`?needs=<kind>` in the address), by project and by text, and shows ten entries a page.
- **Dismissal.** An entry's ✕ dismisses all its rows. "Dismiss all N" dismisses every row the filters show, after the person confirms it; a filter on one reason dismisses only that reason's rows. Either is one call, though the list holds comments from every workspace: `POST /api/tasks/needs-you/dismiss` takes `rows`, each `{id, workspace}` (any number, as rows from Tasks have no cap; every id and workspace checked before any row is dismissed), besides the single `id` and one workspace's `ids`. "Dismissed N entries" shows only once that call succeeded; a failed call says why and puts the entries back. What a dismissal means is unchanged from ADR 0241: a comment is read, and another row returns when its Task changes.
- **Counts.** `/api/agents/waiting` counts entries beyond the waiting agents, not rows, so the orb and tray match the dashboard (`needs_you`). It also says how many entries the tab lists (`needs_you_listed`), an agent's question included, which `needs_you` leaves to the agents so that it counts once. While the tab lists anything, a count leads the desktop app's Agents window to the Needs-you tab instead of the Board; otherwise to Live. An API without `needs_you_listed` leaves the rows beyond the agents to decide.

## Rejected alternatives

The owner weighed three options in the question round:

- **Grouped and paged where it is, without a tab.** Five entries a page on Home and the Board. This was the recommendation, and the owner chose the tab instead so that the whole list has room for filters, while the Board keeps its columns in view.
- **A side sheet from the Board's toolbar.** It keeps the columns clear, but hides what waits behind a button on the page where the person works the Tasks.
- **Keeping one row per reason, only paged.** Pages of repeated Tasks still take several clicks to clear one Task.

For the dismissal's call, the first implementation sent one call per workspace. The review of 5641483 (2026-11-29) found that a selection holding another workspace's comment sent two requests, against the Task's one bulk call, and that a failed request still ended in "Dismissed N entries". A call per workspace also lets one request fail after another succeeded.

For dismissal, the owner turned down "per Task only" and "one row at a time": a list of 28 needed a way to clear one reason at once.

## Consequences

- The Board's columns start about 700 px down on a 1440×900 window with the owner's data, instead of 2,200 px.
- Clearing a Task's reasons takes one click, and clearing a reason's entries takes two.
- The tray and the orb show smaller numbers than before for the same rows: 22 entries instead of 28 rows on the owner's data.
- A dashboard newer than its API shows no project on entries. An API older than this one refuses `rows`, so a bulk dismissal fails with the error, and single dismissals still work.
- "Dismiss all" cannot be undone from the dashboard, as single dismissals cannot be. Comments are marked read, and the other reasons return when their Task changes.

## Invalidation conditions

- If entries routinely hold rows that need different actions, so that dismissing them together drops something the person meant to keep, give each reason its own dismissal in the preview, not only in "N more".
- If the list stays under a page for most people (counted once the dashboard counts page visits), fold the tab back into the preview.
- If the API learns to group rows itself, the dashboard should read its entries instead of grouping them.

## Validation

- Python, Linux (`.venv`, Python 3.12):
  - `tests/test_needs_you.py`: rows name their Task's project; several rows are dismissed in one call; 502 rows (501 assigned Tasks and a comment) are dismissed in one call, which the first 500 cap refused with 400; a bulk dismissal checks every id first; the orb counts one entry per Task; rows without a Task count apart; an asking agent alone counts once and is listed (`needs_you_listed` 1).
  - The Needs-you, session, Board and Live suites: 162 tests OK.
- Playwright, Chromium on Linux, against a fresh static build:
  - `tests/needs-you.spec.ts`: the first five on Home, one per Task, with the blocked agent first; the reason count opening the filtered tab; filters by reason, project and text with pages of ten; one call for an entry's rows; Dismiss all after a confirmation, per workspace; the Board's one-line preview and its fold; the simple dashboard's tab.
- `ui-electron/main.test.js`: the count opens the Needs-you tab, also when an agent asking a question is all the list holds; nothing listed opens Live. 59 tests OK.
- Screenshots over a copy of the owner's live Board: the Board with its columns in view, and the tab.
- One call across workspaces and the failure's message, macOS (arm64), 2026-11-30:
  - Python 3.12.8: `tests/test_needs_you.py`, 23 tests OK, among them rows of two workspaces dismissed in one `rows` call (the comment read in its own workspace) and a `rows` call refused whole for an unknown workspace, a long id, a row that is not an object or a workspace that is not text.
  - Playwright, Chromium headless shell 156, against a fresh static build: `tests/needs-you.spec.ts`, 7 tests OK. "Dismiss all" over comments of two workspaces sends one `rows` request. A refused request shows "Not dismissed" with the API's error, a single toast and the entries back. On the dashboard before this change, both tests fail: two requests, and a "Dismissed 13 entries" toast beside the failure.
- Not run: the real desktop app's Agents window.
