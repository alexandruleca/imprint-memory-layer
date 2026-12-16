---
title: ADR 0271 — The Shepherd hands back Tasks the review-round limit stopped, unless they need the person
description: With the Shepherd role on, a Dispatched session reads each Ready Task the review-round limit handed to the person and decides whether it needs new input from the person; when it does not, Imprint marks it Ready for pickup, at most twice per Task, and the Dispatcher's counts start again.
---

- Status: Amended
- Date: 2026-11-30
- Amends:
  - [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) — who marks a Task ready for pickup: also Imprint, on a Shepherd session's verdict, and its unassignment restarts the counts too
  - [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md) — what the review-round limit's hand-off means: with the Shepherd on, it is judged before it waits for the person
- Amended by: [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md) — the hand-back judgment moves into Review
  - [ADR 0490](0490-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — Mend also hands Tasks back, and its hand-back restarts the counts
- Related: [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) (Questions to the person, which a hand-back never clears), [ADR 0270](0270-a-shepherd-role-merges-reviewed-work-never-into-main-and-flags-the-rest.md) (the Shepherd role and its merge pass), [ADR 0230](0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md) (a read-only Dispatched session)

## Context

The owner asked that the new role also mark "tasks from ready that have returned after multiple reviews as ready for pickup if no other issues are present on them". Asked what counts as an issue, he answered: "only those that seem to need new input from a user, if the decision is logged and just stopped because of multiple review rounds it should continue". Asked whether an agent may judge that, he answered yes.

After `dispatch.review_rounds` returned reviews, guards assign the Task to the person ([ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md)). On 2026-11-30 the live Board had several such Tasks (T-2jctz, T-942kz, T-xrrmd, T-sw5gk) whose comments showed the findings fixed and nothing asked of the person. They waited only because the count ran out. [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) gave the person one step to hand such a Task back, and kept that step to the person.

## Decision

**Which Tasks.** With the Shepherd role on, each pass may judge one Task, after reviews and work and before refinements. A Task qualifies when:

- it is Ready and assigned to the person;
- Imprint's latest hand-off note on it is the review-round limit's;
- no Shepherd verdict came after that note;
- the Shepherd has handed it back fewer than twice;
- it asks the person no Question that is still unanswered ([ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)).

**How it is judged.** A Dispatched session with the role `shepherd` judges it, in a read-only copy of the project like a refinement ([ADR 0230](0230-the-dispatcher-refines-backlog-tasks-when-the-person-switches-refinement-on.md)). It is the one claim an agent may hold on a Task assigned to the person, and only the Dispatcher makes it. The built-in skill tells the session to read the Task, its comments, the reviews' findings, the checkpoints and the commits since. It must decide whether the Task needs new input from the person:

- a question to the person that no comment answers;
- a decision the work depends on that is not logged;
- a finding that asks the person to choose;
- a block that names something only the person can give.

The session ends its last message with one verdict line: `SHEPHERD: hand back — <why>` or `SHEPHERD: needs you — <what>`. It changes no code and moves nothing itself.

**What follows.** Imprint reads the verdict when the session ends.

- **Hand back:** Imprint marks the Task Ready for pickup as Imprint ([ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md)), with the session's reason in a note. Its unassignment is tagged as a Shepherd hand-back, so the Dispatcher's counts start again as after the person's. A Question asked while the session judged is checked again in the same write: the Task stays with the person, its Question unanswered, and Imprint comments why.
- **Needs you:** Imprint comments to the person what is needed, and the Task stays theirs.
- **No verdict, or a failed session:** nothing changes, and the Task is judged again on a later pass.

After two hand-backs a Task stays with the person.

## Rejected alternatives

- **A mechanical check only (no unanswered comment, no block).** The owner chose an agent's judgment. Whether a finding asks for a decision is in the words of the review, which a rule cannot read.
- **Let the session hand the Task back itself through an MCP tool.** Agents would then have a tool that restarts the counts that protect against runaway work. A verdict line that Imprint acts on keeps the act Imprint's, recorded and capped.
- **Hand back without a limit.** A Task that keeps failing review would cycle through four rounds after each hand-back. Two hand-backs, eight more rounds, is the bound before the person decides.
- **Judge without a claim.** Every other Dispatched session holds a claim: it keeps two devices from judging the same Task at once, and it stops a session whose claim ends. The claim's one exception, for a Task assigned to the person, is narrower than a second kind of session.

## Consequences

- Tasks stopped only by the count go back to agents without the person. The person sees the ones that really need them, each with a comment saying what.
- The Ready Task shows In progress while the Shepherd judges it, and returns to Ready.
- A wrong "hand back" costs at most four more review rounds and returns the Task to the person. A wrong "needs you" leaves it with the person, as before.

## Invalidation conditions

- If Shepherd hand-backs often return to the person after four more rounds with the same findings, then require that the findings changed since the last hand-off before a hand-back.
- If sessions often end without a verdict line, then have the session record its verdict as a structured comment instead.

## Validation

- `tests/test_dispatch_shepherd.py`:
  - only a Ready Task handed over by the review-round limit, not yet judged, is offered;
  - the Shepherd's claim on a Task assigned to the person is allowed, and other claims are refused;
  - a "hand back" verdict marks it Ready for pickup as Imprint and restarts the counts;
  - "needs you" comments to the person and keeps it theirs;
  - no verdict changes nothing;
  - after two hand-backs it stays with the person;
  - a Task asking an unanswered Question is not offered, and one asked during the judgment survives a "hand back" verdict.
- Run on Linux (WSL) with the fake client. No real model has judged a Task yet.
