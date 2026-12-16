---
title: ADR 0464 — Hosted Grok and OpenCode run in Istaryo's sandbox and keep only the conversation
description: The dashboard starts Grok and OpenCode over ACP as it does Cursor, each only inside Istaryo's sandbox with a folder of its own; what they ask reaches the person in their own words, and when a session ends only its conversation stays, so that no copy of a sign-in does.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: hosted sessions on Linux and in WSL, seen with Grok 2.0.21 and OpenCode 2.5.1. macOS (T-g6hp6) and sessions started from a Task are not decided here.
- Amends:
  - [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) — its one client: Grok and OpenCode are hosted too, and the person chooses among those found where the project lives
  - [ADR 0281](0281-a-hosted-sessions-requests-and-questions-wait-in-the-prompt-store-with-cursors-own-choices.md) — its "Always allow": one that ends with the session is offered in the client's words, without an allowlist entry
  - [ADR 0283](0283-hosted-cursor-sessions-show-on-live-and-history-close-when-idle-and-reopen.md) — its "Reopen": a Grok or OpenCode session can be reopened for 30 days
- Related: [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) (Istaryo's sandbox), [ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) (where the two are started at all), [ADR 0455](0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md) and [ADR 0463](0463-dispatched-grok-has-a-home-of-its-own-and-borrows-the-sign-in.md) (their Dispatched sessions, whose settings and sign-ins these share), [ADR 0322](0322-a-hosted-cursor-session-runs-inside-cursors-own-sandbox-helper.md) (what confines Cursor), [ADR 0324](0324-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md) (the folders under `~/.imprint/tmp`), Task T-533de, Feature T-xyt5y

## Context

The Agents page starts Cursor sessions over ACP ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)). The person asked for Grok and OpenCode to work everywhere Cursor does. Istaryo starts both only where its sandbox holds ([ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md)).

Seen on 2026-12-16 in WSL (Ubuntu 26.04), with lab settings and a scripted model:

- **Both speak ACP inside the sandbox.** `grok agent --no-leader stdio` and `opencode acp` open a session, take messages, ask for permissions, change model and mode, and load an earlier session. `opencode acp` refuses `--standalone` and starts a server of its own inside the sandbox.
- **Each asks in its own way.** Grok's question and its finished plan are requests of its own (`_x.ai/ask_user_question`, `_x.ai/exit_plan_mode`). OpenCode has no way to show its question tool over ACP.
- **"Always" ends with the session.** Neither writes it where another session reads it. After reopening, both ask again.
- **What a session leaves behind holds sign-ins.** Grok keeps a conversation in `sessions/` and its model in its daemon's `data.sqlite`; without that file it goes on with another model and says so. OpenCode keeps everything in one database, with the sign-ins it was lent. After `opencode auth logout`, the text of the key was still in the file.
- **OpenCode can hand a conversation over.** `opencode session export` prints it as JSON, and `opencode session import` followed by `session/load` in a fresh folder continues it.
- **A main checkout's git folder is read-only in the sandbox.** The session edits there but cannot commit. In a linked worktree it can, unless the branch has no folder of its own in `refs/heads`, where `main` lies too.
- **Preparing OpenCode takes time:** about 6 s, and 13 s while other work keeps the computer busy.

## Decision

**The person chooses the client.** The start form asks which of the three are installed where the project lives. One is named, two or three are a choice, and one that cannot run there is off, with the reason. Models and modes are each client's own. Where the settings name no model, the form has the person choose one.

**Grok and OpenCode run only inside Istaryo's sandbox.** It is checked at each start, and a session does not start where it does not hold. There is no start without it, unlike Cursor's. The notice says what it hides, what stays open (API keys in environment variables too), whether the session can commit, and whether it has Istaryo's tools, which a WSL distribution that Istaryo is not connected in does not give it.

**They get their Dispatched sessions' settings, with the person there to ask.** What the person's rules have OpenCode ask, it asks. Grok takes the person's permission mode where that asks, and its reviewer (`auto`) otherwise, so a setting that approves everything does not count here. Pictures, videos and artifacts ask in OpenCode and are off in Grok. Only Istaryo's MCP server is connected, through the sandbox's pipes, and it knows the session as `hosted-<id>`, also after it is reopened.

