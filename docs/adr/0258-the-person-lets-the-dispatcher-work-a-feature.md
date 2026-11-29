---
title: ADR 0258 — The person lets the Dispatcher work a Feature
description: A Feature has a switch that only the person sets, "Let the Dispatcher work it"; while it is on, devices take the Feature's frontier and review its Tasks under every other rule of the Dispatcher.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0219](0219-agents-take-only-standalone-tasks-unasked.md) (a Feature's Tasks are taken only when the person asks for that Feature, which this would amend), [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (what the Dispatcher takes, which this would amend), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (only the person switches the Dispatcher), [ADR 0242](0242-a-features-status-follows-its-tasks.md) (a Feature's status follows its Tasks)

## Context

The Dispatcher takes only standalone Tasks (`tasks.takeable`, `imprint/tasks/work.py`), as ADR 0219 rules for every agent working unasked. A Feature's Tasks are taken only when the person asks a session for that Feature. On 2026-11-29 the owner chose the Dispatcher to build the remote-agents Feature (T-byg45 to T-pqyad), and none of its Tasks can be dispatched. The owner asked for more autonomy the same day.

## Decision

**The switch.** A Feature has a switch, "Let the Dispatcher work it", off by default. Only the person sets and clears it: from the Board, or with `imprint tasks dispatch feature <id> on|off`. Agents get no tool for it, and the command refuses Dispatched sessions, as ADR 0229 does for the Dispatcher's own switches. It is a Board event, so paired devices see it.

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

Not implemented yet.
