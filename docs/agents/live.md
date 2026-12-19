---
title: Agents Live
---

[`agents_live.py`](../../imprint/agents_live.py) serves `/api/agents/live`.
[`live_transcripts.py`](../../imprint/live_transcripts.py) tails new bytes on demand and labels actions by rule.
[`agent_conversation.py`](../../imprint/agent_conversation.py) reads the conversation panel, and [`agent_messages.py`](../../imprint/agent_messages.py) keeps messages redacted in `agent_activity.sqlite3`.
For paired devices the panel uses the [live link](../sync.md#live-link-between-paired-devices).
[`claude_inbox.py`](../../imprint/claude_inbox.py) handles Claude Code delivery and [`permission_prompts.py`](../../imprint/permission_prompts.py) records pending prompts in `data/prompts/`.
The Agents page (`/agents`) has six tabs, listed as pages under the dashboard's **Forge** tab: **Live** (the first), **Needs you**, **Board**, **Features**, **History** and **Mend**.
The address keeps the open one (`/agents/#live`, `#needs-you`, `#board`, `#features`, `#history`, `#mend`), the page's title names it, and going back in the browser returns to the one before.
The simple dashboard leaves History and [Mend](mend.md) out.
Older `#sessions` addresses open History, a `?task=T-…` link without a tab opens the Task on the Board, and a `?needs=<reason>` link opens Needs you filtered to that reason.
**Live** shows what each agent on this device is doing right now ([ADR 0233](../adr/0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md)), and on each paired device linked to it ([ADR 0251](../adr/0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
It reads Istaryo's session records, the Board, the Dispatcher and the tail of each agent's own transcript every 3 seconds while open, and asks no model.

- A strip counts the agents that need your answer, waiting for you, working, idle and on other devices, linked devices' agents included; a count of none is left out, and clicking a count shows only those agents (**Show every agent** goes back).
  "On other devices" counts linked devices' agents and the Board-derived lines below.
  Beside it are today's tokens per client on this device with their cached share, and each client's rate-limit use, which belongs to the account rather than to one agent.
  **Cards** and **List** switch between a card per agent and a row per agent, kept in this browser.
- **Active projects** and **Idle projects** are two tabs with the number of projects in each.
  Live opens on the active ones: projects with an agent that works, waits for you, needs your answer or holds a Task, on this device or a linked one.
  A project whose agents are all idle is under **Idle projects** (`/agents/?projects=idle#live`), with every agent shown.
  While a count in the strip is chosen, its agents show from every project and the tabs are hidden.
- A card per agent, grouped by project, those that need your answer first, then those waiting for you:
  - its name, client and model, and how long it has run;
  - what it is doing and for how long: Editing *file*, Building, Testing, Running *command*, Reading code, Searching the web, Searching or Saving to Istaryo, Updating the Board, Delegating or Thinking, else Waiting for you (15 minutes after its turn ends), then Idle;
  - the Task it holds, as Working on, Reviewing or Taking over, with its last checkpoint's next step;
  - its context in use (with a bar where the client reports its window, as Codex does), its tokens in one line (all input with its cached share, and output; the split and thinking in the tooltip), and its last three actions.
- Each local session has its own **Remote control** switch on its card and in its conversation panel when available ([ADR 0509](../adr/0509-remote-control-is-a-switch-on-each-agent-session.md)).
  When it is on, the line below the switch says who turned it on (you, the agent or a setting) and how long ago.
  If Istaryo does not know the session's folder, you can see the switch but cannot change it here.
  The switch lasts until the session ends and never appears for a paired device's agents.
- A row in **List** shows the agent, what it is doing (or what it asks you), its Task, its context in use, and **Message**, **Conversation**, its menu and **Stop**, for many agents at a glance.
- An agent **needs your answer** by any of three rules, read from its transcript ([ADR 0246](../adr/0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md)): a choice question it asked is pending (Claude Code's AskUserQuestion or a plan to approve, Codex's request_user_input, Grok's AskQuestion, OpenCode's question), shown with its options and "Answer it in its terminal"; its turn ended on a question, shown as "Asked you something" with the question quoted, until you prompt it again;
  or a shell command, an edit or a web fetch has had no result for a minute, shown as "May be waiting for your permission in its terminal" with the call, which a long test run also triggers since the transcript cannot show a permission prompt.
  Questions are redacted and cut at 300 characters.
  The floating button, the tray and **Needs you** count these agents with those waiting for you.
- **Cursor CLI** sessions read the same way from Cursor's transcripts ([ADR 0262](../adr/0262-live-reads-cursor-transcripts-by-when-their-steps-were-written.md)).
  Cursor writes a step only once its tools have run, so a Cursor card shows Thinking while a turn runs, with the finished steps among its last actions, then Waiting for you.
  It shows no model and no tokens, which Cursor does not record.
  Istaryo pairs Cursor sessions with hook records by folder and start time.
  A paired record stays with its session through disconnect and across midnight while it is still in the matching window.
  A guess made before a session's own record arrives can give way to it.
- **Grok** and **OpenCode** sessions read the same way from an export of their databases ([ADR 0478](../adr/0478-grok-and-opencode-sessions-are-read-as-exports-that-only-grow.md)).
  A question either asks with its own tool shows with its options; it is answered in the terminal.
  After `/new` in Grok the card and the panel go on with the new conversation, and so does the window's remote-control switch.
  OpenCode has one Istaryo server for all conversations in a folder.
  The card shows the one at work, else the one used last, and others at work or used in the last 15 minutes have a card each.
  A message to one of them waits for that conversation, which hears it once it has called Istaryo.
  Until one of them has called Istaryo for the first time, while more than one is open, none takes a message, because nothing says yet which would hear it.
  OpenCode runs commands without asking unless you set it otherwise, so one that runs long is not shown as waiting for your permission.
  Sessions of OpenCode 1 do not show their steps.
- A Claude Code permission prompt or question is answered on the card itself ([ADR 0249](../adr/0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md)): **Allow**, **Allow always** (Claude Code's own suggestion, named below the buttons), **Deny** with an optional reason the agent reads; a question's options, several where it allows, or your own typed answer.
  The terminal still asks too, and the first answer counts; one given in the terminal leaves the card within seconds.
  The conversation panel shows the same controls below the conversation.
  Dispatched sessions and print-mode runs keep deciding as before.
- A Cursor CLI session started in a terminal shows a shell or MCP call Cursor is about to ask about on its card, in its conversation panel and in **Needs you**, for 10 seconds before Cursor's own prompt appears in the terminal ([ADR 0277](../adr/0277-the-dashboard-denies-a-cursor-cli-call-before-cursor-asks-in-its-terminal.md)): **Deny** refuses it, with an optional reason the agent sees, and **Ask in the terminal now** brings Cursor's prompt up at once.
  Allow is given only in the terminal, since Cursor's hooks cannot approve a call; after the 10 seconds the call leaves the dashboard and Cursor asks there as always.
  Calls Cursor runs by itself (allowlisted, sandboxed, Run Everything, Auto-review), print-mode runs and Dispatched sessions are not held.
- A Codex session started in a terminal shows a request Codex is about to ask you to approve (a command outside its sandbox, a patch, an MCP tool) on its card, in its conversation panel and in **Needs you**, for 15 seconds before Codex's own prompt appears in the terminal ([ADR 0515](../adr/0515-the-dashboard-allows-or-denies-a-codex-request-before-codex-asks-in-its-terminal.md)).
  **Allow** lets it run, and **Deny** refuses it, with an optional reason the agent sees; a paired device you let answer your agents has the same two.
  Allow always is given only in the terminal, since Codex's hook cannot add to its rules; after the 15 seconds the request leaves the dashboard and Codex asks there as always.
  The terminal cannot answer during those seconds, but **Esc** there ends the turn and the request leaves the dashboard.
  Requests in `codex exec`, Dispatched runs, the editor extension, subagents and automatic review are not held.
- **Message** writes to any running agent on this device, with or without a Task ([ADR 0245](../adr/0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md)).
  The message is kept redacted with the session on this device and never synced.
  A Claude Code session whose client gave Istaryo its cross-session inbox, and whose transcript Istaryo finds on this device, gets it there within seconds, even mid-turn or idle at its prompt, framed as a message from another session; it counts as delivered once the transcript shows Claude Code queued it.
  A session without an inbox or a transcript, a message the transcript has not shown after 30 seconds (Claude Code held or refused it) or that could not be sent, and every message to another client, is told once [as a comment is](../tasks.md#comments), in most clients after the agent's next tool call: an agent idle at its prompt hears it only once someone types there.
  An agent holding a Task also gets the message there as your comment, already told, so the Task's history and your paired devices see it.
  The card lists your last messages with how far each got: waiting for its next tool call, delivered (as a peer message, after its next tool call, with its next prompt or on its next Istaryo reply), held, refused or failed.
  A message does not answer a permission prompt or close a choice dialog.
- **Conversation** opens a side panel with the agent's whole conversation, read from its client's transcript on this device while the panel is open ([ADR 0244](../adr/0244-an-agents-whole-conversation-shows-in-a-side-panel-while-it-is-open.md)): your prompts and its replies in full, each tool call as one line that opens to its input and result (cut at 2,000 characters), what the client added (another session's message, injected context) folded and named, and no thinking; everything redacted.
  It shows the end first, **Load earlier** reads further back, and every 2.5 seconds it adds the complete lines written since.
  Your messages appear where you sent them with their state, marked **seen** once their text shows up in the transcript, and a box at the bottom sends another.
  Nothing read is kept, synced or sent to a model.
  Claude Code, Codex, Cursor CLI, Grok and OpenCode sessions have it.
  - A **Cursor CLI** session's panel ([ADR 0276](../adr/0276-the-conversation-panel-reads-cursor-cli-sessions-without-tool-results-or-seen-marks.md)) shows your words from Cursor's `<user_query>`, without its `<timestamp>`, and a line at each turn's end, in red with its status when the turn did not succeed.
    Cursor records no tool results, so a tool row opens to its input and says so, and is never shown as running.
    Cursor records no times either: a prompt shows when Cursor says it was sent (to the minute), what Cursor writes while the panel is open shows about when it was written, and the rest shows no time.
    Your messages show their state, but never **seen**: Cursor's transcript does not record the Istaryo reply that told them.
- **Message** and **Conversation** sit on the card's one row of actions; its **⋯** menu has **Open Task**, which opens it in the Board's drawer, and **History**, which opens the session in History.
  **Stop** appears only on a Dispatched session and asks first.
- Agents idle for over 30 minutes (a client left open) are dimmed, and in an active project they fold under one line.
- **Linked devices' agents.** While the page is open, each paired device linked to this one pushes the agents of the workspaces both devices share every 3 seconds, over the pair's encrypted live link ([sync](../sync.md#live-link-between-paired-devices)); each request of the page asks for the next 15 seconds, so the pushes stop within seconds of closing it.
  Each online device that has reported gets a section under its name ("On bedrock"), with the same cards and List rows, grouped by project; a report older than 30 seconds shows nothing.
  Nothing is stored.
  - **Conversation** opens an agent's trail from its own device.
    **Message**, **Stop** and prompt answers in cards, List rows and the conversation are available when that device has granted this device access for the agent's workspace.
    The disabled controls give the reason.
    The **⋯** menu has **Open Task** because the Board syncs.
    History, the floating button and the tray use this device's own agents.
  - **Let `<device>` answer my agents** is off by default.
    Change it in Live beside this device's agents or under **Paired devices** on Devices and sync.
    The switch applies to the workspace named beside it.
    It lets that peer approve commands, answer questions, send messages and stop Dispatched runs here.
    Remote messages name their source in the conversation and the Task copy.
    Remote prompt answers name their source in the trail, for up to 24 hours for terminal sessions.
    A Dispatched stop names its source in the trail, stop reason and Task's end-of-run note. [ADR 0252](../adr/0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)
- **On other devices** lists, from the Board, the holders whose own device has not shown them: a device that is not linked, offline, still to report, or holding a Task in a workspace the link does not share.
  Each line has the agent's name, client, device (by name when linked), Task and next step, and linked devices that are offline are named with when they were last heard.
  It shows with the active projects.
- In the simple dashboard, Live has token figures behind **Details**.
  It has **Sessions you start here** and **New session** too, with the same form and panel ([ADR 0297](../adr/0297-work-on-this-in-cursor-starts-a-hosted-session-that-claims-the-task-itself.md)).
  `istaryo rc start <client> [folder]` opens **New session** on the dashboard with the client, the folder's project and remote control filled in, and the person's Start there starts it; where the terminal holds the dashboard's secret, as in a container, the command starts it itself ([hosted sessions](hosted-cursor.md)).
