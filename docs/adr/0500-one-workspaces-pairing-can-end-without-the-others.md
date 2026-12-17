---
title: ADR 0500 — One workspace's pairing can end without the others
description: A pairing can end for one workspace on both devices while the device stays paired for the rest, and deleting a workspace ends its pairings.
---

- Status: Accepted
- Date: 2026-12-17
- Amends:
  - [ADR 0020](0020-explicit-pairing-and-automatic-workspace-sync.md) — revocation can cover one workspace instead of every workspace paired with the device
  - [ADR 0073](0073-remove-a-pairing-from-one-device.md) — one workspace's pairing can also be dropped from this device alone
- Related: [sync](../sync.md#automatic-sync-between-paired-devices), [workspaces](../workspaces.md#workspaces)

## Context

A pairing joins one workspace on each of two devices, but forgetting and removing act on the device: both end every workspace paired with it.
Deleting a workspace left its pairing in place, and the other device kept trying to sync it.
While the workspace of the feature-branch trial was cleaned up on 2026-12-17, the only commands that could end its pairing would also have ended the pairing of the person's main workspace (T-stetq).

The same cleanup left files behind.
Windows does not delete a file another process has open, and the dashboard keeps the facts store of each workspace it has read open, so `imprint_graph_<workspace>.sqlite3` stayed with its contents.

## Decision

A third verb, **end**, acts on one pairing.
`istaryo sync end <pair-id>` and **Stop syncing this workspace…** stop its transfers here at once and mark it `end_pending`.
When both devices next connect, each confirms the end inside the encrypted exchange and deletes only that pairing.
With `--here`, or **Drop this pairing now…** on a pairing that is ending, this device deletes its side without waiting.
When the pairing was the last one with that device, the device's trust goes with it, as a forget does.

Each device says in the exchange whether it can end one pairing.
A release that cannot sees a paused pairing: nothing syncs, its other workspaces are untouched, and the pairing ends once it is updated.

`istaryo workspace delete`, which the dashboard also runs, ends the workspace's pairings before it deletes anything.
The other device keeps its copy of the workspace.
A store that cannot be deleted is emptied at once and noted in `data/removed-workspaces.json`, and the dashboard deletes it when it next starts.
A workspace made again under that name before then keeps its files.

## Rejected alternatives

- **Make forget act on one pairing.** In ADR 0020, the code and the dashboard, forget means the device and all its workspaces. Changing that would leave a device trusted that the person meant to cut off.
- **Send an older release a forget.** It would delete every pairing with this device, which is the fault this record removes.
- **Delete the pairing only on this device when its workspace goes.** The other device would keep trying a room nobody answers, as after a removal.
- **Ask the dashboard to close the store first.** MCP servers and watchers open the same files, and any of them can be the one that blocks the delete.

## Consequences

- A workspace can stop syncing, or be deleted, without touching the others.
- An ending pairing stays listed until the other device connects, like a pending forget.
- Until the dashboard restarts, an emptied store takes a few kilobytes on Windows.
- A process that held a facts store open while it was deleted and made again now opens the new file. Before, what it stored went into the deleted one.

## Invalidation conditions

- If releases before this one can no longer connect, then drop the `ends_one` flag and its fallback.
- If a pairing comes to cover more than one workspace, then ending it needs a workspace as well as a pairing.

## Validation

Run on Linux (WSL2), unless it says otherwise:

- `tests/test_sync_pairs.py`, over a real WebSocket relay with two isolated device profiles: ending one of two pairings leaves the other syncing on both devices, the last one takes the trust with it, an older release keeps its pairings and transfers nothing, deleting a workspace ends only its pairings, and the HTTP and command-line controls ask for confirmation.
- `tests/test_workspace_removal.py`: a store that cannot be deleted holds no rows afterwards and goes at the next start, a workspace made again keeps its files, and facts go to the new file after the old one was deleted. Four deliberate breaks in that code each made a test fail.
- `imprint/ui/tests/sync.spec.ts`: ending, cancelling and dropping a pairing from its menu.

On Windows 11, with a second process holding the facts store open: the delete was refused, the store was emptied at once and its text was no longer in it, and the files went at the next start.

Not validated: an exchange with a real older release.
