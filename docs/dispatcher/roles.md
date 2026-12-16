---
title: Dispatcher roles
---

A device's **Dispatcher** does what you switch on for a workspace, role by role, each off by default ([ADR 0291](../adr/0291-work-review-land-are-the-dispatchers-flow.md)): **Refine**, **Work**, **Review**, **Land** and **Mend**, so one device can review and land while another works.
With them on, that device starts agent sessions for Tasks itself, with nobody at the keyboard: with Review on it reviews Tasks in Review first, in a different client from the one that did the work where it can (a passing review moves the Task to Done and tells you its branch is ready to merge; a failing one sends it back to Ready with its findings; either decision still counts when another session claims or moves the Task before the run is recorded ([ADR 0304](../adr/0304-a-review-run-that-returned-or-passed-finishes-even-when-the-task-moved-on.md)),
including when the branch cannot land alone — stacked on another Task's unlanded commits, unable to take in its base cleanly, or an interactive worker's checkpoint still unpushed — and the review prompt carries those Landability facts when Istaryo already knows them, and, when the base already holds the Task's work (landed by hand before the review), names the merge that landed it or the Task's own commits for the review to judge instead of an empty diff;
after `dispatch.review_rounds` (four by default), counted across your paired devices, or sooner when a review finds an earlier finding still unfixed, you get the Task; a session that failed because its client was not signed in, or crashed before it took the claim over, does not count toward that,
and a client that is not signed in waits until it is ([ADR 0255](../adr/0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md))), then, with Work on, takes over Stale Tasks and works Ready ones, by the same rules as taking work unasked — and when a project has `dispatch.unlanded_limit` (5 by default; `0` never) or more Done Tasks that have not landed, starts no new Ready Task there until the count drops, while Review, Land, landing rework (a Task sent back after Done) and other projects keep running, and the strip,
`istaryo tasks dispatch status` and Needs you say `Work paused in <project>: N reviewed Tasks wait to land` ([ADR 0289](../adr/0289-work-starts-no-new-task-in-a-project-while-its-reviewed-tasks-wait-to-land.md)) — each in a worktree of its own outside the project, on a branch made from the project's main branch: the branch checked out in its folder when that is `dev`, `develop`, `main`, `master` or `trunk`, else the base the Board records for the project, the remote's default branch or the first of those the repository has,
never another Task's branch ([ADR 0268](../adr/0268-new-task-branches-start-from-the-projects-main-branch-never-a-tasks-own.md)), at that branch's tip on its remote, fetched then, not your checkout's possibly older commit (more below).

See [branches, base merges and worktrees](worktrees.md) for how a session starts from its base.

With Mend on, a due symptom starts a [mending](../tasks.md#mending) before other Dispatched session starts in the pass, except right after a mending whose claim did not reach a paired device ([ADR 0452](../adr/0452-after-a-claim-hold-the-other-kinds-of-start-go-first.md)).
With **Decides for you** on as well, a mending may settle what waits for you but does not need you ([Deciding for you](../tasks.md#deciding-for-you), [ADR 0491](../adr/0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md)), and what has waited a while starts one, after the due symptoms ([ADR 0494](../adr/0494-what-waits-for-the-person-wakes-mend-in-batches.md)).
Needs you lists each decision, and you can change it there ([ADR 0497](../adr/0497-needs-you-says-why-an-entry-needs-the-person-and-lists-what-mend-settled.md)).
A mending never changes a repository itself.
A Task that needs work it sends to a Work session, which the device that ran the mending starts even while its Work role is off; no other Task is worked there ([ADR 0496](../adr/0496-mend-sends-a-task-that-needs-work-to-a-work-session.md)).
When `dispatch.failure_limit` sessions fail in a row, those sessions stop too, until you switch Mend or another role off and on.

## Features and follow-ups

It works a Feature's Tasks only while you let it: switch **Let the Dispatcher work it** on for that Feature on the Features tab, or run `istaryo tasks dispatch feature T-… on`, and every device with Work on takes the Feature's Tasks in order as their Blockers finish and land, and with Review on reviews them; agents in your own sessions still take a Feature's Tasks only when you ask ([ADR 0258](../adr/0258-the-person-lets-the-dispatcher-work-a-feature.md)).
Follow-up work is dispatched for one step: a Task a Dispatched session creates in Ready (or takes out of Backlog) while working on one of your Tasks is a follow-up, Generation 1, and the Dispatcher works it; what a session working on a follow-up creates or moves is Generation 2 and waits until you move or edit it, listed under Needs you, or until Mend releases it when you let it decide.
A review sending a Task back, or a refinement leaving it in Backlog, changes nothing, and a Task's view shows its Generation when it is not 0 ([ADR 0259](../adr/0259-work-a-dispatched-session-creates-is-dispatched-for-one-generation.md)).

## Review hand-backs

A hand-back review uses the verdict `REVIEW: hand back` to return a Task to agents.

Review can also start a read-only agent for each Ready Task the review-round limit gave you that asks you no unanswered Question, which decides whether it needs new input from you; when it does not, Istaryo marks it Ready for pickup and the rounds count from zero, at most twice per Task, and when it does, you get a comment saying what ([ADR 0271](../adr/0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md)).

## Role controls

Only you switch roles on: agents get no tool for it, and the command line refuses to switch it on or start a session from inside a Dispatched session (the dashboard's local API, like the rest of the dashboard, answers any program on the computer).
**Decides for you**, the switch beside Mend, is yours alone in the same way.
Paired devices show each device's roles on the Board.
The roles, the limits and the clients are described on the dashboard's Board and in the configuration ([ADRs 0220-0230](../adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md), [0234](../adr/0234-the-dispatcher-counts-review-rounds-and-failures-across-paired-devices.md), [0237](../adr/0237-a-devices-dispatcher-does-only-the-roles-the-person-switches-on.md) and [0247](../adr/0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)).
