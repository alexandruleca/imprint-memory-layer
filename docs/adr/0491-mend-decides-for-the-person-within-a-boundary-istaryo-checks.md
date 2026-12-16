---
title: ADR 0491 — Mend decides for the person, within a boundary Istaryo checks
description: With the person's switch on, a running mending asks for one of seven decisions on a Task that waits for the person; Istaryo makes it as Mend with its reason, or refuses what needs the person.
---

- Status: Amended
- Date: 2026-12-16
- Amends: [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) — Mend may settle a `decision` Question before its wait is over, and an `access` Question with an option that needs nothing from the person
  - [ADR 0259](0259-work-a-dispatched-session-creates-is-dispatched-for-one-generation.md) — Mend may release a Generation 2 Task, which becomes Generation 1
  - [ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md) — Mend also hands a Task back to agents, whatever gave it to the person, and its hand-back restarts the counts
  - [ADR 0299](0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md) — a mending may settle what waits for the person, not only diagnose and repair
  - [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md) — a mending's writes on a Task are no longer comments alone
  - [ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md) — decisions are a second tool beside the five repairs, logged with them
  - [ADR 0343](0343-only-the-person-clears-a-question-that-waits-for-them-or-takes-user-off-a-task.md) — Mend's decisions may answer an `access` Question and take `user` off a Task the person did not assign to themselves
- Amended by: [ADR 0494](0494-what-waits-for-the-person-wakes-mend-in-batches.md) — what waits starts a mending, which decides only on the Tasks it was given and may leave one with the person
  - [ADR 0496](0496-mend-sends-a-task-that-needs-work-to-a-work-session.md) — an eighth decision, `start_work`
  - [ADR 0497](0497-needs-you-says-why-an-entry-needs-the-person-and-lists-what-mend-settled.md) — the person changes a decision in one step, and Mend then makes it on that Task no more
