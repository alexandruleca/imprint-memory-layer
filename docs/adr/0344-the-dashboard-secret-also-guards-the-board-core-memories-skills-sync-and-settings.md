---
title: ADR 0344 — The dashboard secret also guards the Board, core memories, skills, sync and settings
description: Every Board write on the dashboard API, core memory and Organize decisions, skill changes, pairing and sync, settings other than the desktop app's own, and updates now need the per-launch secret, because the API makes each of them as the person.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) — the list of routes that require the per-launch secret
- Amended by:
  - [ADR 0367](0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md) — the list of routes that require the per-launch secret: the export download
  - [ADR 0377](0377-the-dashboard-secret-travels-in-a-one-shot-file-not-argv-or-the-environment.md) — launcher hand-off is a one-shot file, not argv or the environment
  - [ADR 0378](0378-an-agents-use-workspace-for-an-unapproved-folder-waits-for-the-person.md) — the list of routes that require the per-launch secret: a workspace's roots and the answers to agents' requests; a queued job gives a workspace its first root only with it
- Related: [ADR 0342](0342-only-the-person-changes-the-dispatchers-instructions-and-dispatched-sessions-change-no-skill.md) (skills agents may not change), [ADR 0343](0343-only-the-person-clears-a-question-that-waits-for-them-or-takes-user-off-a-task.md) (Questions and `user` on the Board), [ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md) (a page without the secret only reads), [ADR 0143](0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md) (approved guidelines reach every session)

## Context

[ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) put a per-launch secret on the dashboard writes it named, and left the rest open: "extending the list is a new decision".
The rest includes writes that act for the person as much as those did, and that no MCP tool gives an agent:

- The Board's API writes every change as the person (the `user` actor): moving a Task to Done, which Land takes as approval to merge, answering any Question, removing `user`, deleting a Task, the workspace's autonomy.
  Agents change the Board through `task_edit`, as themselves.
- `POST /api/core` and Organize's decisions make approved guidelines, which every session receives in Imprint's handshake ([ADR 0143](0143-agents-receive-generalised-guidelines-core-memories-are-kept-as-records.md)).
  An agent's `store` keeps only records.
- `/api/skills` forks a built-in, `imprint-dispatch` included, which [ADR 0342](0342-only-the-person-changes-the-dispatchers-instructions-and-dispatched-sessions-change-no-skill.md) keeps from agents.
- `/api/sync` starts pairing sessions, approves a device, imports a bundle and changes a paired device's settings, such as letting it answer this device's agents.
- `/api/config` and `/api/settings/simple` change any setting, the Dispatcher's deploy branches and the tagger's provider among them; `/api/update` installs a release.

The audit of 2026-12-05 (T-32wn6) showed a loopback request with no Origin and no secret reaching each of them on dev at 088a054b.

## Decision

These writes also require the secret, matched by method and path in [`dashboard_auth.py`](../../imprint/dashboard_auth.py):

- every `POST`, `PUT`, `PATCH` and `DELETE` under `/api/tasks`, which takes in [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)'s Dispatcher switch, run stop and Ready for pickup;
- `POST /api/core`, `PATCH /api/core/{id}`, `POST /api/core/{id}/resolve`, and `POST /api/organize/(decide|undo|reopen)`;
- `POST /api/skills`, `PATCH /api/skills/{id}`, `POST /api/skills/{id}/(fork|reset)` and `POST /api/skills/adopt`;
- `POST /api/sync/(serve|receive|approve|cancel|import|import/upload|export)` and `POST /api/sync/peers/{id}`;
- `PUT` and `DELETE /api/config/{key}` for every key outside `desktop.*`, and `PUT /api/settings/simple/{item}`;
- `POST /api/update`;
- `POST /api/agents/{session}/messages`, the person's message to a running session on this device ([ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md));
- `POST /api/commands/{command}` when the queued command acts for the person: any `config` command but `get` and the listing, any `sync` command but `export`, the dialogs' `wipe`, `migrate`, `workspace` and `wsl`, and `connect` and `disconnect`. A queued job runs in the dashboard's environment, so these would otherwise get around the routes above and the refusals inside Dispatched sessions;
- `POST /api/jobs/{id}/retry` when the past job it queues again is such a command.

