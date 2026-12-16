---
title: ADR 0474 — The dashboard distinguishes Done Tasks from a landed Feature
description: The Features tab keeps pending publications visible and shows each repository’s position from the same evidence Land uses.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: The Features tab, Feature details and landing controls on this device
- Related: [ADR 0242](0242-a-features-status-follows-its-tasks.md) (computed status), [ADR 0453](0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md) (branch mode), [ADR 0467](0467-features-land-one-at-a-time-on-the-tested-tree.md) (queue), [ADR 0469](0469-feature-publications-are-recorded-per-repository.md) (publication), [Features](../agents/features.md)

## Context

The Board marks a Feature Done once its last active Task is Done.
At that moment the Feature can still need a combined review, automatic checks or a person to merge a pull request.
Folding it away with other finished work hides the next action.
T-ecqse asks for its queue position and for controls that explain what will happen before the person uses them.

## Decision

Keep a Feature with outstanding publication work in view.
A Done Feature with a recorded, unlanded shared branch stays available past the usual archive date.
Its Board status continues to follow its Tasks.

Use layout A from the three screenshots in A-9ztrf, selected by Alex on T-ecqse.
Show the landing queue above progress cards and stack the cards on a phone.
Report progress, the current wait and controls separately for each project.
Count the merges in the current publication using the reviewer's evidence and omit Tasks already published in a previous round.
A warning links to the other Feature and leaves eligibility unchanged.

Use Land's order and current Board evidence for queue positions.
Show **Landing now** only while this server's Dispatcher is publishing the Feature or requesting its pull request.
Keep that signal in memory on the device.
Recheck the workspace on a dashboard write and check for a first start under the Board write lock before allowing the dashboard opt-out.
Use the same exact-name confirmation and remote checks as the CLI for deleting a cancelled branch.

## Rejected alternatives

- The ordered rows in B and the list with a detail panel in C were the other layouts shown to Alex.
  Alex chose the grid with the queue above it.
- Treating the first item in line as a publication in progress would give a false signal while the base checks are pending or another device wins.
- Changing the computed Board status would change what clients and existing workflows read when all the Tasks are Done.

## Consequences

The read uses the last recorded review and checks.
Land still verifies the remote and project policy before publishing.
Short pushes may finish between dashboard refreshes.
Another device's live operation becomes visible here through its synced results.
Turning on the existing setting in either Settings view affects this device.

## Invalidation conditions

Revisit the local activity signal if Land moves to a separate process or if a shared queue owner starts reporting publication across devices.
Revisit the grouping if a Feature can have several active branches for one project at once.

## Validation

- `tests/test_tasks_api.py` checks workspace, project, authorization and opt-out after a manual start.
- `tests/test_dispatch_feature_lifecycle.py` exercises a disposable remote, queue state during a push and exact-name deletion.
- `tests/test_config_simple.py` checks both views use the same setting.
- `imprint/ui/tests/board.spec.ts` checks the queue, cards, warning links and confirmations on desktop and phone in light and dark.
