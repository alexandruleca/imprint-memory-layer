---
title: ADR 0259 — Work a Dispatched session creates is dispatched for one generation
description: A Ready Task a Dispatched session creates while working a Task of the person's is taken by the Dispatcher, while anything such a follow-up's run creates waits for the person, replacing the rule that all work a Dispatched session creates waits.
---

- Status: Proposed
- Date: 2026-11-29
- Related: [ADR 0227](0227-dispatched-work-never-feeds-the-dispatcher-until-the-person-moves-it.md) (work a Dispatched session creates or moves waits for the person, which this would amend), [ADR 0258](0258-the-person-lets-the-dispatcher-work-a-feature.md) (a Feature the person switches on)

## Context

ADR 0227 keeps the Dispatcher from taking anything a Dispatched session created or moved until the person moves it (`guards.fed_by_dispatched`). It stops agents feeding each other without end, but it also holds every follow-up a session files: a defect it found outside its scope, the second half of a split Task. On 2026-11-29 the owner asked for more autonomy.

## Decision

**Generations.** Every Task has a Generation:

- **0**: the person created it, moved it to Ready or switched it on (a Feature, ADR 0258), or a session that is not Dispatched did so.
- **1**: a Dispatched session created it, or moved it to Ready, while working a Task of Generation 0.
- **2**: a Dispatched session created or moved it while working a Task of Generation 1.

**What is dispatched.** The Dispatcher takes Tasks of Generation 0 and 1. A Task of Generation 2 waits for the person, as all fed work waits under ADR 0227 today. The person moving or editing such a Task makes it Generation 0.

The Generation is computed from the Task's events: who created or moved it, and in which run.

## Rejected alternatives

- **Keeping ADR 0227 as it is.** Every follow-up waits for the person, the gate the owner asked to loosen.
- **No limit.** Agents could keep each other busy indefinitely, held back only by the daily limit.
- **A limit on Tasks per run** instead of generations. A chain of runs that each create one Task would never end.

## Consequences

- A session's follow-ups are worked without the person moving them, one step removed from the person's own work.
- The daily limit still caps how many runs a day spends.

## Invalidation conditions

- If Generation 1 Tasks are often cancelled by the person, return to ADR 0227's rule.

## Validation

Not implemented yet.
