---
title: ADR 0279 — Repeated failed starts park the Task
description: Two consecutive starts that fail for the same reason hand the Task to the person. A failed start counts once per Task toward switching the device's Dispatcher off.
---

- Status: Accepted
- Date: 2026-11-30
- Amends: [ADR 0228](0228-a-dispatched-session-that-fails-to-start-ends-the-pass-and-counts-toward-switching-off.md) — failed starts can hand off a Task and are counted once per Task in the device's failure streak
- Related: [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) (Ready for pickup resets the Task's count)

## Context

On 2026-11-30, the Windows device tried to start Task T-z9c79 three times. Git refused each attempt because the Task's branch was already checked out in another worktree. The Task kept returning as a candidate and the third failure switched every Dispatcher role off. The three run records (eafa5e39a91e, 755b9c2880d7 and d58084b6eb0b) and Task T-b5fja record the incident.

## Decision

A failed start still ends the pass. On a device, two consecutive failed starts of the same Task with the same recorded reason hand it to the person. Imprint assigns the Task to them and writes one addressed comment with the reason. The assignment and the comment appear in Needs you. Unassigning yourself or marking the Task Ready for pickup lets the Dispatcher offer it again and resets the Task's start-failure count.

Within the device's existing consecutive failure count, failed starts contribute one failure per Task and workspace. A failure from a session that ran still contributes individually. At the configured limit, the Dispatcher switches off every role across the device's workspaces and leaves the existing comment.

## Rejected alternatives

- Letting each failed start count separately exhausted the device's failure budget during the worktree incident.
- Ignoring failed starts entirely would remove the device-wide stop for a broken setup that fails across Tasks.

## Consequences

One Task with an occupied worktree can wait for the person while the Dispatcher stays available for other Tasks. A broken setup can still switch the device off after failed starts on distinct Tasks. Start failures use the device's existing run records and the Board's existing hand-back events. No data migration is needed.

## Invalidation conditions

If start failures from the same unresolved problem routinely have different recorded reasons and keep a Task in rotation, revisit how start reasons are compared.

## Validation

The Python regression exercises a real occupied Git worktree on Ubuntu under WSL. It checks assignment after the second failure, one addressed comment, Needs you, later passes keeping every role enabled, and both hand-back paths. Guard tests exercise changing reasons and switch-off after failures on three distinct Tasks. Native Windows and macOS were not exercised.
