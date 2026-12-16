---
title: ADR 0496 — Mend sends a Task that needs work to a Work session
description: With "Decides for you" on, a mending may send a Task that needs work to an ordinary Work session with its instructions, which the same device starts even while Work is off there, at most twice for a Task.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0291](0291-work-review-land-are-the-dispatchers-flow.md) — a Task Mend sent to work is worked while the Work role is off
  - [ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — an eighth decision, `start_work`
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md), [ADR 0228](0228-a-dispatched-session-that-fails-to-start-ends-the-pass-and-counts-toward-switching-off.md), [ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md), [ADR 0494](0494-what-waits-for-the-person-wakes-mend-in-batches.md), [the Board](../tasks.md#deciding-for-you)

## Context

A mending reads a throwaway copy and changes no repository ([ADR 0311](0311-the-mend-role-starts-mending-sessions-that-diagnose-symptoms.md)).
Where what a Task needed was work, it could hand it back with instructions ([ADR 0491](0491-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md)), and then nothing happened on a device with Work off.
The person asked on 2026-12-16 that Mend also "try to work to unblock and get things ready for review again if possible".

## Decision

**The decision.**
`mend_decide(decision="start_work")` carries numbered instructions.
Istaryo takes the person and a Stale claim off the Task, moves it to Ready and keeps the instructions with the decision in the Task's history: the Task's **work order**.
Besides the boundary of ADR 0491 it refuses a Task in Backlog, one without criteria, one Blocked or waiting for another, and one no session would take because of the workspace's autonomy, its Feature, its Generation, its platform or a missing folder.

**The session.**
It is an ordinary Work session: the same worktree, claim, sandbox, push and end in Review, with the instructions in its prompt after the Task's own words.
Where Work is on it is taken like any Ready Task.
Where Work is off, the device whose mending gave the order starts it, while Mend and "Decides for you" stay on there, and starts no other Task.
Concurrency, the daily limit, the claim's exchange with paired devices and the count that hands a Task to the person after two failures all apply.
After `dispatch.failure_limit` failures in a row no such session starts until the person switches a role on again, and they are told once.

**The limit.**
Each session that starts under an order is an event on the Task, so paired devices count alike.
After two the Task gets no more: the next pass on any device gives it to the person once it is Ready.
A move, block or assignment of the person's, finished work and a later `hand_back` each end the order.

**What neither does.**
The worker cannot move its own Task to Done, as before, and Istaryo now refuses every move and cancel a mending asks of the Board's tools.

## Rejected alternatives

- **Mend does the work in its own session.** It would need a worktree, a claim and a way to push, and one session would judge its own work.
- **`hand_back` starts work too.** A hand-back may be for another review, and the person may have switched Work off because they want only that.
- **Switching Work on for a while.** The device would take every other Ready Task as well.
- **Starting the session from the mending itself.** Dispatched sessions start no sessions ([ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)), and it would go around the Dispatcher's limits.
- **Counting sessions on the device.** A paired device would have given the same Task two more.

## Consequences

- "Decides for you" now also lets Mend spend Work sessions on a device whose Work role is off. The switch stays off by default, and the dashboard says so beside it.
- A Task sent to work from Review leaves Review, and is reviewed again.
- With Mend switched off after it gave an order, a Task waits in Ready until a device with Work on takes it.
- A paired device on an earlier release works such a Task without the instructions in its prompt; it reads them in the comment on the Task.

## Invalidation conditions

- If more than half of the Tasks sent to work over a month end with the person, then narrow what may be sent.
- If a Task regularly passes on its second session only, then raise the limit.

## Validation

- `tests/test_dispatch_mend_work.py` takes a Task from the person's list through a mending and a Work session to Review with a stand-in client and only Mend on, and covers the limit of two with Work on and off, each limit of Work, failures in a row, what ends an order, every refusal, and that neither session can move a Task to Done.
- Not tried with a real client; T-xyxbq tries it on a copy of the real Board.
