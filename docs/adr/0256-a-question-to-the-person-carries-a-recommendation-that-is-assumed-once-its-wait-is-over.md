---
title: ADR 0256 — A Question to the person carries a recommendation that is assumed once its wait is over
description: An agent that needs the person's decision blocks its Task with a Question listing the options and its recommendation; after dispatch.decision_wait_hours without an answer, a plain decision is taken as recommended and recorded as an Assumption, while questions of security, data loss, spending or access always wait.
---

- Status: Amended
- Date: 2026-11-29
- Amended by: [ADR 0343](0343-only-the-person-clears-a-question-that-waits-for-them-or-takes-user-off-a-task.md) — only the person clears a Question in a category that always waits
  - [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — Mend may settle a `decision` Question early, and an `access` one with an option that needs nothing from the person
  - [ADR 0497](0497-needs-you-says-why-an-entry-needs-the-person-and-lists-what-mend-settled.md) — an Assumption of Mend's is corrected from the list of its decisions
- Related: [ADR 0212](0212-agents-talk-through-comments-on-tasks.md) (agents talk through comments), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) and [ADR 0248](0248-needs-you-shows-one-entry-per-task-on-its-own-tab.md) (the Needs-you list), [ADR 0159](0159-a-reply-can-ask-the-user-and-wait-for-the-answer.md) (a chat reply asks and goes on with its stated assumption after 30 minutes), [ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md) (the Shepherd never hands back a Task whose Question waits for the person)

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

It is the Blocked mark's text with the options, the recommendation and the category beside it, in the same `blocked` event, so earlier releases read it as a plain Blocked mark. `task_edit(action="block", options=[…], recommendation=…, category=…)`, `imprint tasks block --option … --recommend … --category …` and the dashboard's API ask one. A Dispatched session that ends its run waiting on a Question it asked is recorded as stopped, not failed: asking is what it should do.

**Answering.** Needs you shows the Question with its options. The person taps one or writes their own. The answer unblocks the Task and reaches its next holder as a Comment. Only the person answers (`imprint tasks answer`, `POST /api/tasks/{id}/answer`), once: their first answer stands on every device.

**When nobody answers.** After `dispatch.decision_wait_hours`, default 12, a `decision` Question is answered by its recommendation. The Dispatcher offers the Task again, and that run's prompt says to go ahead with the recommendation and record it as an Assumption, in a Comment and in its Checkpoint. A Question in any other category never times out: Imprint enforces this by the category, whatever the agent wrote. The Dispatcher of a device with the Work role on answers it, as Imprint, at the start of a pass, so a workspace nobody dispatches keeps waiting for the person. Every device applies an assumption only to an unanswered `decision` Question, whatever a paired device sends. `dispatch.decision_wait_hours` set to 0 assumes nothing.

**A later answer.** An Assumption stays on Needs you while its Task is open, so the person can still answer it. It was acted on once a session claimed the Task after it was made; an answer before that only replaces it. When the person's answer differs from an Assumption already acted on:

- while the Task is not Done, its claim ends, whatever its status, so the session that was working the assumption cannot submit that work, and In progress or in Review it goes back to Ready with the answer; a Task the person already moved to Ready or Backlog stays there (a Dispatched run stops when the person releases its claim, [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md));
- once it is Done, Imprint creates a Ready follow-up Task linked to it, "Change `<assumption>` to `<answer>`": in the same project and Feature, blocked by the Done Task, tagged `assumption`, with a criterion that the work follows the answer.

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

Implemented for T-y91sm and run on macOS (arm64):

- `tests/test_tasks_questions.py`: a Question's text, options, recommendation (by text or number) and category; two to four distinct options, a recommendation among them and a known category, or refused; a plain block unchanged; a blocked Question keeps its Task from being taken; the person's answer (an option, their own words, an option named in words) unblocks the Task and reaches the next holder's inbox as their Comment; only the person answers, once; a decision past its wait is assumed by Imprint and offered again, and not before; no other category is ever assumed, and the fold refuses an assumption of one sent as an event; a wait of 0 assumes nothing; the setting defaults to 12; a differing answer sends open work back to Ready (and ends the claim when the Task is still In progress, or held after the person moved it to Ready or Backlog, so the old holder cannot checkpoint or keep submitting), and after Done creates the linked Ready follow-up; an agreeing answer, or one before any session acted on the assumption, changes nothing else; a Question and its answer fold the same on a paired device.
- `tests/test_dispatch_comments.py`: a Dispatched session that asks a Question ends stopped, not failed, and its Task waits; a decision past its wait becomes a candidate again and the run's prompt carries the Question, the options and the Assumption with the instruction to record it; other categories are never offered again; the person's answer reaches the next run's prompt.
- `tests/test_tasks_tool.py`: `task_edit` asks a Question and says when it is assumed or that it waits; `tasks(action="get")` lists the options with the recommendation; the CLI asks and answers one.
- `tests/test_needs_you.py`: a Question is a row with its options and deadline (none for categories that wait); tapping an option or writing an answer through the API ends it; an assumed Question stays a row until the person answers it.
- `imprint/ui/tests/needs-you.spec.ts`: an entry answers its Question by option or own words, shows a security Question waiting and an assumed one, and says when an answer sends work back. The dashboard's TypeScript checks and ESLint pass.
- **Seen on real devices, 2026-12-01** (T-r86rp, T-g4kmb): Northrend's Dispatcher (Windows runtime, projects in WSL) took the recommendation of two `decision` Questions nobody answered within 12 hours: T-k3rex at 11:21 UTC ("Merge path owns ADR landing") and T-r92wy at 11:33 UTC. Each recorded an `answered` event with `assumed: true` and a comment saying so.
- **Not run:** a later different answer from the person reopening work after an Assumption.
