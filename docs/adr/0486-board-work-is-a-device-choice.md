---
title: ADR 0486 — Board work is a device choice
description: A local Forge switch pauses this device across workspaces while Board data continues to sync.
---

- Status: Accepted
- Date: 2026-12-16
- Related: [ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md), [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md), [ADR 0438](0438-tasks-carry-a-platform-that-next-and-the-dispatcher-honour.md), [Tasks](../tasks.md)

## Context

A person wants to keep working with agents on one computer while other computers work through the Board.
Changing autonomy only affects which Tasks an agent may take unasked.
The MCP tools, notices and Dispatcher would still be present.

## Decision

Use the installation setting `tasks.enabled`, on by default and local to this device, including clients served through Windows in WSL.
It covers all workspaces.
Both Settings views put the switch under Forge.
The CLI sets the same value.

Off hides the two Board tools from both MCP profiles, rejects calls through old tool lists and notifies connected clients when the list changes.
Filter the two Board skills when preparing managed folders, leaving the registry and its synced built-in markers alone.
Withdraw pending Board notices, stop producing them and keep other messages and permission requests available.
Leave Agents Live, History, hosted sessions and other Skills available.
Hide Board, Features, Mend, dispatcher controls and Task entries in Needs you.

Stop Dispatched sessions through the normal Stop path so committed work is pushed and claims are released.
Keep role preferences and suspend new starts.
Let interactive claims expire without releasing or deleting them.
Board data continues to sync in both directions.

A device publishes an optional `board: false` in its existing platform announcement.
Peers display this as read-only status, exclude paused Dispatchers and explain when every match for a Task's platform is off.
An absent field means available for older announcements.
No incoming announcement configures local participation.

## Rejected alternatives

- A per-workspace switch synced to all devices would also stop the computers that should keep working.
- Disabling built-in skills in the registry would send the disable markers to those computers.
- Pausing sync would leave this device with an outdated Board on return.

## Consequences

The switch controls participation and presentation.
It does not revoke access to the local Board database or prevent explicit CLI reads.
Older peers can ignore the availability hint.
Stopped WSL distributions reconcile managed files when they run again.
A client that ignores tool-list notifications may need to reconnect to redraw its tools.

## Invalidation conditions

Revisit the device boundary if clients in WSL get independent installations or if workspaces need independently administered access control.

## Validation

Device tests cover local configuration, stale leases, sync, notices, read-only peer status and platform matching.
The MCP contract test changes the list both ways during one connection and calls a hidden name.
Managed-folder tests use temporary local and WSL profiles.
Dispatcher tests stop a worker after a commit and check the remote branch and released claim.
The dashboard tests switch participation in both modes and open a saved Board link.