- Related: [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md), [ADR 0314](0314-the-person-asks-for-a-mending-of-a-task-on-this-device.md), [ADR 0315](0315-the-person-reads-what-mend-did-in-the-mend-log-and-one-digest-a-day.md), [the Board](../tasks.md#deciding-for-you)

## Context

Needs you lists what waits for the person.
Much of it does not need them: a Question whose recommendation is plainly right, a Task the review-round limit handed over whose findings are clear, a wrong criterion, a Blocked mark whose reason is over.
Mend could only diagnose such a Task and ask for one of five repairs ([ADR 0313](0313-a-mending-asks-for-one-of-five-repairs-and-imprint-performs-it-only-when-its-own-check-holds.md)), so the person still had to act on each diagnosis.

On 2026-12-16 the person asked that Mend "supplement and replace" them in Needs you, making decisions and updating Tasks "as required to move forward", so that only what might need them waits.
They confirmed the same day that Mend may settle an `access` Question when one of its options needs nothing from them, and that security, data loss and spending stay theirs.

A mending is a language model reading text other agents wrote.
What it may never do therefore has to hold in Istaryo's code, whatever the session asks.

## Decision

**The switch.**
"Decides for you" is a setting beside the Mend role, per device and workspace, off by default.
Only the person changes it, in the Board's Dispatcher strip or with `istaryo tasks dispatch mend-decides on|off`; inside a Dispatched session the command is refused both ways, and no MCP tool reaches it.
With the Mend role off it means nothing.

**The decisions.**
A running mending asks through the MCP tool `mend_decide`, naming the Task, the decision and its reason:

| Decision | What Istaryo does |
| --- | --- |
| `settle_question` | Answers a Question an agent asked with one of its options, as an Assumption. |
| `hand_back` | Takes the person off a Task that Istaryo or an agent assigned to them, with numbered instructions for the next agent. The Dispatcher's counts of failures and returned reviews start again. |
| `correct_task` | Replaces the description, the acceptance criteria or both. |
| `correct_blockers` | Adds and removes Blockers. |
| `clear_block` | Takes off a Blocked mark that is not a Question. |
| `release_follow_up` | Makes a Generation 2 Task Generation 1, so the Dispatcher takes it and its own follow-ups wait again. |
| `settle_comments` | Takes comments to the person off their list, with a reply to their authors or as information only. |

**One write.**
Each decision is one Board write: the change, a `mend_decided` event holding the decision, its reason, the mending's run and what the change replaced, and a comment that names Mend and ends with the reason.
Every event carries `by: mend` under the `system` actor, so no reader takes it for the person.
Each request is also a Mend log entry, done or refused.

**What stays with the person.**
Istaryo refuses, inside that write:

- any Task that waits on a `security`, `data-loss` or `spending` Question, for every decision. No decision changes a Question's category;
- an `access` option that names an act or a thing of the person's, such as a sign-in, a grant, an install or a payment;
- a Question no agent asked: Istaryo's own are about settings and releases;
- a Task the person assigned to themselves;
- a Task a live session holds, Dispatched or not;
- a Blocker the person linked, a Blocked mark the person set, and a field the person edited after Mend did;
- new acceptance criteria for a Task in Review;
- a Feature, and an ended Task except for the landing Question of a Done one;
- a third decision of the same kind on one Task, counted over its whole history on every device.

Mend moves nothing to Done, merges nothing, deletes nothing, and changes no role, setting or release.
The person's later answer, edit or move stands over any decision; an answer that differs from Mend's sends the work back as it does for any Assumption.

## Rejected alternatives

- **Letting the session act through `task_edit`.** Its writes would be an ordinary agent's, the boundary would rest on the prompt, and ADR 0343 refuses them for good reason.
- **Acting as the person.** The person could no longer tell their own decisions from Mend's, and "the person assigned this to themselves" would stop meaning anything.
- **Keeping every `access` Question with the person**, as [ADR 0256](0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md) does. The person chose otherwise: agents file a choice such as "build server or your laptop" under `access` although one option needs nothing.
- **Trusting the mending's word that an `access` option needs nothing.** The category is there because the asking agent believed it does. A word list refuses the options that plainly name the person's part.
- **A count that starts again after the person acts on the Task.** Two decisions of one kind that did not free a Task show that the third would not either, and the person is looking at it by then.
- **Adding the decisions to `mend_repair`.** Repairs rest on facts Istaryo checks and need no switch; decisions rest on judgment. One tool would blur which of them the person allowed.

## Consequences

- With the switch on, a Task can return to agents without the person seeing it first. The Task's history, Mend's comment, the Mend log and the daily digest show what was decided and why.
- The word list is a backstop and not a full check. It errs toward the person, so some harmless options wait, and an option worded to hide the person's part could pass.
- The five repairs keep their own rule: they may still act on a Task the person assigned to themselves, as they change no decision of theirs.
- A paired device on an earlier release does not know an `access` Question can be assumed. It shows one Mend settled as still waiting until it updates, and other decisions as plain Board changes by Istaryo.
- Nothing starts a mending because a Needs-you entry waits. Until a later Task adds that, decisions are made in mendings a symptom or the person starts.

## Invalidation conditions

- If a mending settles a Question whose chosen option turned out to need the person, then narrow `access` to options the asking agent marked as needing nothing, or take `access` out again.
- If the person overturns more than one in five of Mend's decisions over a month, then reopen which decisions it may make.
- If the Board gains a per-Task way for the person to say "leave this to me" other than assigning themselves, then the boundary must read it too.

## Validation

- `tests/test_dispatch_decisions.py` makes each decision and tries each refusal, among them every decision on a Task with a `security`, `data-loss` or `spending` Question, on a Task the person assigned to themselves and on a Task a live session holds, the third decision of a kind, the switch off and turned off during the request, and the person's later answer and edit.
- `tests/test_dispatch_mend_asked.py` covers decisions in the Mend log and the digest.
- The dashboard's browser tests cover the switch, a settled Question in Needs you and the Mend log's entries.
- Not verified: a real mending session using the tool on a real Board. Task T-xyxbq tries it on a copy of one.
