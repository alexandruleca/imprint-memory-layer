---
title: ADR 0378 — An agent's use_workspace for an unapproved folder waits for the person
description: The use_workspace MCP tool approves no new root and writes no project file itself; it records a device-local request that the person approves or declines on Needs you, or settles by running imprint workspace use in the folder, while a folder already approved for that workspace still switches at once; the dashboard API's root changes and a queued job's first root of a workspace need the person's dashboard too.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) — `use_workspace` in a project no longer approves a new root or writes the project file on the agent's call
  - [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) — the list of routes that require the per-launch secret: a workspace's roots and the answers to agents' requests; a queued job gives a workspace its first root only with it
- Related: [ADR 0015](0015-workspace-roots-and-source-purge.md), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md), [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md), [ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md), [ADR 0158](0158-reminders-timers-and-scheduled-jobs-fire-from-the-api-process.md), [workspaces](../workspaces.md)

## Context

[ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) rests on "the file proposes; this device decides": a project's `.imprint/workspace.json` counts only inside a root this device approved.
Its `use_workspace` MCP tool, however, acted on the agent's word that the user had chosen.
In a project, `server.use_workspace` called `workspace_policy.use_workspace`, which created the workspace, approved the project folder as a root of it, wrote the project file and re-pinned the session, with nothing from the person in between.
The approval that decides which workspace a project's sessions, hooks, ingestion and learning use was therefore made by whichever agent called the tool.

Task T-qdmt4 asked that an agent's call stop being this device's decision: a new root requested through the tool waits until the person confirms it, while the person's own paths (`imprint workspace use`, the dashboard) keep approving at once.
The owner set the design in the Task: switching to a mapping already approved stays immediate, creating a workspace without a project folder stays immediate, the person confirms on the dashboard's Needs you list or with the CLI, requests are stored on this device only, and no MCP elicitation is built.

A review of the first implementation found two other ways a root could be approved without the person, both on the loopback dashboard API that [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) guards.
[ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) had left the workspace routes open because agents already made those changes through MCP, which this record ends: `POST /api/workspace/roots` added a root without the secret.
And [ADR 0015](0015-workspace-roots-and-source-purge.md) lets a workspace's first ingest bind its folder as the first root: a queued ingest or refresh into a workspace with no roots, such as one created while a request waits, bound one when it ran.

## Decision

**What the tool still does at once.**
Without a project folder, `use_workspace` creates the workspace if new and switches nothing, as before.
In a project folder that a root of the named workspace already contains, it writes the project file and switches the session, as before: that approval was already made on this device.
Other workspaces' roots that overlap a folder not yet approved for it still need `allow_overlap` after the user confirms the sharing ([ADR 0015](0015-workspace-roots-and-source-purge.md)).
A folder already approved for the workspace needs no second confirmation: the sharing was confirmed when the later of the overlapping roots was approved, so the agent's next call after **Approve and share** switches as its reply said, and so does `imprint workspace use`.

**What waits for the person.**
Any other project folder would need a new root.
The tool then creates the workspace if new, which approves nothing and lets the session pass `workspace=<name>` per call, and records a request: the folder and workspace, the asking session (`tasks_tool.session()`) and client, and the time of the latest ask.
It adds no root and writes no file.
Its reply tells the agent that this device has not approved the folder for that workspace, that the person was asked on Needs you and can also run `imprint workspace use <name>` in the folder, that the session keeps its workspace meanwhile and may pass `workspace=<name>` per call, and to call `use_workspace` again once approved.

**Where requests live.**
In the `use_requests` table of `data/workspace-policy.sqlite3`, beside the roots they would add, keyed by folder and workspace, so a repeated ask is one request.
They are never synced: a request names a folder on this device, and roots are this device's trust record.
Deleting a workspace deletes its requests.

**How the person answers.**
Needs you lists each request as a `workspace` row, device-wide whatever workspace is on show, with the folder, the workspace, who asked and the other workspaces the folder would be shared with; it counts on the orb and tray like any entry.
Approve runs `workspace_policy.use_workspace`, the code the CLI's `imprint workspace use` runs, so the result is the same root and file; when the row shows sharing, the button reads **Approve and share** and confirms it.
It approves the folder the row showed or nothing: when the stored path now resolves to another folder, for example after a link took its name, it refuses and asks for the request to be declined and asked again.
Decline, or dismissing the row, forgets the request and changes nothing.
The routes, `POST /api/workspace/requests/{id}/approve` and `/decline`, act for the person and require the per-launch dashboard secret ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)).
`workspace_policy.use_workspace` settles the request for its folder and workspace in the same transaction, so the CLI in the folder ends it too, and a read leaves out any request whose folder a root of its workspace now contains, however that root was approved.

**The dashboard API's root changes are the person's.**
`POST /api/workspace/roots`, which adds, removes and restores, requires the dashboard secret like the request routes; the dashboard already sends it.

**A workspace's first root comes from the person.**
A queued ingest or refresh, through `POST /api/commands/{command}` or a retry, binds a workspace's first root only when the request carries the dashboard secret, as the dashboard's own ingest does.
Without it, a job that names its folder (`dir`) gets `root_not_approved` (409), as a folder outside the roots does, and one that passes only command-line arguments gets `first_root_not_confirmed` (403).
The CLI queues through that route without the secret when the queue is busy; refused, it waits for the queue lock and runs in the terminal, where the first ingest binds the root as before.
A scheduled ingest or refresh into a workspace without roots is refused when it is created ([ADR 0158](0158-reminders-timers-and-scheduled-jobs-fire-from-the-api-process.md)), and when it fires should the roots be gone.

