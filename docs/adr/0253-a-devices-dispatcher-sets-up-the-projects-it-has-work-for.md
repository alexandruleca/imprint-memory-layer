---
title: ADR 0253 — A device's Dispatcher sets up the projects it has work for
description: A device whose Dispatcher has a role on clones a project it has work for but no folder for, from the remote and base branch another device recorded on the Board, into a folder of Imprint's, and maps it as the project's folder.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the Dispatcher finds a project's folder from its mapping or a recent session, which this would amend), [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) (a project folder approved for a workspace), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) (Task branches travel through the base's remote), [ADR 0060](0060-redact-secrets-before-memories-are-stored.md) (no credential reaches what syncs)

## Context

The owner (2026-11-29): "i notice that the agents are that autonomous tasks get blocked a lot and other devices dont start reviews of tasks etc", then "other devices should pick up tasks from other devices as well and setup their projects if they dont have them".

The evidence, from Northrend's `data/dispatch.sqlite3`, its run logs and the workspace's Board on 2026-11-29:

- All 61 Dispatched runs ran on Northrend.
- Of the Board's last 1,200 events, all but six came from Northrend.
- bedrock (Review and Refine on) and Outland.local (every role on) claimed nothing.

The Dispatcher works a Task only in a project it finds a folder for on the device: the project's mapping, else the folder of a recent agent session there (`imprint/dispatch/folders.py`). A project without one is skipped with the reason (`Dispatcher._start`). The projects with work live on Northrend alone, so the other two devices never had anything they could start.

## Decision

**The project's remote on the Board.** A device whose folder for a project is a git repository with a remote records, in the workspace's Board, the project's remote URL and its base branch (the branch checked out in that folder). The record syncs with the Board's Tasks, and the newest report wins. Only git URLs are recorded: `https://…`, `ssh://…` and `user@host:path`. Any user name or password in the URL is dropped before it is recorded. A local path, a `file://` URL or a URL without a host is never recorded.

**Setup.** A device's Dispatcher, for a workspace where it has a role on, sets up each project that has work for those roles and no folder on the device:

- Work: Ready or Stale Tasks;
- Review: Tasks in Review;
- Refine: Backlog Tasks without criteria.

It clones the recorded remote into `~/.imprint/projects/<project>` and checks out the recorded base branch. On a Windows runtime, the clone goes into the WSL distribution that holds the device's other projects when they all live in one, and on Windows otherwise. `git` runs with the device's own configuration and credentials, with `GIT_TERMINAL_PROMPT=0` so it never waits for a password. The clone is then mapped as the project's folder in that workspace, as `imprint workspace map` maps one. It is not ingested: the project's memories already arrive by sync.

**Dependencies.** Imprint only clones. The Dispatched session installs what the project needs in its worktree (a virtual environment, `npm ci`), as the project's README or AGENTS.md says. The built-in `imprint-dispatch` skill tells it to.

**When it fails.** A clone that fails (no access, offline, an unknown host) is shown on the Board's Dispatcher strip with the reason. Later passes retry it, backing off up to hourly, without asking the person.

**Keeping and switching off.** Imprint never deletes a clone it made. The strip marks it as set up by Imprint. `dispatch.setup_projects`, per device, default on, switches setup off.

## Rejected alternatives

- **The person clones each project on each device.** This is the state the evidence describes: two devices with roles on that never worked a Task.
- **Sending the repository through Imprint's sync.** Sync carries snapshots of indexed files, not a repository with its history, branches and remote, which a worktree and the base's remote (ADR 0238) need.
- **Taking the remote from a Task branch's push alone.** A project needs a folder before its first Task is worked, and so before any Task branch is pushed.
- **Recording per-project setup commands on the Board** and running them after the clone. Commands from synced data would run unattended on every device, outside any client's sandbox. A Dispatched session installs dependencies inside its client's sandbox instead.
- **Cloning every project the Board names.** That takes disk space and credentials for projects no role on the device has work for.

## Consequences

- A paired device with a role on works and reviews Tasks of projects it did not have.
- Each such project takes disk space on each device that sets it up.
- A device without access to a private repository shows the failure on the strip and keeps skipping that project until the person gives it access.
- The URL comes from a paired device, which is the person's own device. Restricting it to git URLs keeps a synced record from making a device read a local path.
- `git clone` runs no hooks from the repository. Submodules are not cloned; a session that needs them initialises them in its worktree.

## Invalidation conditions

- If a workspace can be shared with another person's device, a device must not clone from a URL that device recorded without its person's approval per project.
- If a project needs setup that a client's sandbox refuses (system packages, services), its Tasks must be assigned to devices that have it set up, and setup must skip it.

## Validation

Not implemented yet.
