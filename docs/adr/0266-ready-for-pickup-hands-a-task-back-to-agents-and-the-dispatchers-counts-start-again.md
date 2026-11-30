---
title: ADR 0266 — Ready for pickup hands a Task back to agents, and the Dispatcher's counts start again
description: One step of the person's, on the dashboard or `imprint tasks pickup`, takes them off a Task, reads its comments to them, clears its block, releases a Stale claim and moves it to Ready (a Task in Review stays there), and the Dispatcher counts failed sessions, returned reviews and deploy conflicts only from the person's last hand-back.
---

- Status: Amended
- Date: 2026-11-30
- Amends: [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md) — what counts toward handing a Task to the person: only runs that ended after the person last took themselves off it
- Amended by: [ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md) — who marks a Task ready for pickup: also Imprint, on a Shepherd session's verdict, and its unassignment restarts the counts too
- Related: [ADR 0265](0265-what-waits-for-the-person-ends-with-its-task-and-a-dismissal-holds-until-its-reason-starts-again.md) (what waits for the person), [ADR 0227](0227-dispatched-work-never-feeds-the-dispatcher-until-the-person-moves-it.md) (work dispatched sessions fed waits for the person's move), [ADR 0234](0234-the-dispatcher-counts-review-rounds-and-failures-across-paired-devices.md) (counted across paired devices), [ADR 0239](0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md) (two deploy conflicts hand a Task over), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (Needs you)

## Context

The Dispatcher hands a Task to the person by assigning them: after two failed sessions, `dispatch.review_rounds` returned reviews, or two deploy conflicts ([`guards.py`](../../imprint/dispatch/guards.py), [`deploy.py`](../../imprint/dispatch/deploy.py)). An agent that needs a decision blocks the Task and comments to the person. Once the person has answered, giving the Task back took several separate steps: unassign themselves, clear the block, read or dismiss each comment, and move it to Ready (or move it at all, for work a Dispatched session fed, [ADR 0227](0227-dispatched-work-never-feeds-the-dispatcher-until-the-person-moves-it.md)). On 2026-11-30 the owner's live Board had 25 Tasks assigned to him. He asked for "a way to simply mark a task as ready for pickup which would clear notifications towards me and mark it as ready for an agent again".

The counts never started again. `run_ends` counted every run the Task ever had. After two failures and an unassignment, the next single failure handed the Task straight back, though the hand-off comment said "Unassign yourself to let agents take it again".

## Decision

**Ready for pickup** is one step of the person's ([`pickup.py`](../../imprint/tasks/pickup.py)): on a Needs-you entry, in the Task drawer, through `POST /api/tasks/{id}/pickup` or with `imprint tasks pickup T-…`. In one write it appends the person's events:

- an unblock, when the Task is blocked;
- a release, when its claim is Stale;
- the person's unassignment, when they are assigned;
- a move to Ready. A Task in Review stays in Review, so an agent reviews it, and the move still counts as the person's move.

In the same write it marks every comment to the person on the Task read.

It is refused, with the reason:

- for a Feature, whose status follows its Tasks;
- for a Done or Cancelled Task;
- while a live claim holds the Task;
- for a Task without acceptance criteria that would move to Ready;
- for anyone but the person. No MCP tool offers it, and the command line refuses it inside a Dispatched session.

**The counts start again from the person's hand-back.** The failed sessions, returned reviews and deploy conflicts that hand a Task to the person count only runs that ended after the person last took themselves off it, by Ready for pickup or by hand: the latest `assigned` event of the person's that removes `user`. An agent's or Imprint's unassignment starts nothing again. The hand-off comments now name Ready for pickup.

## Rejected alternatives

- **A new event kind, `picked_up`.** Paired devices on an earlier release skip event kinds they do not know, so they would not see the Task unassigned, unblocked or moved. The existing kinds carry all of it, and every release applies them.
- **Restart the counts only from Ready for pickup, not from a plain unassignment.** The hand-off comment has told the person to unassign themselves since ADR 0221. Treating that differently would make the same act mean two things.
- **Leave a Task without criteria in Backlog for Refine.** The person asked for the Task to be ready for an agent. A step that sometimes leaves it where no worker takes it would hide that. The drawer disables the action and says to add criteria.

## Consequences

- The person clears a Task's notifications and returns it to agents in one click. A Task handed over for failures gets its full two failures, four review rounds or two conflicts again.
- The person's manual unassignment now also restarts the counts. Before, it gave one more attempt.
- The step is several events, written in one transaction on this device. A paired device applies them in their clock order like any others.
- A refused pickup changes nothing, and the dashboard says why.

## Invalidation conditions

- If a Task handed back keeps failing in the same way, so that the person sees the same Task again and again, then limit hand-backs per Task, or require a change to the Task (criteria, description) before the counts restart.
- If agents need to hand Tasks back themselves, for example a planning agent that settles a Blocked question, then give them a narrower tool that does not restart the Dispatcher's counts, rather than this one.

## Validation

- `tests/test_tasks_pickup.py`:
  - pickup clears the block, the person's assignment and the comments, and moves the Task to Ready, with the events in order;
  - Review stays Review;
  - a Backlog Task needs criteria;
  - a Stale claim is released and a live one refused;
  - ended Tasks, Features and agents are refused;
  - pickup is the person's move for work dispatched sessions fed;
  - the API and the command line, including the refusal inside a Dispatched session, behave as above;
  - after a hand-back, two more failures hand the Task over again, not one;
  - an unassignment by hand restarts the counts, and one by Imprint does not.
- The Dispatcher guard suites `test_dispatch_guards` and `test_dispatch_deploy` pass.
- Dashboard: Playwright specs pass against a production build (Chromium on WSL). They cover the Needs-you entry's pickup, a refused pickup, and the drawer's pickup.
- Not run against the live Board, the desktop app or macOS.
