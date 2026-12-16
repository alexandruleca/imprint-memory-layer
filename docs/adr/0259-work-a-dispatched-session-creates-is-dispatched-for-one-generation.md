---
title: ADR 0259 — Work a Dispatched session creates is dispatched for one generation
description: A Ready Task a Dispatched session creates while working a Task of the person's is taken by the Dispatcher, while anything such a follow-up's run creates waits for the person, replacing the rule that all work a Dispatched session creates waits.
---

- Status: Amended
- Date: 2026-11-29
- Amends: [ADR 0227](0227-dispatched-work-never-feeds-the-dispatcher-until-the-person-moves-it.md) — its guard: only work fed by a session that works on a follow-up (Generation 2) waits for the person, and a Dispatched session may create a Ready Task while it works on the person's
- Amended by:
  - [ADR 0375](0375-a-dispatched-runs-board-writes-use-its-dispatch-session.md) — creates and Ready moves under IMPRINT_DISPATCH_RUN attribute Generation to dispatch:<run> without rewriting the caller
  - [ADR 0490](0490-mend-decides-for-the-person-within-a-boundary-istaryo-checks.md) — Mend may release a Generation 2 Task
- Related: [ADR 0258](0258-the-person-lets-the-dispatcher-work-a-feature.md) (a Feature the person switches on), [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the daily limit), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (Needs you)

## Context

ADR 0227 keeps the Dispatcher from taking anything a Dispatched session created or moved until the person moves it (`guards.fed_by_dispatched`). It stops agents feeding each other without end, but it also holds every follow-up a session files: a defect it found outside its scope, the second half of a split Task. On 2026-11-29 the owner asked for more autonomy.

## Decision

**Generations.** Every Task has a Generation:

- **0**: the person created it, moved it to Ready or switched it on (a Feature, ADR 0258), or a session that is not Dispatched did so.
- **1**: a Dispatched session created it, or moved it to Ready, while working a Task of Generation 0.
- **2**: a Dispatched session created or moved it while working a Task of Generation 1, or of Generation 2; there is no Generation 3.

**What is dispatched.** The Dispatcher takes Tasks of Generation 0 and 1. A Task of Generation 2 waits for the person, as all fed work waits under ADR 0227 today. The person moving or editing such a Task makes it Generation 0.

The Generation is computed from the Task's events: who created or moved it, and in which run. In detail ([`generations.py`](../../imprint/tasks/generations.py)):

- **The Task a session works** is the one it was started for: the first claim of its `dispatch:<run>` session, which the client's session takes over with its token ([ADR 0375](0375-a-dispatched-runs-board-writes-use-its-dispatch-session.md)).
- **A move** is what ADR 0227 counts as feeding work: taking a Task out of Backlog, Done or Cancelled, by a move or by a claim that ended in another status; Imprint's release of a Dispatched session's claim counts as that session's. A review that sends its Task back to Ready, and a claim released back to Backlog, change no Generation.
- **A Dispatched session never lowers a Generation:** a session on the person's Task readying a Generation 2 Task leaves it at 2.
- **The person's move, release, edit or appended text** makes a Task Generation 0, switching a Feature on included; a comment, a tag or an assignee does not. A session that is not Dispatched moving a Task into Ready makes it 0 as well.
- **Creating in Ready.** A Dispatched session working a Task of Generation 0 may create a Ready Task (with criteria), which the Dispatcher then works. One working a follow-up, or one the Board does not know by its claim yet, has its new Tasks start in Backlog.
- **Shown.** The Task view (the Board's drawer, `tasks(action="get")`, `imprint tasks show`) shows a Task's Generation when it is not 0, and the Needs-you list shows each open Generation 2 Task.

## Rejected alternatives

- **Keeping ADR 0227 as it is.** Every follow-up waits for the person, the gate the owner asked to loosen.
- **No limit.** Agents could keep each other busy indefinitely, held back only by the daily limit.
- **A limit on Tasks per run** instead of generations. A chain of runs that each create one Task would never end.

## Consequences

- A session's follow-ups are worked without the person moving them, one step removed from the person's own work.
- The daily limit still caps how many runs a day spends.
- A session on a follow-up cannot reopen a Done Task of the person's to have it worked again: the reopened Task is Generation 2.
- A switched-on Feature's Tasks keep their own Generations: a Generation 2 Task in it waits until the person moves or edits that Task.
- The Dispatcher reads the workspace's creations, claims, releases, moves and edits once a pass to compute every Generation, in place of one Task's history per candidate.

## Invalidation conditions

- If Generation 1 Tasks are often cancelled by the person, return to ADR 0227's rule.

## Validation

- `tests/test_dispatch_generations.py` covers:
  - Generation 0 for the person's and an interactive session's Tasks, 1 for a follow-up of the person's Task, 2 for a follow-up's own, and no Generation beyond 2;
  - moves out of Backlog, claims released into Ready, moves straight to Review and reopened Done or Cancelled Tasks as follow-ups, a returned review and a refinement left in Backlog as none;
  - a Dispatched session never lowering a Generation; the person's move, edit and appended text, a non-Dispatched session's move into Ready and the person switching a Feature on making it 0, the person's comment and tag not;
  - the Dispatcher's candidates and reviews taking Generation 0 and 1 and leaving Generation 2;
  - `tasks_tool.create` keeping Ready for a session on the person's Task and Backlog for one on a follow-up or unknown to the Board;
  - a Ready move under `IMPRINT_DISPATCH_RUN` when the client never took the claim over counting as Generation 2 for a follow-up's run;
  - the Generation in `tasks(action="get")` and in `/api/tasks/{id}` and its change responses.
- `tests/test_dispatch_guards.py` (ADR 0227's cases, now with Generations) and `tests/test_needs_you.py` (a Generation 2 Task is a row, a Generation 1 Task is not) pass.
- The `test_dispatch_*`, `test_tasks*`, `test_cli_tasks` and `test_needs_you` modules (464 tests) pass on Linux (WSL Ubuntu 26.04, Python 3.12 venv) and natively on Windows 11 (the installed runtime's Python, from a clone in the Windows temp folder; 5 skipped there). Run from inside a Dispatched session, `test_tasks_tool` had failed two tests on both, and on the base commit too, because the session's `IMPRINT_DISPATCH_RUN` reached the test agents; its setup now drops it, as `DispatchCase` does, and it passes with the variable set.
- The dashboard's TypeScript check (`tsc --noEmit`) and ESLint pass for the drawer's Generation panel.
- **Not run:** the panel rendered in a browser; the full suite; a real chain of Dispatched runs across devices.
