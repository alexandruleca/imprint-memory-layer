---
title: ADR 0455 — Dispatched OpenCode works on copies, with a model the person set
description: The Dispatcher starts OpenCode inside Istaryo's sandbox on copies of the person's settings and sign-in that end with the run, with the model they set, what they want to be asked about left undone, and Istaryo's tools answering before it starts.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Dispatched sessions on Linux and in WSL. Hosted OpenCode sessions (T-533de) and learning a Dispatched session's conversation (T-9mb7s) are not decided here.
- Amends:
  - [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its "Runners" and its list of clients that are never started: OpenCode has a runner, and `opencode run` without Istaryo's sandbox or without `--standalone` is refused
  - [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) — its "Istaryo's tools": the server starts before the client, which starts only once the server answers
- Related: [ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) (where OpenCode is started at all), [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) (Cursor CLI's settings copy), [ADR 0261](0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md) (the clients in turn), [ADR 0255](0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md) (failures outside a Task)

## Context

[ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) lets the Dispatcher start OpenCode inside Istaryo's sandbox once it has a runner.
What a runner has to settle was read in OpenCode 2.5.1's source and tried with it:

- `opencode run` hands its work to a background service unless `--standalone` is given. That service runs outside any sandbox, and its password lies in `service.json` beside the settings, or in `service-<name>.json` for other release channels.
- Everything OpenCode keeps is in one database under `~/.local/share/opencode`: conversations, sign-ins, saved approvals, the addresses of remote settings and paired machines. The person's own OpenCode acts on them later, outside the sandbox.
- A sign-in through a browser is renewed with a token that providers may replace on each use. A second program that renews it can end the first one's sign-in.
- Its settings may ask before an action. In `opencode run` such a question is turned down, the model is told, and the run goes on.
- The last permission rule that matches an action counts. An agent's own rules come after everybody's, so after those of a run's settings too, and OpenCode asks before reading a `.env` file only through rules at the very start.
- Without a configured model it picks one, which may be one of its own free models, open to anyone and run by others.
- Built-in tools can publish a page, make pictures and videos that cost money, and ask the person questions.
- A model call waits two seconds for an MCP server that is still starting, then goes on without its tools. Istaryo's server started from Windows needs about two seconds, and longer the first time.
  In the first run driven from Windows the session started without Istaryo's tools and spent two minutes looking for them.

## Decision

[`opencode.py`](../../imprint/dispatch/opencode.py) holds what the runner does.

**The command line.** `opencode run --format json --standalone` with the session's id, title, model and the `build` agent, always inside Istaryo's sandbox.
Before any start, the Dispatcher refuses a command line of OpenCode's without the sandbox, without `--standalone`, or with `--server`.
`--auto`, which approves everything, stays refused for every client.

**Copies that end with the run.** The run's temp folder holds an OpenCode folder of its own for settings, data, state and cache, mounted where OpenCode looks for the person's.
The settings are a copy without the services' files; a link that leads nowhere is left out.
The sign-ins are exported and imported by OpenCode itself, over standard input, so none is on a command line.
One that has to be renewed is lent without the token that renews it, for as long as it still lasts.
When the one the model needs is over, the run does not start and says to open OpenCode once.
The person's database is never in reach.

**The person's model, or none.** A run uses the `model` in the person's `opencode.json`.
Without one, OpenCode is unavailable, and the reason says what to set.
OpenCode's free models are switched off unless that setting names one, so a title or a subtask does not go to one either.

**Permissions.** The sandbox holds files, commands and their children, so a question about everything of such an action ("ask before any edit") is answered with yes, whether the person or the project asks it.
Every other question stays one, and is turned down: `git push *`, or a tool that sends messages.
What is refused stays refused, and so does OpenCode's own question before reading a `.env` file.
The tools that publish, that make pictures and videos, and that ask the person are refused for every agent.

To hold all of this whatever the rules are and wherever they stand, the run has OpenCode itself list its agents with all their rules (`opencode debug agents`), inside the sandbox and in the worktree, where a project's plugins may run.
Each agent a session can work as or hand work to then gets that whole list again, with the questions answered and the refusals last.
An answer is followed by what earlier rules say about parts of it, such as `rm *` or `.env` files.
The settings go to OpenCode from a file in the run's folder, since such lists can outgrow a command line.

**Istaryo's tools, and no other server of the person's.** Their other MCP servers are switched off in the run: they act with the person's accounts elsewhere, where no sandbox holds them.
Istaryo's server gets the run's conversation in `IMPRINT_CLIENT_SESSION`, since OpenCode names none to its servers, so the claim belongs to that conversation on the Board.

**The tools come first.** The sandbox starts the server, sends it an MCP `ping`, which the protocol allows before anything else, and starts the client once it answers.
Without an answer within a minute, or when the server ends, the client is not started and the log says why.
This holds for every client that runs in the sandbox.

**Availability.** The hourly check tries the sandbox, reads the settings, makes the copies and has OpenCode list its models inside the sandbox.
OpenCode is available when the configured model is among them.
Every step of it has a time limit that ends all that the step started, and the longest is the one that waits for Istaryo's tools.
It then takes its turn like the other clients; unticking it keeps it from being started.

## Rejected alternatives

- **The person's database, read-only or shared.** OpenCode does not start on a database it cannot write. Written from a run, it carries approvals and addresses that the person's own OpenCode follows outside the sandbox.
- **Lend the whole sign-in.** A renewal inside a run can end the person's own.
- **Answer every question with yes, as `--auto` does.** The sandbox does not hold the network, so `git push` and tools that send messages would go through.
- **Leave every question to be turned down.** With "ask before any edit", a common setting, a session could change no file.
- **Add a few rules after the person's.** Tried first: "allow every outside folder" undid a refusal, an answered "ask before reading" opened `.env` files, and an agent's own rules came after the refusals and undid them.
- **OpenCode's `policies`, which no agent's rules undo.** The first one loaded counts, so one in a project's settings outranks the run's, and they do not answer questions.
- **Let OpenCode choose the model.** A session nobody watches would send the project to a provider the person never named.
- **A longer startup time in OpenCode's settings.** It bounds the connection, not the two seconds a model call waits, which are fixed in its source.
- **Have the model wait for its tools.** In the first run from Windows the model was told by its instructions to use them and went looking for another way in.

## Consequences

- A project whose person uses OpenCode with a small model gets that model's work on its Board. It joins the clients in turn as soon as Istaryo is connected to it.
- What the settings file itself holds can be read by the session, such as a key written into it, since OpenCode needs it. A key in OpenCode's sign-in store is in the same position.
- A session that OpenCode refuses outside folders, by the person's rule, cannot use its temp folder through OpenCode's file tools either; commands still can.
- Each check and each start runs OpenCode several times on the person's folders with `--standalone`. Its database then notes when a project was last opened. Settings and sign-ins do not change.
- The conversation of a Dispatched session ends with its temp folder. Its log, with steps, model and tokens, stays.
- The check takes five to ten seconds, once an hour for each place the client is installed, and each start a few seconds more than the session itself.

## Invalidation conditions

- If OpenCode gets a sandbox of its own that lets a commit in a linked worktree through, then compare it with Istaryo's.
- If `opencode run` starts to keep its work in its own process without `--standalone`, then the flag and its check can go.
- If OpenCode prints its settings, sign-ins or agents in another form, then it shows as unavailable with that reason, and `read`, `lend` or `settings` has to follow.
- If OpenCode gets a way to give one session rules of its own that come last, then compare it with repeating every agent's.
- If people need their other MCP servers in Dispatched sessions, then let them name the ones a run may use.
- If OpenCode waits for its servers before the first model call, then the sandbox's wait is still needed for Grok, and has to be judged there.

## Validation

- `tests/test_dispatch_opencode.py`: what is read, what OpenCode decides by its own order of rules, the command lines that are refused, the sign-ins, the log. Three tests run a stand-in for OpenCode through the real sandbox and Istaryo's real server: a Task from Ready to Review, the time limit and a stop, and each reason for being unavailable.
- `tests/test_sandbox.py`, with `sh` as dash and as bash: the client starts once its tools answer, not without them, and no server or shell is left behind, also when the run ends while a server still starts.
- OpenCode 2.5.1 in WSL's Ubuntu 26.04, on a lab project:
  - With a scripted model, a Task went from Ready to Review: claimed, committed under the person's name alone, checkpointed, pushed by Istaryo. `git push` from the session was turned down and the home folder could not be written. A refused key, a stop, the time limit, a missing model and a provider without a sign-in each ended with their reason.
  - With settings that ask before everything, refuse outside folders, and an agent and a project with questions of their own, OpenCode listed for every agent: edits and commands allowed, `git push` and `.env` files asked about, outside folders and the tools named above refused.
  - With a 35B model on a private server, a Task with a fix and a test took 44 seconds.
  - The same from Istaryo on Windows, with OpenCode in WSL and Istaryo's server a Windows program started from the sandbox's outside: the first run started without its tools and was stopped; with the sandbox waiting for them, the next went from Ready to Review.
- The person's settings were compared before and after by checksum: unchanged. In the database one row changed, the time a project was last opened.
- Not verified: a provider with a sign-in through a browser (the lending is tested on entries in OpenCode's format), native Linux outside WSL, and OpenCode 1.