**Requests keep the client's words and meaning.** A model or mode the person chose is asked for even where the client does not say which it is on, so a client that cannot work so says why instead of starting otherwise. An "always" that ends with the session says so and names no allowlist entry. Grok's plan shows in the conversation, with **Start building**, **Change it** and **Drop it**; closing the question or ending the turn never approves it.

**A session works in a folder of its own, and only the conversation outlives it.** The folder is `~/.imprint/tmp/<id>`. When the session ends, everything goes but, for Grok, its `sessions/` folders and the daemon's `data.sqlite`, and for OpenCode `conversation.json`, the export. The agent could write there, so nothing in the folder is run or read outside the sandbox, and no path that leads through a link is kept. When putting it away fails, the whole folder goes, and one that cannot be removed is tried again every hour. A session is ended once, by whoever asks first, so that nothing puts its folder away twice. OpenCode exports with nothing else of the session in the folder, and what it prints is read up to 64 MB. The folder goes in any case 30 days after the session ended; History still has Istaryo's own record of the conversation.

**A session ends with its sign-in.** Two minutes before the sign-in of its model is over, Istaryo closes the session and says how to go on. A renewal that Grok made inside would be lost to the person ([ADR 0463](0463-dispatched-grok-has-a-home-of-its-own-and-borrows-the-sign-in.md)), and OpenCode gets no token to renew one with ([ADR 0455](0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md)). An API key has no such end.

## Rejected alternatives

- **Keep OpenCode's database after signing out in it.** Tried: the key's text stays in the file.
- **Keep the whole folder for reopening.** It holds copies of settings with keys in them and, for OpenCode, the lent sign-in.
- **Delete the folder at the end and give up reopening.** Cursor's sessions can be reopened, and a session that closes by itself after two hours would be lost.
- **Run them without a sandbox where it does not hold, with a notice, as Cursor.** Their own permission questions do not hold what a command does once it runs, and [ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) already rules it out.
- **Let the session write a main checkout's git folder.** Hooks and configuration in there run outside the sandbox later, with the person's rights.
- **Start at once and prepare in the background.** A start that then fails has lost the message the person typed. Now the form waits, says that it is preparing, and keeps the message when the start fails.
- **Show OpenCode's question tool as a permission request.** The request carries neither the question nor its options. With the tool off, OpenCode asks in its reply.

## Consequences

- A session in a main checkout, or on a branch whose name has no slash, cannot commit. Whoever wants that opens it in a linked worktree, or commits themselves.
- Files outside the project can be read and the network is open, so what a session reads it can also send. Key files and sign-ins are hidden, except the one the agent itself uses. An API key in an environment variable is not, since a client's own provider may need it.
- A session lasts at most as long as the sign-in, and one of Grok's whose sign-in ends within 15 minutes does not start.
- After reopening, the person is asked again for what they always allowed.
- "Work on this" on a Task stays Cursor's. A Task's session has to commit, which needs a worktree of its own.
- Starting takes 5 to 15 seconds.

## Invalidation conditions

- If OpenCode gets a sign-out that leaves no text of the key behind, or keeps conversations apart from sign-ins, then keep its store and drop the export.
- If OpenCode shows its question tool over ACP, then switch it on and show it as Cursor's and Grok's.
- If a release of either ignores the settings that hold a session, or no longer runs inside the sandbox, then it is not offered until that is solved.
- If people often need commits from hosted sessions, then start them in a worktree of their own.

## Validation

- `tests/test_hosted_inside.py`: what each client is asked and answers, with calls and requests recorded from the real ones; what stays of a folder, with links in every place; and whole sessions with stand-ins in the real sandbox: what can be reached, permissions, questions, a plan, stop, what is left, reopening, a server that ended early, a client that exits as it is reopened, a stop while a session starts, a folder that cannot be removed, a failed reopening, and the end of the 30 days. `imprint/ui/tests/hosted.spec.ts`: the form with one, two and three clients at 360 and 1280 px.
- Grok 2.0.21 and OpenCode 2.5.1 through the dashboard's API in WSL: a message, permissions answered once, always and no, Istaryo's tools, a question and a plan of Grok's, its Ask mode, stop without a process left, reopening with the model and the conversation kept.
- The same from Istaryo on Windows with both clients in WSL, without the question and the plan.
- Not verified: a session with the person's own sign-in and a model of xAI's, the end of a real sign-in during a session, and native Linux outside WSL.
