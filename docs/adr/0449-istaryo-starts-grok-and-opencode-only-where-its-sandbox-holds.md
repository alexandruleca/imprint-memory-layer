---
title: ADR 0449 — Istaryo starts Grok and OpenCode only where its sandbox holds
description: Both clients connect, learn and show on Live on every system they run on; sessions Istaryo starts itself, Dispatched and hosted, run only on Linux and in WSL inside Istaryo's sandbox, and are unavailable with the reason on native Windows and, until a profile is tried there, on macOS.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its list of clients that are never started: OpenCode leaves it once its runner is in, and is eligible only inside Istaryo's sandbox
- Amended by: [ADR 0499](0499-seatbelt-confines-dispatched-clients-on-apple-silicon.md) — macOS eligibility for Dispatched Grok and OpenCode sessions
- Related: [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) (the sandbox), [ADR 0446](0446-grok-is-a-client-of-its-own-and-acts-once-beside-claude-code-and-cursor.md) (Grok as a client), [ADR 0447](0447-an-ended-opencode-session-reaches-the-learner-from-wsl-too.md) (OpenCode inside WSL), [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) (Cursor CLI's runner), [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) (hosted sessions)

## Context

Alex decided on 2026-12-16 that Grok and OpenCode are supported like the other clients, the Dispatcher included.
Cursor CLI, the nearest model, runs Dispatched on Linux, in WSL and on macOS, and never on native Windows, because its sandbox runs nowhere else.

What each of the two brings was tried with Grok 2.0.15 and OpenCode 2.5.1 in WSL:

| | Grok | OpenCode |
| --- | --- | --- |
| Own sandbox | Landlock or Seatbelt; lets Windows programs and Docker's socket through | none |
| Check of each action | `--permission-mode auto` | rules by name, which another command gets around |
| A question nobody answers in a one-shot run | refused | refused, and the run still exits 0 |
| One-shot run | `grok -p` | `opencode run`, through a background service outside any sandbox unless `--standalone` is given |
| ACP for hosted sessions | `grok agent stdio` | `opencode acp` |

## Decision

A session a person starts in a terminal is theirs, and Istaryo serves it wherever the client runs.
A session Istaryo starts runs only inside Istaryo's sandbox, after the sandbox's check has passed in the folder the run starts in.

| | Linux and WSL | macOS | Native Windows |
| --- | --- | --- | --- |
| Connect: tools, rules, skills, hooks | yes | yes | yes |
| Learning, Live and History | yes, with T-9mb7s for Grok | the same | the same |
| Dispatched sessions | inside Istaryo's sandbox | unavailable until a Seatbelt profile has been tried on a Mac | unavailable |
| Hosted sessions from the Agents page | inside Istaryo's sandbox | as above | unavailable |

**Grok** runs with its own sandbox inside Istaryo's and with `--permission-mode auto`, so an action is confined twice and checked once.
**OpenCode** runs with `--standalone` and has Istaryo's sandbox alone.
Neither run reads the person's approval settings, which may say that everything is approved.

Where a session cannot be started, the Dispatcher's strip and the start form show the client as unavailable with the reason.
A project on a Windows drive is served by the client inside WSL, when one is installed there, as for Cursor CLI.

## Rejected alternatives

- **Start Grok with its own sandbox alone.** Inside it, `cmd.exe` and Docker's socket still answered, and a commit in a linked worktree failed.
- **Start OpenCode on its permission rules alone.** Its security notes say the permission system is not designed to isolate, and a refused command can be spelled another way.
- **Start either on native Windows without a sandbox, on the person's word.** ADR 0222 starts no client without a sandbox or a check of each action, and one switch for all its Tasks is not a check of each action.
- **A sandbox of Istaryo's own for native Windows.** Windows has AppContainer and restricted tokens, and neither was tried with a client, a compiler and git together. WSL serves the same projects today.

## Consequences

- A device with only native Windows has both clients for the person's own sessions, and none for Dispatched work.
- The Board's Task T-67tzd holds the security Question for starting either client by itself on native Windows (Alex answered: look for a sandbox there first).
- The Board's Task T-g6hp6 holds macOS and needs a Mac.
- The runners, their flags and their settings are records of their own, with the Tasks that build them (T-yvshr, T-gfa06, T-533de).

## Invalidation conditions

- If a Seatbelt profile passes the same check on a Mac, then macOS moves to "inside Istaryo's sandbox".
- If either client ships a sandbox for native Windows that passes the check's list of ways out, then native Windows is open to it.

## Validation

- A real `opencode run --standalone` and a real `grok -p` each edited and committed in a lab worktree inside the sandbox in WSL and were refused outside it, and both answered ACP's `initialize` and `session/new` there (2026-12-16).
- Not verified: native Linux outside WSL, macOS, and connecting or learning on native Windows with either client.
