---
title: ADR 0257 — A Refinement that finds a Task complete moves it to Ready unless the person objects
description: A Refinement that leaves a Backlog Task with complete criteria and no open decision marks it ready to go, and Imprint moves it to Ready after dispatch.decision_wait_hours unless the person comments on it, edits it or moves it first.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0230](0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md) (a Refinement leaves its Task in Backlog for the person, which this would amend), [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) (Questions and their wait)

## Context

A Refinement gives a Backlog Task its criteria, description, priority and tags, then leaves it in Backlog for the person to move (ADR 0230). Northrend ran 10 Refinements by 2026-11-29. Each refined Task waited in Backlog until the person moved it, even when its criteria were complete. The owner asked for more autonomy (2026-11-29).

## Decision

**Ready to go.** A Refinement that leaves a Task with complete criteria and no open decision marks it ready to go. A Refinement that finds a decision only the person can make asks a Question instead (ADR 0256), and the Task stays in Backlog.

**Moving it.** Imprint moves a Task marked ready to go to Ready once `dispatch.decision_wait_hours` (the wait of ADR 0256) has passed without an objection. Any of these, by the person, within the wait, is an objection: a Comment on the Task, an edit of it, or moving it. Imprint then leaves it to the person.

## Rejected alternatives

- **Moving it to Ready at once.** The person would have no chance to stop a Task they did not mean to start.
- **Leaving it in Backlog, as now.** That is the gate the owner asked to remove.

## Consequences

- Refined Tasks reach the Dispatcher without the person moving them, half a day after they are refined.
- A Task the person ignores is started on the Refinement's word.

## Invalidation conditions

- If the person often moves Tasks that were moved this way back to Backlog, keep refined Tasks in Backlog again.

## Validation

Not implemented yet.
