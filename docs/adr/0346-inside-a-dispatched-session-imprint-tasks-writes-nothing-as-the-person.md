---
title: ADR 0346 — Inside a Dispatched session, imprint tasks writes nothing as the person
description: Every imprint tasks command that changes the Board is refused when IMPRINT_DISPATCH_RUN is set, because the CLI records its changes as the person's; Dispatched sessions change the Board as themselves through task_edit.
---

- Status: Accepted
- Date: 2026-12-05
- Amends: [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) — the CLI refuses every Board change inside a Dispatched session, not only switching the Dispatcher on and starting sessions
- Related: [ADR 0343](0343-only-the-person-clears-a-question-that-waits-for-them-or-takes-user-off-a-task.md) (what only the person clears), [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) (Ready for pickup), [ADR 0295](0295-the-persons-done-means-land-it.md) (the person's Done approves landing), [ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md) (the same writes over HTTP)

## Context

`imprint tasks` is the person's view of the Board from a terminal ([ADR 0208](0208-agents-track-work-as-tasks-on-a-board-in-each-workspace.md)), and every change it makes is recorded as the person's (the `user` actor).
Inside a Dispatched session the person is not there, but the session's shell can run the CLI.
[ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) refused only `dispatch on`, `run` and the role switches there, and later records added `pickup`, `refine` and `feature`.
The rest stayed open and was recorded as the person's work:
- an answer to a Question in a category that always waits;
- a move to Done, which Land takes as approval to merge ([ADR 0295](0295-the-persons-done-means-land-it.md));
- taking `user` off a Task;
- unblocking, and the workspace's autonomy.

[ADR 0343](0343-only-the-person-clears-a-question-that-waits-for-them-or-takes-user-off-a-task.md) left this as a separate decision.
Settings already refuse changes inside a Dispatched session ([ADR 0331](0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md)), and the dashboard's writes need the person's secret ([ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md)).

The audit of 2026-12-05 (T-32wn6) reproduced the answer and the move to Done from a shell with `IMPRINT_DISPATCH_RUN` set on dev at 088a054b.

## Decision

When `IMPRINT_DISPATCH_RUN` is set, [`cli_tasks.py`](../../imprint/cli_tasks.py) refuses every command that changes the Board: `create`, `delete`, `edit`, `append`, `move`, `cancel`, `tag`, `assign`, `link`, `block`, `answer`, `comment`, `release`, `pickup` and `unblock`, `autonomy` with a value, and `inbox --read`.
It exits 1 and says to use `task_edit`, which writes as the session.
Reading (`board`, `list`, `show`, `history`, `next`, `progress`, `handoff`, `inbox`, `autonomy` without a value) stays open.
The `dispatch` and `mend` refusals stay as they were.

## Rejected alternatives

- **Refuse only what the person alone decides (answer, Done, taking `user` off, unblock, autonomy).**
  Every CLI write is recorded as the person's, so a comment or a new Task from a Dispatched session would read as the person's own and be weighed as theirs.
  The session has `task_edit` for each of these, as itself.
- **Record CLI writes inside a run as the session's instead of refusing them.**
  The CLI has no claim token or session name, so the write would carry an identity nobody can check, and the agent rules ([ADR 0343](0343-only-the-person-clears-a-question-that-waits-for-them-or-takes-user-off-a-task.md)) would need a second entrance.

## Consequences

- A Dispatched session that reaches for `imprint tasks` in its shell is told to use `task_edit`.
- Its run marker must be in the environment, as Imprint sets it for every Dispatched client; a process that drops it is not stopped, and neither is one that writes the Board's database directly, which the clients' sandboxes keep outside the worktree ([ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)).

## Invalidation conditions

- If the CLI gains a way to act as a named agent session with its claim token, then its writes inside a run are recorded as that session's rather than refused.
- If the person can be present in a Dispatched session (an attended mode), then this refusal is reopened for it.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_cli_tasks.py`'s `test_a_dispatched_session_reads_the_board_but_writes_nothing_as_the_person` fails on 088a054b (an answer to a `security` Question went through) and passes with this change.
  With the marker set, it runs every write command listed above and gets exit 1 for each, with the Task's history unchanged, and it runs the read commands successfully.
- `tests/test_tasks_pickup.py` still sees `pickup` refused.
