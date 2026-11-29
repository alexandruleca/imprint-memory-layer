---
title: ADR 0258 — The person lets the Dispatcher work a Feature
description: A Feature has a switch that only the person sets, "Let the Dispatcher work it"; while it is on, devices take the Feature's frontier and review its Tasks under every other rule of the Dispatcher.
---

- Status: Accepted
- Date: 2026-11-29
- Amends:
  - [ADR 0219](0219-agents-take-only-standalone-tasks-unasked.md) — its standalone rule, for the Dispatcher: a Feature the person switches on is worked through its frontier
  - [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) — its "What it takes, in order": the Tasks of switched-on Features beside standalone ones
- Related: [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (only the person switches the Dispatcher), [ADR 0242](0242-a-features-status-follows-its-tasks.md) (a Feature's status follows its Tasks)

## Context

The Dispatcher takes only standalone Tasks (`tasks.takeable`, `imprint/tasks/work.py`), as ADR 0219 rules for every agent working unasked. A Feature's Tasks are taken only when the person asks a session for that Feature. On 2026-11-29 the owner chose the Dispatcher to build the remote-agents Feature (T-byg45 to T-pqyad), and none of its Tasks can be dispatched. The owner asked for more autonomy the same day.

## Decision

**The switch.** A Feature has a switch, "Let the Dispatcher work it", off by default. Only the person sets and clears it: from the Features tab, or with `imprint tasks dispatch feature <id> on|off`. Agents get no tool for it, and the command refuses to switch it on inside a Dispatched session, as ADR 0229 does for the Dispatcher's own switches. It is an edit of the Feature by the person, a Board event that paired devices receive. A device applies such an edit only when it came from the person, whatever another device sends.

**While it is on**, every device's Dispatcher works the Feature under all its other rules:

- with Work on, it takes the Feature's frontier, the Feature's Tasks whose Blockers count as done (ADR 0254), in the Board's order;
- with Review on, it reviews the Feature's Tasks in Review.

Interactive agents still take a Feature's Tasks only when the person asks them (ADR 0219).

## Rejected alternatives

- **Dispatching every Feature.** The person would lose the choice of which larger pieces of work run unattended.
- **Letting agents switch it.** An agent could start any Feature, including one it created.
- **Making a Feature's Tasks standalone** so the Dispatcher takes them. That loses the Feature's grouping and status (ADR 0242).

## Consequences

- A Feature the person switches on is built and reviewed Task by Task without further asking.
- The Board shows which Features the Dispatcher may work.

## Invalidation conditions

- If agents come to plan Features the person never reads, Features they created must be switched on only after the person has seen them.

## Validation

- `tests/test_dispatch_features.py`:
  - only the person switches it, only on a Feature, only to true or false, and every Feature shows it while a Task does not;
  - an edit that a paired device sends switches it only when it came from the person;
  - while it is on, the Dispatcher's candidates hold the Feature's first Task (its second waits on the first), and interactive `next` still offers standalone Tasks only;
  - its Tasks in Review are reviewed only while it is on;
  - a Dispatched session works a Task of a switched-on Feature to Review;
  - `imprint tasks dispatch feature <id> on|off` switches it, and switching it on is refused inside a Dispatched session.
- The dashboard's TypeScript checks and ESLint pass for the Features tab's switch.
- **Not run:** a real Feature worked through by the Dispatcher across devices.
