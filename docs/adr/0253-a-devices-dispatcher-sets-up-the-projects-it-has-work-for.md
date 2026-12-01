---
title: ADR 0253 — A device's Dispatcher sets up the projects it has work for
description: A device whose Dispatcher has a role on clones a project it has work for but no folder for, from the remote and base branch another device recorded on the Board, into a folder of Imprint's, and maps it as the project's folder.
---

- Status: Amended
- Date: 2026-11-29
- Amends: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) — its "Projects": a device clones a project it has work for but no folder for, from the source another device recorded
- Amended by:
  - [ADR 0267](0267-project-setup-adopts-a-clone-in-place-moves-anything-else-aside-and-says-what-git-said.md) — its "When it fails": what a failed clone reports, what a folder already in the clone's place becomes, and that a clone is moved into place only when complete
  - [ADR 0268](0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md) — what a device records as the branch work starts from: the project's main branch by the same rule, never a Task's branch
- Related: [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) (a project folder approved for a workspace), [ADR 0238](0238-task-branches-travel-through-the-base-branchs-remote.md) (Task branches travel through the base's remote), [ADR 0060](0060-redact-secrets-before-memories-are-stored.md) (no credential reaches what syncs)

## Context

The owner (2026-11-29): "i notice that the agents are that autonomous tasks get blocked a lot and other devices dont start reviews of tasks etc", then "other devices should pick up tasks from other devices as well and setup their projects if they dont have them".

The evidence, from Northrend's `data/dispatch.sqlite3`, its run logs and the workspace's Board on 2026-11-29:

- All 61 Dispatched runs ran on Northrend.
- Of the Board's last 1,200 events, all but six came from Northrend.
- bedrock (Review and Refine on) and Outland.local (every role on) claimed nothing.

The Dispatcher works a Task only in a project it finds a folder for on the device: the project's mapping, else the folder of a recent agent session there (`imprint/dispatch/folders.py`). A project without one is skipped with the reason (`Dispatcher._start`). The projects with work live on Northrend alone, so the other two devices never had anything they could start.

## Decision

**The project's remote on the Board.** A device whose folder for a project of the workspace's open Tasks is a git repository with a remote records, in the workspace's Board, at most hourly (in its active workspace even with no role on, and in every workspace where it has one), the project's remote URL (the remote its branch tracks, else `origin`) and its base branch (the branch checked out in that folder). The record is a Board setting, `project:<name>`, that syncs with the Board and of which the newest report wins. Only git URLs are recorded:

- `https://…` and `http://…`, without user name, password, query or fragment;
- `ssh://…` and `user@host:path`, with the user ssh logs in as (an account name such as `git`) and no password.

A local path, a `file://` URL, a URL without a host or a path, or a transport such as `ext::` is never recorded. A device checks a record another device sends by the same rules and refuses it otherwise.

**Setup.** A device's Dispatcher, for a workspace where it has a role on, sets up each project that has work for those roles and no folder on the device:

- Work: Ready or Stale Tasks;
- Review: Tasks in Review;
- Refine: Backlog Tasks without criteria.

It clones the recorded remote into `~/.imprint/projects/<project>` (the name with anything but letters, digits, dots, hyphens and underscores made a hyphen) and checks out the recorded base branch. On a Windows runtime, the clone goes into the WSL distribution that holds the device's other projects (its mapped folders and recent sessions) when they all live in one running distribution, and on Windows otherwise. `git` runs with the device's own configuration and credentials, with `GIT_TERMINAL_PROMPT=0` so it never waits for a password, and `GIT_ALLOW_PROTOCOL=https:http:ssh` so it reaches nothing else. The clone's folder is then approved as a root of that workspace and mapped as the project's folder, as `imprint workspace roots add` and `imprint workspace map` do. It is not ingested: the project's memories already arrive by sync.

Recording and setting up run every five minutes, on a thread of their own, so a clone that takes minutes never keeps the Dispatcher from watching its sessions. A project is set up only when no folder at all is known for it on the device, never in place of a mapped folder that is missing or broken.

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

- `tests/test_dispatch_setup.py`:
  - a source is recorded without user name or password, only as a git URL; local paths, `file://`, Windows paths, `ext::` and an option-like path are refused, as is an option-like branch;
  - a device records its folder's remote and branch, at most hourly, also with every role off;
  - a record a paired device sends is refused when it names a local path, and taken when it names a git URL;
  - only projects with work for the roles on and no folder are set up, per role;
  - a project is cloned from a test remote, mapped, shown on the strip as an Imprint clone, and its Ready Task is then worked to Review by a Dispatched session in the clone; a second pass keeps the clone;
  - a project without a recorded source, and a clone that fails, show why and back off;
  - `dispatch.setup_projects` false sets nothing up;
  - a Windows device whose projects all live in one running distribution sets up there, and on Windows when one project lives on Windows; the clone inside a distribution runs through `wsl.exe` with the prompts off and the protocols limited.
- **Seen on real devices, 2026-11-29 to 2026-12-01** (T-r86rp, T-g4kmb): Northrend recorded both projects' sources on the Board as git URLs with their bases (`project:imprint-memory-layer` → `dev`, `project:gdpr-web-compliance` → `main`). Outland.local then ran 89 Dispatched sessions (87 in imprint-memory-layer, 2 in gdpr-web-compliance) and bedrock 66 (25 in imprint-memory-layer, 41 in gdpr-web-compliance), each in its own `~/.imprint/worktrees/<project>`.
- **Not run:** confirming from those devices that their project folders were Imprint's clones (`~/.imprint/projects/<project>`, kept device-local) rather than earlier checkouts, and a clone inside a distribution on a Windows device.
