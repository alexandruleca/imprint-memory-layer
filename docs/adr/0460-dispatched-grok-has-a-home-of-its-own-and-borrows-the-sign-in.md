---
title: ADR 0460 — Dispatched Grok has a home of its own and borrows the sign-in
description: The Dispatcher starts Grok inside Istaryo's sandbox with a Grok home that ends with the run, takes over only settings that allow nothing, shows the person's sign-in read-only, and goes on after an action nobody can approve.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Dispatched sessions on Linux and in WSL. Hosted Grok sessions (T-533de), learning a Dispatched session's conversation (T-9mb7s) and macOS (T-g6hp6) are not decided here.
- Amends:
  - [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its "Runners" and its refused flags: Grok has a runner, and `--always-approve` and `--sandbox off` are refused for every client
- Related: [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) (Istaryo's sandbox), [ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) (where Grok is started at all), [ADR 0455](0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md) (OpenCode's runner, whose shared parts this one uses), [ADR 0446](0446-grok-is-a-client-of-its-own-and-acts-once-beside-claude-code-and-cursor.md) (Grok as a client), [ADR 0261](0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md) (the clients in turn)

## Context

[ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) lets the Dispatcher start Grok inside Istaryo's sandbox once it has a runner.
What a runner has to settle was tried with Grok 2.0.21 in WSL:

- Grok has a sandbox and decides about each action (`--permission-mode auto`): routine work runs, a project's own scripts included, and what reaches further, such as `git push`, goes to a reviewer, which is the session's own model. Its sandbox alone lets a command start a Windows program, reach Docker and read the person's keys, and it refuses the commits of a linked worktree.
- The Grok home, `~/.grok`, holds settings, the sign-in, conversations, hooks, plugins, MCP servers and a folder per running daemon. The settings may say `permission_mode = "always-approve"`.
- Grok also reads a project's `.grok/config.toml` and the permission rules of Claude Code. A project's `bypassPermissions` there switches approvals off.
- A `requirements.toml` in the Grok home outranks the settings, a project's files included, and one in `/etc/grok` outranks that.
- Grok's sandbox keeps commands from writing the settings and hooks in the Grok home, under that path only. The same folder seen at another path could be written.
- A sign-in through a browser lasts weeks and is then renewed. A session renews it in the file; `grok models` used a renewed one without saving it.
- In `grok -p`, an action the reviewer cannot judge ends the session at once, with exit code 0 and nothing but `permission required: …` as a word of it. `--resume` goes on with the same session.
- Grok names no conversation to its MCP servers.

## Decision

[`grok.py`](../../imprint/dispatch/grok.py) holds what the runner does.
What it shares with OpenCode's is in [`confined.py`](../../imprint/dispatch/confined.py).

**Two sandboxes and a check of each action.** All of Grok runs inside Istaryo's sandbox, and its commands inside Grok's own as well, under a profile made for the run.
The profile names the worktree, the run's temp folder and the repository's git folder; which parts of that folder can be written is up to Istaryo's sandbox.
Grok refuses to start under a profile of this kind that it cannot apply, where it only warns for one of its built-in ones.
Before any start, the Dispatcher refuses a command line of Grok's without Istaryo's sandbox, without `--permission-mode auto` or without that profile.

**A home that ends with the run.** The run's temp folder holds a Grok home, mounted where the person's is.
Conversations, daemons and whatever else Grok writes land there and are removed with it, and two runs do not meet.
The person's instructions, rules, skills and personas are copied into it.
In the temp folder itself the session sees an empty folder in its place, so no command can change what the session, or its next round, works under.

**Settings from a list.** The run's settings take over those that say which model answers, how to sign in, what leaves the computer, which tools there are and what is refused.
Every other setting stays behind, so one that a later Grok adds does too until somebody has judged it: hooks, plugins, other MCP servers, every rule that allows something, and variables for commands.
The same goes for the `GROK_*` variables.
The defaults of the person's organization (`managed_config.toml`) go through the same list, under the person's settings.
What the person refuses or wants to be asked about, in Grok's settings or Claude Code's, is kept.
Answers given in Grok's own prompts are not taken over, "never allow" among them: Grok keeps those as a state of its own, in a form it does not describe.
A settings file that is there and cannot be read makes Grok unavailable; it is not taken for a missing one.
Questions, pictures, videos and the MCP servers of the person's Grok account are switched off.

**What holds a session is a requirement.** The ban on approving everything, the sandbox profile, and Istaryo's as the only MCP entry stand in the run's `requirements.toml`, on top of what the person's organization requires there.
So neither a project's settings nor an MCP entry of the same name in a project undoes them.
Where `/etc/grok/requirements.toml` sets one of them otherwise, Grok is unavailable and the reason names the setting.

**The sign-in is shown, never copied.** The person's sign-in file is mounted read-only into the run's home.
A session that could outlast it is not started, because what it renews would be lost to the person.
To know that, Istaryo reads when the sign-in ends and of what kind it is, and nothing else of the file.
Before a start it has to last ten minutes longer than the session's time limit, and at the hourly check an hour and a half longer, so that a start in between rarely finds it too short.
The reason says to sign in again or to open Grok once.
A sign-in that a command of the person's provides has no end of this kind.

**Going on after an action nobody can approve.** The runner resumes the same session, tells it which action was not run, and has it go another way or say on the Task that there is none.
It does so at most 25 times in a run, and the session's time limit holds across all of them.
Any other end is the session's end: an error, a result, or a Grok that says nothing.

**Istaryo's tools.** They come in over the sandbox's two pipes and answer before Grok starts, as for OpenCode.
The server gets the run's conversation and Grok's name, so the claim on the Board belongs to that conversation.

**Availability.** The hourly check tries the sandbox, reads the settings and the sign-in's end, makes the run's home and has Grok list its models inside both sandboxes.
It then takes its turn like the other clients; unticking it keeps it from being started.

## Rejected alternatives

- **Grok's sandbox alone.** It left keys, Docker and Windows programs in reach, and commits failed.
- **The person's Grok home, written by the run.** Their always-approve, hooks and other servers would act in a session nobody watches, and its conversations and daemons would stay behind.
- **All of the person's settings without the harmful ones.** A list of what is harmful is out of date with the next release of Grok; a list of what is taken over leaves a new setting out.
- **Copy the sign-in into the run.** It puts a second copy of a credential into a folder the session can read, and a renewal in the copy can end the person's own.
- **Let the session write the person's sign-in file.** Then a session can also put another account's sign-in there.
- **Have the person's Grok renew the sign-in first.** `grok models` was tried: it used a renewed sign-in and did not save it.
- **Approve everything, since the sandbox holds.** The sandbox does not hold the network, so a `git push` would go through. Grok's reviewer is what can stop it.
- **End the run at the first action nobody can approve.** A command such as `cd <folder> && git …` is enough for that, and the work until then would be thrown away or taken for finished.

## Consequences

- Where Istaryo is connected to Grok, it joins the clients in turn.
- Grok's reviewer is the session's own model, so it judges as well as that model does. What must hold without it is up to the two sandboxes.
- Grok's own rules let a project's script run without a review, so what a script does is held by the two sandboxes alone, which do not hold the network.
- Grok becomes unavailable a session's length and an hour and a half before the sign-in ends, with the reason.
- A key written into `config.toml` can be read by the session, since Grok needs it. The sign-in can be read too. Neither can be changed.
- A server that turns the sign-in down before its end makes a session try to renew it. The run then ends with "Grok is not signed in on this device", and the person may have to sign in again.
- A setting, hook or plugin the person relies on is missing in Dispatched sessions without a word about it, other than in the documentation. Whoever wants a command refused there writes it under `[permission] deny`.
- The conversation of a Dispatched session ends with its temp folder. Its log, with steps, model and tokens, stays.
- The check takes about ten seconds, once an hour for each place the client is installed.

## Invalidation conditions

- If Grok's own sandbox hides keys, sockets and Windows programs and lets a linked worktree commit, then compare it with running all of Grok inside Istaryo's.
- If Grok gets a way to run a session without renewing the sign-in, or saves a renewal from another command, then the check of its end can go.
- If `grok -p` goes on by itself after an action nobody can approve, then so can the rounds.
- If Grok stops honouring an unsigned `requirements.toml`, then the requirements need another place that a project cannot undo. Its public documentation already says so for the ban on approving everything, its own guide and the trial say otherwise.
- If people need their other MCP servers in Dispatched sessions, then let them name the ones a run may use, for OpenCode and Grok alike.

## Validation

- `tests/test_dispatch_grok.py`: what is taken over and what stays behind, unreadable files, a Grok folder that is a link, the requirements, the variables, the sign-in's end, the command lines that are refused, the rounds and their limit, and the log. Whole runs with a stand-in for Grok go through the real sandbox and Istaryo's real server: a Task from Ready to Review, two at once, the time limit, a stop, and each reason for being unavailable.
- Grok 2.0.21 in WSL's Ubuntu 26.04 with a scripted model, a key of its own and a lab project:
  - A Task went from Ready to Review: claimed through Istaryo's tools, committed under the person's name alone, checkpointed, pushed by Istaryo. A `git push` and a look at `~/.ssh`, which the scripted reviewer turned down, were not run, and the session went on.
  - Two at once stayed in their own worktrees. Afterwards there was no process, daemon folder or temp folder of theirs, and the person's home was as before.
  - A stop, the time limit, a missing sign-in and a refused key each ended with their reason on the Board.
  - An action the reviewer could not judge was not run, and the session went on and finished.
  - In a project whose `.claude/settings.json` says `bypassPermissions` and allows every command, `git push` still went to the reviewer. A script that tried to write the run's settings and hooks was refused at the Grok home and reached only the empty folder in the temp folder; the run's settings were unchanged.
  - The same from Istaryo on Windows with Grok in WSL: from Ready to Review, commit included. The first attempt reached Review without its commit, because Grok's profile did not yet name the git folder; a lab repository under `/var/tmp`, where Grok's sandbox lets everything be written, had hidden that.
- Not verified: a session with a sign-in through a browser and one of xAI's own models, since it needs the person's account, and native Linux outside WSL.
