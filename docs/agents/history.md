---
title: Agents History
---

History reads a finished session's model and token counts once and saves them in the session ledger.
Every AI client that uses Istaryo starts its own MCP server, and each one is a session here ([ADR 0117](../adr/0117-the-dashboard-shows-each-agent-session-and-its-calls.md)).
A session that used the Board shows the name its agent chose, which **Rename** in its panel changes ([ADR 0216](../adr/0216-agents-choose-their-own-names.md)).

- **Clients** totals every recorded session by client: sessions, how many run now, calls, errors and last activity, one compact button each.
  Clicking a client shows only its sessions; clicking it again shows all.
  On a phone the clients scroll sideways.
- Sessions under a minute that called nothing and have no agent name, such as a hook or a command that started Istaryo's server and left, are left out of History; **Show empty sessions** (kept in this browser) shows them.
  Running sessions always show, and so does a Grok session in which you said something.
- **Filter** narrows the sessions to a folder, client or workspace name; Escape clears it.
- **Running now** keeps connected sessions on top, with a pulsing dot, how long each has run and when it last called a tool.
- **Searching first**, once a client got the short rules block, shows for each such client the share of its sessions that searched Istaryo first in the 14 days before and after the switch, and what Istaryo decided: still measuring (with the date it compares), the short block kept, or the full block restored.
  A restore is also told once in a toast on any page ([ADR 0214](../adr/0214-the-rules-block-shrinks-to-a-stub-once-agents-keep-searching-first.md)).
- **History** lists finished sessions by when they were last active, under Today, Yesterday, This week, Last week, This month, Last month and then each earlier month, in this computer's time zone and week.
  Each heading counts its sessions and stays at the top while its sessions scroll.
  A row shows the agent's name, the folder, client, model, calls, errors, how long the session ran, its tokens, a Dispatched run's outcome, the Tasks it claimed (each opens in the Board's drawer; past six, the rest under **+N more**) and **Read its conversation** once Istaryo has learned it.
  A finished session's model and tokens are read once from its transcript, the first time History shows it, and kept; one whose transcript is gone shows none.
  OpenCode keeps one Istaryo server for all conversations in a folder, so each conversation has a row of its own 15 minutes after it was last used, or once the server ends ([ADR 0467](../adr/0467-grok-and-opencode-sessions-are-read-as-exports-that-only-grow.md)).
  A Grok window's row has the conversation that was open last.
  History reserves running sessions’ transcripts first and considers a finished session’s inferred match only within its lifespan, with up to a minute of allowance for timestamp rounding at the end.
  Times are short within a group and full on hover.
  **Project** and **Agent** filter the list along with the client buttons and the text filter.
- The history loads 50 sessions at a time: the next page loads when the end of the list scrolls into view, or with **Load older sessions**.
  The page refreshes the newest sessions every 3 seconds without dropping pages already loaded or moving the list ([ADR 0151](../adr/0151-agent-sessions-page-by-last-activity-with-a-cursor.md)).
- A session opens a panel with its totals, folder, workspace, times and process, and its tool calls, newest first, with shortened and redacted arguments, errors, duration and time; calls from more than one day are grouped the same way.
  A running session's calls update live, and older calls load 100 at a time.