**The CLI is the person's path.**
`imprint workspace use`, `imprint workspace roots add` and `imprint ingest` approve at once, and nothing stops a local agent that can run shell commands from running them, as with every other CLI command.
This record keeps an agent's MCP tool and the dashboard API, without the person's secret, from approving a root; it does not guard the terminal.

**The error for an unknown workspace** no longer lists this device's other workspaces; it says that `imprint workspace` lists them and that `use_workspace` creates a new one once the user chooses it.

## Rejected alternatives

- **MCP elicitation, asking the person through the agent's client.** The owner decided against building it for this Task; it was not evaluated.
- **Synced requests.** A request names a path on the device where the agent runs, and approving a root is that device's decision ([ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md)); another device's person could approve nothing there.
- **Dismissing a request as other rows are dismissed, with a read mark until it is asked again.** The request would stay pending and hidden while the agent was told the person had been asked; declining keeps one state, and a new ask makes a new request.
- **Leaving the workspace uncreated until approval.** Per-call `workspace=<name>` needs the workspace to exist, and creating one approves nothing, as the tool's path without a project folder already shows.
  A workspace without roots also exists before any first ingest, so the first-root rule below is needed either way.
- **Making every first root need approval, the dashboard's ingest included.** The dashboard's first ingest into a new workspace would ask one more question, for a job the person already started there; the secret already tells the person's dashboard apart.
- **Requiring the secret for every queued ingest and refresh.** The CLI's queued jobs carry no secret and would always wait in the terminal, though only a first root needs the person.

## Consequences

- An agent cannot approve a new root or write a project file through `use_workspace`; the person approves it on Needs you or with the CLI.
- When the user picks a new workspace for a project, they approve once more on the dashboard, or run the CLI, and the agent calls `use_workspace` again to switch its running session; nothing tells the session when the person approves.
- A request stays until it is approved, declined, settled by an approval of its folder, or deleted with its workspace; there is no expiry.
- Needs you reads requests without the policy database's write lock, which ingestion holds during its final writes.
- The person's own paths keep approving at once: the CLI ([ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md)) and the dashboard's roots, ingest and workspace dialogs ([ADR 0015](0015-workspace-roots-and-source-purge.md)).
  A browser tab without the secret can no longer change roots, as it cannot make the other person-acting writes ([ADR 0330](0330-desktop-reload-restores-person-acting-browser-tabs-stay-read-only.md)).
- `imprint ingest` or `imprint refresh` into a workspace without roots, while another job holds the queue, waits in the terminal instead of queueing.
- A scheduled ingest needs a workspace that already has an approved root.
- `POST /api/workspace/create` and `/switch` stay open: they approve no root and write no project file.
- The tool's replies changed wording, and its error for an unknown workspace names no other workspace.

## Invalidation conditions

- If clients give a server a way to ask the person that the agent cannot answer in their place, offer it beside Needs you so the person can approve where they work.
- If requests are left unanswered for long (for example, requests older than a week on a device), add an expiry or a reminder.
- If approved roots ever sync between devices, revisit keeping requests on one device.
- If agents are seen failing to switch after an approval because they never call again, tell the session through the notices registry ([ADR 0240](0240-the-persons-comments-reach-a-working-agent-after-its-next-tool-call.md)).

## Validation

- Python, Linux (WSL): `tests/test_workspace_directories.py` covers the regression (`test_an_agent_cannot_approve_a_folder_until_the_person_confirms`, which fails on the code before this record: the root was approved), one request per folder and workspace with its session, the workspace created for per-call use, approval running the CLI's code and ending the request, the CLI in the folder settling it, a request leaving the list once its folder is approved another way or its workspace is deleted, declining, an approved folder switching at once, sharing confirmed with the approval, and the unknown-workspace error.
  `tests/test_needs_you.py` covers the `workspace` row, the orb count, approving and declining through the API, dismissing as declining, and sharing confirmed only by `allow_overlap: true`.
  `tests/test_dashboard_auth.py` covers the routes requiring the dashboard secret, an agent's request to approve, decline or add the folder as a root without it changing nothing (sharing confirmed or not), and the dashboard adding the root with it.
  `tests/test_enqueue_root_approval.py` (`test_a_workspace_takes_its_first_root_only_from_the_person`) covers a queued ingest naming its folder or passing arguments, and a retry, refused without the secret, and the dashboard's accepted; `tests/test_schedule.py` covers a scheduled ingest into a workspace without roots.
  `tests/test_workspace_directories.py` also covers approval refusing a folder whose path a link took over, and the agent's call after **Approve and share** switching without `allow_overlap`.
- Dashboard: TypeScript, ESLint, a production build and Playwright (`tests/needs-you-workspace.spec.ts`: Approve, Approve and share with Decline at 1280 and 390 pixels), with the existing Needs-you specs.
- Not verified: native Windows and macOS, the desktop app's windows, the WSL bridge with a Windows runtime, and real clients calling the tool.