The dashboard's sync page now sends the secret too, and says the page can only read when a request was refused for want of it, as other pages do ([ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md)).

Reads stay open, and so do writes that act for nobody or that an agent already makes through MCP: the jobs the CLI queues itself on `/api/commands` when the lock is busy (ingest, refresh, learn, retag and the like, which carry no secret), `/api/skills/apply` (writes what the registry holds), `/api/restart` (the Go CLI's restart of the dashboard server), ingest, purge and workspaces, chat, voice, recordings and the browser extension's routes.

A dashboard in a container has no launcher to hand a browser the secret, so it prints the address that carries it when it starts; `IMPRINT_DASHBOARD_SECRET` in its environment sets the secret instead ([Docker](../docker.md)).
The desktop app hands it to its Echo window as well as the dashboard and Agents windows: Echo's Companion settings are the person's writes.

## Rejected alternatives

- **A secret on every dashboard route.**
  [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) rejected it, and its reasons hold: the CLI's queue calls, the extension and every read would need it.
- **Guard `desktop.*` settings too.**
  The desktop app writes `desktop.floating_orb` from its tray's Floating button over HTTP from its main process, which keeps the secret out of HTTP ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)).
  These keys only change how the desktop app shows itself.
- **Guard only the Board actions that change who may act (answer, assign, unblock, move to Done).**
  Every Board write through the API is the person's, so a list of actions would leave the next one open; agents have `task_edit` for their own.

## Consequences

- A page opened without the secret reads the Board, core memories, skills, sync and settings but changes none of them until it is reopened through the desktop app or `imprint ui open`.
- A local process that only speaks HTTP and lacks the secret can no longer move Tasks as the person, plant a guideline, fork a built-in, pair a device or change settings.
  [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)'s limits still apply: a process that can read the launcher's memory or environment, or write the data folder, is not stopped.
- A script that called these routes without the secret now gets `403`; none ships with Imprint.

## Invalidation conditions

- If the desktop app's main process gains a way to send the secret without putting it at risk, then `desktop.*` settings join the list.
- If another route comes to act for the person (a new write on the person's behalf), then it is added to this list rather than left open.
- If remote dashboard access becomes supported, then [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)'s condition applies: this secret is not remote authentication.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_dashboard_auth.py` checks the route list (`test_what_else_acts_for_the_person`) and that requests without the secret to move a Task, unassign `user`, add a core memory, start a receive, change a paired device and set `dispatch.deploy_branches` are refused while the Task stays as it was.
- The 47 test modules that call the dashboard API (839 tests) pass with this change. One exception: 12 errors in `tests/test_browser_capture.py` that occur only when it runs after the others, and that also occur on 088a054b without this change. They come from waking the queue's closed event loop, and are fixed separately.
- The dashboard's whole Playwright suite (`imprint/ui/tests`, 486 tests) passes. That includes the sync page's two new tests: it sends the secret, and a refused request says the page can only read. TypeScript and ESLint report no errors.

- A review of the branch found that queued commands, the person's message to a session, Echo's settings and a container's dashboard were left out. `test_queued_commands_that_act_for_the_person_need_the_secret` sends `config set`, `config reset`, `sync forget`, `sync import`, a bare `sync`, `wipe`, `workspace delete`, `migrate`, `wsl remove` and `disconnect` without the secret and gets 403 with nothing queued. Reading or listing settings, an export and the CLI's own jobs are queued. A second review found that queueing a past job again went around the same rule: `test_a_past_job_that_acted_for_the_person_is_queued_again_only_with_the_secret` fails without its check and passes with it. `tests/test_commands_catalog.py` and `tests/test_agent_messages.py` now send the secret where they act as the dashboard, and the catalog test also sees the dialogs' commands refused without it. `test_a_container_prints_the_address_that_carries_the_secret` covers the container's address, and `ui-electron/main.test.js` covers Echo's.

Not verified: the desktop app's tray and the sync page in a running dashboard, and a container started from the published image.
