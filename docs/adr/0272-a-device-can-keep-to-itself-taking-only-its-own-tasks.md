---
title: ADR 0272 — A device can keep to itself, taking only its own Tasks
description: A per-device, per-workspace switch, synced to paired devices, under which the device's Dispatcher and its agents' unasked takes consider only Tasks made on that device, and paired devices leave that device's Tasks alone; an agent the person asks can still take any Task.
---

- Status: Accepted
- Date: 2026-11-30
- Amends: [ADR 0211](0211-agents-take-ready-and-stale-tasks-unasked-within-their-project.md) — what an agent may take unasked: not a Task kept to another device
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the Dispatcher), [ADR 0237](0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) (roles per device), [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (settings merge newest)

## Context

On 2026-11-30 the owner asked for "a toggle that disables picking up stuff from other devices and marking your stuff as unpickable by other devices, just in case you want to work on a device unpolluted by others."

A workspace's Board is shared by every paired device ([ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md)). Each device's Dispatcher takes reviews, Ready and Stale Tasks, refinements and deploys of every project it has (or can set up) a folder for. Agents take standalone Tasks unasked in their project ([ADR 0211](0211-agents-take-ready-and-stale-tasks-unasked-within-their-project.md)). The only per-device limit was an assignee `@device` or `client@device` on one Task at a time.

## Decision

**Keep to this device** is a switch per device and workspace, off by default. The person switches it on the Board's Dispatcher strip or with `imprint tasks dispatch keep on|off`. No MCP tool switches it, and the command line refuses it inside a Dispatched session. It is stored as the synced Board setting `keep:<device id>` (`on` or `off`, newest wins), so paired devices know it.

A Task belongs to the device its creation was recorded on (`created_by.device`). A device leaves a Task alone, unasked, when either:

- it keeps to itself and the Task was made on another device;
- the Task was made on another device that keeps to itself.

That holds for every Dispatcher role (work, review, refine, deploy and the Shepherd's merges and hand-backs) and for an agent's unasked `tasks(action="next")`. An agent the person asks can still claim any Task.

## Rejected alternatives

- **Assign each new Task to `@device` while the switch is on.** It changes the Tasks themselves, outlasts the switch, and would need undoing on each Task. The setting changes nothing on the Board and is undone by switching it off.
- **Keep it in the device's `dispatching:` announcement.** That announcement exists only while a Dispatcher role is on. A device with every role off still has agents taking work unasked, and the person may want them kept apart too.
- **Refuse claims outright, asked or not.** The person asked that devices not pick each other's work up. A deliberate request to an agent is the person's own choice and stays possible.

## Consequences

- A device can run experiments, or the person's private work, without paired Dispatchers reviewing or taking it, and without picking up theirs.
- A paired device on an earlier release skips the `keep:` setting (it is not among the settings it takes) and keeps taking that device's Tasks until it updates.
- Tasks made before the switch was turned on are judged by where they were made, like any others.

## Invalidation conditions

- If people want a set of devices to share work among themselves while keeping others out, then replace the one-device switch with named device groups.
- If a Task's creating device turns out to be the wrong owner (a Task made on a laptop for a server to work on), then let the person move a Task to a device explicitly.

## Validation

- `tests/test_tasks_keep.py`:
  - off by default, every device takes every Task;
  - a keeping device takes only its own Tasks, in `takeable` and the Dispatcher's work candidates;
  - a paired device's synced `keep:` setting keeps its Tasks out of `takeable` and reviews here;
  - a malformed setting from a peer is skipped;
  - an asked agent can still claim one;
  - the dispatch API and the command line switch it, and the command line refuses inside a Dispatched session.
- Run on Linux (WSL).
