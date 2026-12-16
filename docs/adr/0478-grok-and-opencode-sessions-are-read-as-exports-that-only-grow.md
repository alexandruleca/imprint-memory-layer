---
title: ADR 0478 — Grok's and OpenCode's sessions are read as exports that only grow
description: Both clients keep conversations in SQLite databases, so Istaryo exports each session to a file it only appends to, and learning, Live, the conversation panel and History read that file as they read Claude Code's and Codex's transcripts.
---

- Status: Accepted
- Date: 2026-12-16
- Amends:
  - [ADR 0124](0124-opencode-sessions-are-exported-from-its-database.md) — its export, written anew for every change: it only grows, with a record per thing said or done, and Live, the panel and History read it as well as learning
  - [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) — its clients: Live shows Grok's and OpenCode's sessions too
  - [ADR 0244](0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md) — its clients: both have the panel, which starts over when a session goes on with another conversation
  - [ADR 0446](0446-grok-is-a-client-of-its-own-and-acts-once-beside-claude-code-and-cursor.md) — its known gap: Grok's stored sessions are learned, and its card shows its steps
- Related: [ADR 0037](0037-learn-every-integrated-client-store.md) (learning every client's store), [ADR 0262](0262-live-reads-cursor-transcripts-by-when-their-steps-were-written.md) (a client without a transcript of its own kind on Live), [ADR 0324](0324-each-dispatched-run-gets-a-temp-folder-of-its-own-on-disk.md) (the run's temp folder), [ADR 0447](0447-an-ended-opencode-session-reaches-the-learner-from-wsl-too.md) (a database on a Windows share), [ADR 0455](0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md) and [ADR 0463](0463-dispatched-grok-has-a-home-of-its-own-and-borrows-the-sign-in.md) (the Dispatched runs of both clients), [ADR 0475](0475-the-hook-after-a-tool-call-tells-what-waits-and-replies-stay-clean.md) (how a server learns its conversation)

## Context

Grok's sessions were learned one by one from its Stop hook, and `istaryo learn` read none of those it has stored.
OpenCode's were learned.
On Live, a session of either client was a card with a name and "Idle", without its steps, its model or its tokens; the conversation panel and History had nothing of them.

Claude Code and Codex append each step to a JSONL file, and everything in Istaryo that reads a conversation goes on from the byte where it stopped.
Grok and OpenCode keep theirs in databases.
What that means was recorded from real sessions with a scripted model, Grok 2.0.21 and OpenCode 2.5.1:

- **Grok** has one folder per session, `session.sqlite` and `meta.json` in it. The database holds blobs, and a root that names the messages so far; the running tools are a field of the root. Nothing is written before it is whole. `meta.json` changes with every commit. The transcript Grok's hooks name is written at the end of a turn, without times, tokens or results.
- **OpenCode** has one database for all sessions, and changes rows in place: a text is empty while it streams, a tool's row goes from running to done.
- **One Grok window is one worker process**, which starts Istaryo's server. A lease file per session names the worker that opened it, also after `/new`.
- **One OpenCode service runs in the background** for every terminal, with one Istaryo server per folder. It goes on for days after the last terminal was closed.
- A Dispatched run's database is in the run's temp folder and goes with it.

## Decision

**Each session is exported to a file that only grows** ([`session_log.py`](../../imprint/session_log.py)).
[`grok_sessions.py`](../../imprint/grok_sessions.py) and [`opencode_sessions.py`](../../imprint/opencode_sessions.py) read the databases and give one record for each thing said or done once it is finished, and one when a tool starts.
A record carries a key made of its content or of the client's own ids.
An export adds the records whose key the file does not have, and never changes one.
So the dashboard, the learner and the CLI can each bring the same file up to date and read on from any byte.
An export is in Istaryo's data folder, readable by the person only, and goes once the client has deleted the session.

**Learning, Live, the panel and History read the export.**
The readers of the other clients' transcripts understand its records; none of them opens a database.

**Live finds a session's conversation by what the client itself records** ([`live_stores.py`](../../imprint/live_stores.py)).
For Grok this is the newest lease of a worker above Istaryo's server on a conversation someone has written to, which a subagent's never is; for that, a Grok session's server notes the processes that started it.
Where there is no lease, it is the hook's record nearest the session's start in its folder.
For OpenCode it is the conversation in the server's folder that works, else the one used last.
Others that are at work or were used in the last 15 minutes get a card each, and one not used for longer gets a row in History, since its server does not end with it.

**A card goes by the conversation it shows.**
Both clients tell Istaryo's server whose call it answers ([ADR 0475](0475-the-hook-after-a-tool-call-tells-what-waits-and-replies-stay-clean.md)), and the server's record names the one that called last.
The conversation on screen can be another that has not called yet, after `/new` or beside an older one.
So the card has that conversation's name and Task, and a message to it waits for that conversation, which hears it once it has called Istaryo.
Before the first call in a folder nothing says whose the server is: while more than one OpenCode conversation is open then, the message box of each says so and is off.

