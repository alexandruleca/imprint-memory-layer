---
title: ADR 0343 — Only the person clears a Question that waits for them or takes user off a Task
description: An agent's unblock or new Blocked mark is refused while the Task asks a security, data-loss, spending or access Question, and an agent cannot remove user from a Task's assignees, so neither path hands the person's decision to next or the Dispatcher.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) — a Question in a category that always waits is cleared only by the person, not by any agent's unblock or new Blocked mark
- Amended by: [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — Mend may answer an `access` Question and take `user` off a Task the person did not assign to themselves
- Related: [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) (Ready for pickup unassigns the person), [ADR 0209](0209-a-tasks-history-is-a-log-of-events-that-devices-merge-by-union.md) (events and their actors), [docs/tasks.md](../tasks.md)

## Context

[ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) lets a `decision` Question be assumed after its wait, while `security`, `data-loss`, `spending` and `access` Questions "always wait" for the person.
Only Imprint's assumption honoured that.
Any agent could call `task_edit(action="unblock")`, or block the Task again with a plain reason, which replaced the Question's mark.
Either way the Task stopped being Blocked, and `next` and the Dispatcher offered it again without the person's answer.

A Task assigned to `user` belongs to the person ([imprint-tasks](../../imprint/builtin_skills/imprint-tasks/SKILL.md)), and Ready for pickup is the person's way to hand it back ([ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md)).
Any agent could also call `task_edit(action="assign", remove=["user"])`, with the same effect.

The audit of 2026-12-05 (T-32wn6) reproduced both on dev at 088a054b, with an agent other than the one that asked.

## Decision

- While a Task's Blocked mark asks an unanswered Question whose category is not `decision`, an agent's `unblock` and an agent's new `block` (plain or another Question) are refused.
  The person's answer clears the mark, as before, and so does the person's own unblock on the Board, the dashboard or the CLI.
  Imprint's own changes (the `system` actor) are not refused.
- An agent's `assign` that removes `user` is refused, whatever else it adds.
  The person removes it, or uses Ready for pickup.
- An agent still unblocks a `decision` Question, a plain Blocked mark and a Question that is answered.

The check runs where the change is written, in [`tasks/changes.py`](../../imprint/tasks/changes.py), so the MCP tool and every other agent path share it.

## Rejected alternatives

- **Enforce it in the projection, so events from any device are ignored.**
  Every device would replay its history under the new rule, and a Task an agent had unblocked before this release would turn Blocked again on upgrade, differently on devices that have not upgraded.
  [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)'s projection rule for assumptions was there from the start, so it never changed a history.
- **Refuse an agent's unblock of every Question, `decision` included.**
  A `decision` is one the agent could have made itself, and Imprint assumes its recommendation after the wait anyway.

## Consequences

- An agent that asked a person-only Question by mistake comments to `user` to withdraw it, instead of unblocking it.
- A device on an earlier release still writes such an unblock or unassignment, and its events reach this device by sync and count here.
  The rule protects the person from agents on devices that run this release.
- The CLI acts as the person.
  A Dispatched session's shell can still run `imprint tasks unblock`; refusing the person's commands inside a Dispatched session is a separate decision.

## Invalidation conditions

- If every paired device runs a release with this rule for long enough that no old history matters, then enforcing it in the projection is reopened.
- If a new Question category is added, then it is decided whether it waits for the person, and this rule follows that.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_tasks_questions.py`'s `PersonOnlyTests` fail on 088a054b (an agent unblocked each of the four categories and removed `user`) and pass with this change.
- The Board's and the Dispatcher's 46 test modules (`tests/test_tasks*.py`, `tests/test_dispatch*.py`, 1,104 tests) pass with it.
