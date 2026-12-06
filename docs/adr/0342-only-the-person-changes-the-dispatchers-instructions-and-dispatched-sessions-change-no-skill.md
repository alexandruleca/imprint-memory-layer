---
title: ADR 0342 — Only the person changes the Dispatcher's instructions, and Dispatched sessions change no skill
description: The skill_edit tool and the imprint skills command refuse every change inside a Dispatched session, agents cannot fork imprint-dispatch or change its fork, and a disabled fork gives the Dispatcher's prompt back to the built-in.
---

- Status: Accepted
- Date: 2026-12-05
- Amends:
  - [ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md) — `skill_edit` refuses every change inside a Dispatched session
  - [ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md) — a skill created over MCP with `imprint-dispatch`'s name is refused rather than taken as its fork, and its fork's files change only through the person
- Related: [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the `imprint-dispatch` built-in), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (what a Dispatched session may not start), [ADR 0168](0168-skills-and-personas-are-kept-once-and-synced-to-paired-devices.md) (the registry syncs), [skills](../skills.md)

## Context

The Dispatcher starts unattended sessions and gives each the text of the built-in skill `imprint-dispatch` as its instructions ([ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)).
A fork of a built-in replaces it on every paired device ([ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md)), and `dispatched.instructions()` read the fork.
Through the MCP server any agent could make that fork: `skill_edit(action="create")` with a built-in's name forked it ([ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md)).
Dispatched sessions reach the same tool, and they run without the person.
A change made there reached every client and every paired device without review, the instructions of every later Dispatched session included.

`dispatched.instructions()` also took the fork whatever its state, so disabling a fork in the clients still left it in the Dispatcher's prompt.

The audit of 2026-12-05 (T-32wn6) reproduced both on dev at 088a054b.

## Decision

- **Dispatched sessions change no skill or persona.**
  `skill_edit` refuses `create` and `edit`, state changes included, when the server runs with a Dispatched run's `IMPRINT_DISPATCH_RUN`.
  `imprint skills` refuses `add`, `adopt`, `enable`, `disable`, `remove`, `fork` and `reset` there.
  Reading (`skills`, `imprint skills list|show|found`) stays open, and so does `imprint skills apply`, which hooks run and which writes only what the registry holds.
- **Only the person forks `imprint-dispatch` or changes its fork.**
  `skill_edit` refuses a skill created with that name and any change of its fork's files, description or instructions, in every session.
  It still disables and enables it.
  The person forks it with `imprint skills fork imprint-dispatch` or on the Skills page, as before.
  The list of such built-ins is `skills_tool.PERSON_ONLY`; it holds `imprint-dispatch` alone.
- **A disabled fork gives the Dispatcher's prompt back to the built-in.**
  `dispatched.instructions()` uses the fork only while it is active.
  A disabled built-in still instructs Dispatched sessions: disabling it only takes it out of the clients' folders.

Other built-ins (`imprint`, `imprint-tasks`) are still forked over MCP in an interactive session, as [ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md) has it.

## Rejected alternatives

- **Refuse every fork over MCP.**
  The `imprint` and `imprint-tasks` built-ins guide interactive sessions, where the person sees the agent's change and the replaced version stays in history.
  Their forks carry no more weight than any skill of the person's, which agents may already create and change ([ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md)).
- **Refuse take-back of folder edits to `imprint-dispatch`.**
  An edit of `~/.claude/skills/imprint-dispatch/SKILL.md` still becomes its fork ([ADR 0213](0213-built-in-skills-ship-with-each-release-and-a-fork-replaces-them.md)).
  A process that writes the person's client folders can already write their hooks and global instructions, which run with more power than a skill.
  The Dispatcher's sandboxes keep a Dispatched session's writes to its worktree ([ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)).

## Consequences

- An agent asked to change how Dispatched sessions behave is told that the person does it, and how.
- A Dispatched Task that should change a skill changes the repository's files (a built-in's folder) on its branch, which is reviewed; it cannot change the registry.
- Devices on earlier releases still take a fork made over MCP and sync it.
  A fork made there reaches this device too, and the Skills page shows it as the person's fork.
- Disabling the fork of `imprint-dispatch` now stops it from instructing Dispatched sessions, where before it kept doing so.

## Invalidation conditions

- If the Dispatcher stops putting `imprint-dispatch` in its prompts, then `PERSON_ONLY` is emptied and this record is reopened.
- If another built-in becomes the instructions of unattended sessions, then it joins `PERSON_ONLY`.
- If Dispatched sessions get a reviewed way to propose skill changes (for example as a Task for the person), then the refusal inside Dispatched sessions is reopened.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment:
- `tests/test_builtin_skills.py` (`test_only_the_person_forks_the_dispatchers_instructions`, `test_a_dispatched_session_changes_no_skill`) and `tests/test_dispatch_run.py` (`test_a_disabled_fork_gives_way_to_the_built_in`) fail on 088a054b and pass with this change.
- `tests/test_builtin_skills.py`, `tests/test_registry.py`, `tests/test_registry_files.py` and `tests/test_dispatch_run.py`'s `SkillTests` pass.

Not verified: a real Claude Code, Codex or Cursor Dispatched session calling `skill_edit`; the tests set `IMPRINT_DISPATCH_RUN` in the server's environment, which is how those clients pass it to Imprint's MCP server ([`session_env.py`](../../imprint/session_env.py)).