**An unchanged session costs one `stat`,** and all sessions are looked at at the same time, because across the WSL share each `stat` takes about 3 ms.
A changed one is read on another thread. A request waits for it 0.15 seconds at most and shows it at the next request otherwise; after a read that took long, the next one waits ten times as long.

**Nothing in a database can hold a reader up.**
The formats are the clients' own, so a session of a shape nobody knows is named in the log and the others are read.
A Dispatched run's commands can write its OpenCode database too, and the Dispatcher waits for that export: only plain tables are read, for 10 seconds and up to 1 GB.
A look that failed is done again from the start, and a line that was cut off is written again, so no step is lost.

**A Dispatched run's conversation is exported when the run ends**, before its temp folder goes ([`dispatched_sessions.py`](../../imprint/dispatched_sessions.py)), and the learner is started on it.
These exports stay, because nothing can make them again.

## Rejected alternatives

- **Read Grok's own transcript, as its Stop hook does.** It is written when a turn ends and has no times, tokens or tool results, so Live could not show a step while it runs and History could show no tokens.
- **Read Grok's `updates.jsonl`.** Its manual describes the file, and 2.0.21 does not write one.
- **`grok export`.** It prints Markdown, without tool results or times, and starts Grok for each session.
- **Let Live read the databases itself.** Each reader would need a second form for these clients, and a database inside a WSL distribution has to be copied for every look.
- **Write the export anew for each change, as before.** A reader would start from the first byte after every step, and the panel's entries would get other ids.
- **Match a Grok session by folder and time alone.** Two windows in one folder could take each other's conversation, and after `/new` the card would stay with the old one.
- **End an OpenCode session when its terminal closes.** Nothing tells Istaryo: the service keeps its server, and the database does not say which terminal shows a conversation.

## Consequences

- `istaryo learn` learns the sessions Grok has stored, here and from WSL profiles. One that the Stop hook had learned keeps its source.
- An export of the former format is written anew once; its source keeps its name.
- A command that runs for long in OpenCode is not shown as waiting for a permission, because OpenCode by default runs commands without asking.
- After `/new` in Grok, the session's row in History has the conversation that was open last. The earlier one is learned, but has no row.
- An OpenCode conversation whose terminal was closed stays on Live for 15 minutes after its last use.
- A session in WSL that works in a Windows folder (`/mnt/c/…`) shows on Live without its steps where Istaryo runs on Windows, because its folder does not say which distribution it is in. `istaryo learn` learns it.
- Live does not know an `XDG_DATA_HOME` or a `GROK_HOME` that is set inside a WSL distribution. `istaryo learn` does, from the registered profile.
- Databases of OpenCode 1 do not say what is finished. Their sessions are learned, with an export written anew each time, and do not show on Live.

## Invalidation conditions

- If Grok or OpenCode writes each step to a file as it happens, then reading that file replaces the export.
- If Grok no longer names the worker in its lease files, or starts MCP servers from another process, then its sessions need another match, such as an id in the server's environment.
- If OpenCode starts one MCP server per conversation, then the further cards and their History rows go. That it names the conversation in a call does not replace them: one that has not called Istaryo would have no card.
- If Live takes more than 50 ms longer for ten idle sessions of these clients, then finding them has to become cheaper.

## Validation

In WSL on 2026-12-16, with Grok 2.0.21 and OpenCode 2.5.1, a scripted model and a data folder of their own:

- `tests/test_grok_sessions.py`, `tests/test_opencode_sessions.py` and `tests/test_live_stores.py` read recordings of real sessions in the states they went through. Their content is made up, and folder names and the machine's details are replaced.
- A Grok terminal and an OpenCode terminal worked side by side. Each card showed its client, project, running command and time, then "Waiting for you"; a question asked with either client's own tool showed with its options. After `/new` the Grok card went on with the new conversation, and a second OpenCode conversation got a card of its own. History had each of them afterwards.
- The same two clients were connected in a disposable WSL home to a Windows runtime of the branch. Live on Windows followed both, `/new` in Grok included, and the Stop hook's learner learned the Grok sessions.
- `istaryo learn` learned 18 sessions in WSL (10 of Grok's, 8 of OpenCode's), and from Windows 22 sessions out of two WSL profiles. Each became one source, and a second run found all of them unchanged.
- A Grok run and an OpenCode run with their folders laid out as the Dispatcher's were ended by the Dispatcher's own code: both conversations were exported within 60 ms, the temp folder was gone, and the learner learned them. The run was not started by the Dispatcher itself.
- **Time on Live, ten idle sessions, five of each client.** In WSL the report took 4.6 ms at the median and 2.0 ms without reading them. On Windows, with all ten in WSL, it took 17 to 21 ms and 4.2 ms without. Looking at them one after another had taken 56 to 63 ms there.

On native Windows, the tests of the new modules pass.
Grok and OpenCode running natively on Windows or macOS were not tried, and neither was OpenCode 1.
