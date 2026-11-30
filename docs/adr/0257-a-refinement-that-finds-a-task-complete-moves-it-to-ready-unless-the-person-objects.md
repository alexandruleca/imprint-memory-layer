---
title: ADR 0257 — A Refinement that finds a Task complete moves it to Ready unless the person objects
description: A Refinement that leaves a Backlog Task with complete criteria and no open decision marks it ready to go, and Imprint moves it to Ready after dispatch.decision_wait_hours unless the person comments on it, edits it or moves it first.
---

- Status: Accepted
- Date: 2026-11-29
- Amends: [ADR 0230](0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md) (complete Refinements can move to Ready after a wait)
- Related: [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) (Questions and their wait)

## Context

A Refinement gives a Backlog Task its criteria, description, priority and tags, then leaves it in Backlog for the person to move (ADR 0230). Northrend ran 10 Refinements by 2026-11-29. Each refined Task waited in Backlog until the person moved it, even when its criteria were complete. The owner asked for more autonomy (2026-11-29).

## Decision

**Ready to go.** A Refinement that leaves a Task with complete criteria and no open decision marks it ready to go. A Refinement that finds a decision only the person can make asks a Question instead (ADR 0256), and the Task stays in Backlog.

**Moving it.** Imprint moves a Task marked ready to go to Ready once `dispatch.decision_wait_hours` (the wait of ADR 0256) has passed without an objection. Any of these, by the person, within the wait, is an objection: a Comment on the Task, an edit of it, or moving it. Imprint then leaves it to the person.

The refiner gives a final verdict after it writes its criteria. The Dispatcher records the deadline when it releases the claim, and the Board shows that deadline while the Task is ready to go. Devices with Work or Refine on apply due moves through Board events. The deadline travels with the Task so paired devices use the same wait. As with Questions, a wait of zero disables the automatic action.

## Rejected alternatives

- **Moving it to Ready at once.** The person would have no chance to stop a Task they did not mean to start.
- **Leaving it in Backlog, as now.** That is the gate the owner asked to remove.

## Consequences

- Refined Tasks reach the Dispatcher without the person moving them, half a day after they are refined.
- A Task the person ignores is started on the Refinement's word.

## Invalidation conditions

- If the person often moves Tasks that were moved this way back to Backlog, keep refined Tasks in Backlog again.

## Validation

The refinement tests exercise the verdict, a decision Question, the scheduled move, and a comment, edit or move cancelling it. The Board sync tests cover an objection that reaches the promoting device after the move. The dashboard Board test checks the displayed deadline.
