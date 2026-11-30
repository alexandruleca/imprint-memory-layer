---
title: ADR 0256 — A Question to the person carries a recommendation that is assumed once its wait is over
description: An agent that needs the person's decision blocks its Task with a Question listing the options and its recommendation; after dispatch.decision_wait_hours without an answer, a plain decision is taken as recommended and recorded as an Assumption, while questions of security, data loss, spending or access always wait.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0212](0212-agents-talk-through-comments-on-tasks.md) (agents talk through comments), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) and [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md) (the Needs-you list), [ADR 0159](0159-a-reply-can-ask-the-user-and-wait-for-the-answer.md) (a chat reply asks and goes on with its stated assumption after 30 minutes)

## Context

A Dispatched session that needs the person blocks its Task with a free-text reason, and nothing moves until the person answers. On Northrend on 2026-11-29:

- T-mefdy's session stopped with "It needs two decisions from you, so I've blocked it".
- T-gep6e and T-akmbd stopped for the person too.

Some questions only the person can answer, such as a device to run on, a client to install, or an access to grant. Others are choices the session could make, with a recommendation it already states. The owner asked for more autonomy (2026-11-29).

## Decision

**A Question.** An agent, Dispatched or not, that needs the person's decision blocks its Task with a Question. A Question has:

- its text;
- two to four options;
- the agent's recommendation, one of the options;
- a category: `decision`, `security`, `data-loss`, `spending` or `access` (something only the person has: a device, a sign-in, an install).

**Answering.** Needs you shows the Question with its options. The person taps one or writes their own. The answer unblocks the Task and reaches its next holder as a Comment.

**When nobody answers.** After `dispatch.decision_wait_hours`, default 12, a `decision` Question is answered by its recommendation. The Dispatcher offers the Task again, and that run's prompt says to go ahead with the recommendation and record it as an Assumption, in a Comment and in its Checkpoint. A Question in any other category never times out: Imprint enforces this by the category, whatever the agent wrote.

**A later answer.** When the person's answer differs from an Assumption already acted on:

- while the Task is not Done, it goes back to Ready with the answer;
- once it is Done, Imprint creates a Ready follow-up Task linked to it, "Change <assumption> to <answer>".

## Rejected alternatives

- **Blocking until the person answers, as now.** T-mefdy's two decisions held the Task, and the session's recommendations sat unused.
- **Letting the agent decide without asking.** The person would learn of decisions only after the fact, and could not answer one first.
- **A timeout for every category.** Security, data loss and spending must never be decided by default, and an access question cannot be.
- **A short wait, as a chat reply's 30 minutes (ADR 0159).** The person reads the Board a few times a day, not within minutes.

## Consequences

- Work that would have waited on a plain decision goes on after half a day, on a choice the person can still reverse.
- Reversing an Assumption that already shipped costs a follow-up Task.
- Questions carry structure that the Board, Needs you, the CLI and the MCP tools must show and accept.

## Invalidation conditions

- If the person reverses a large share of Assumptions, lengthen the wait or make `decision` Questions wait for an answer.
- If agents file choices that belong to the person as `decision` to get them assumed, the categories must be chosen by rule from the Question's content, not by the agent.

## Validation

Not implemented yet.
