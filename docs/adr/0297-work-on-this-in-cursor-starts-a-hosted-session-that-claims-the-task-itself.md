---
title: ADR 0297 — Work on this in Cursor starts a hosted session that claims the Task itself
description: A Task card and drawer offer Work on this in Cursor for a Task no live session holds that is neither a Feature nor Done or Cancelled; Imprint checks the same, starts a hosted Cursor session in the Task's project whose first message is the Task's id, title and criteria with how to claim it, holds no claim of its own, and hands a Task assigned to the person over to the session; the simple dashboard's Tasks page offers New Cursor session too.
---

- Status: Amended
- Date: 2026-11-30
- Scope: the person decided where it is offered and that the session takes the claim as any agent does (T-pwc9q, decisions 1 and 11); handing over a Task assigned to the person, and the checks before a start, are this record's defaults, open to the person's objection
- Amends: [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) — a hosted session can start from a Task (Work on this in Cursor), and the simple dashboard's Tasks page offers New Cursor session too
- Amended by:
  - [ADR 0484](0484-hosted-task-sessions-use-linked-worktrees.md) — offer the project's hosted clients on a Task
- Related: [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) (hosted Cursor sessions, which this starts from a Task), [ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md) (claims are the agent session's lease), [ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md) (the Dispatcher claims for a run and passes the token), [ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md) (the person's hand-back unassigns them), [ADR 0217](0217-the-simple-dashboard-lists-the-board-as-tasks.md) (the simple dashboard's Tasks page), Task T-pnh71, design T-pwc9q, Feature T-ner81

## Context

[ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) lets the person start a hosted Cursor session from the Agents page's Live tab with a project and a first message they type. The person also decided (T-pwc9q, 2026-11-30) that a Task card offers **Work on this in Cursor**, starting a hosted session with the Task as its first message, and that "the session takes the Task's claim the way any agent session does, following the imprint-tasks skill" (decision 1); and that the simple dashboard's Tasks page has **New Cursor session** with the same panel (decision 11). Until now the simple dashboard left hosted sessions out (`live.tsx` rendered them only in the advanced one).

What the Board already does decides the rest:

- A claim is a lease held by the agent session that made it, renewed by that session's Imprint server ([ADR 0210](0210-claims-are-leases-held-by-the-agent-session.md), `imprint/tasks/claims.py`). A Task a live session holds is refused; a Stale one is taken over; a Feature cannot be claimed; a Done or Cancelled one must move back first.
- `claim` refuses a Task assigned to `user` ("agents comment on it but do not claim it"), unless the Shepherd's token takes it ([ADR 0271](0271-the-shepherd-hands-back-tasks-the-review-round-limit-stopped-unless-they-need-the-person.md)). Ready for pickup, the person's own hand-back, takes them off it ([ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md)).
- A hosted session's Cursor reaches Imprint through its own MCP server with `IMPRINT_WORKSPACE` set to the dashboard's workspace ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)); Imprint cannot tell which MCP server process or session id that will be before it starts.

## Decision

**Offered where a Task is shown, when a session could take it.** The Board's Task card (its menu) and the Task's drawer, on the Agents page in both dashboards, offer **Work on this in Cursor** for a Task that is not a Feature, is neither Done nor Cancelled, and is held by no live session (a Stale claim is taken over). The drawer closes and the start form opens over the page; once started, the session's panel opens there, on whatever tab the Task was.

**The start form is the Task's.** It shows the Task as its first message (id, title, up to four criteria and how many more), its project and where the session runs there (or why it cannot: no folder on this device, or a folder on Windows outside WSL, and then Start stays off), Model and Mode as for any hosted session, the no-sandbox notice, and an optional note sent after the Task. The project cannot be changed: a session on a Task runs in the Task's project.

**Imprint checks, then starts; the session claims.** `POST /api/agents/hosted` with `task` (and optionally `text`, `model`, `mode`) reads the Task in the dashboard's active workspace, refuses (409) what the form would not offer, then checks the project's place and `agents.hosted_max` before anything changes. The first message is the Task's id and title, its acceptance criteria (cut at 12,000 characters with "and N more: read them on the Task"), and the instruction to follow the imprint-tasks skill with the workspace on every call, claim the Task before anything else (`task_edit(action="claim", task=…, workspace=…)`), stop if the claim is refused, read the Task for its description and comments, checkpoint, and move it to Review when every criterion holds; then the person's note. Imprint holds no claim for the session: Cursor's own session claims, so the claim names it, its own server renews it, and it ends with it as any agent's does.

**A Task assigned to the person is handed over when Cursor gets it.** Agents do not claim the person's Tasks, so `user` comes off its assignees, recorded as the person's change, once Cursor's ACP session has opened and just before the Task is sent as its first message (`sessions.start(before_first=…)`, called holding the session's lock). Until then the person stays on it: a start that fails (Cursor not launched, ended by itself, or `initialize`/`session/new` refused or timed out) or that the person stops first leaves the Task as it was. At the hand-over Imprint reads the Task again and leaves it alone when the Board changed meanwhile: the person no longer on it, or the Task now Done, Cancelled, a Feature or held by a live session. The form says before Start that the person comes off it.

**The session knows its Task.** A hosted session started this way carries `task` (`{id, title}`) in its view and its `data/hosted/<id>.json`; the list and panel name it by the Task until Cursor gives it a title, then show the Task's id beside it.

**The simple dashboard's Tasks page lists hosted sessions.** Live shows **Cursor sessions you started here** with **New Cursor session**, **Open** and **Stop** in both dashboards, with the same form and panel.

## Rejected alternatives

- **Imprint claims the Task for the session and passes the token in the first message, as the Dispatcher does** ([ADR 0220](0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)). It would close the gap between Start and Cursor's claim, but the claim would name a session no MCP server renews: it would go Stalling and Stale unless Cursor took it over, and a Dispatcher-style claim needs the paired devices' confirmation before starting ([ADR 0224](0224-a-dispatched-session-starts-only-after-its-claim-has-reached-the-paired-devices.md)), which a person waiting on a form should not. The person asked for the session to claim "the way any agent session does".
- **Start at once from the card, without a form.** It would skip choosing the model and mode, the no-sandbox notice and the check of where the project runs, which the person sees in every other hosted start ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)).
- **Leave Tasks assigned to the person out.** Those are often the ones the person decides to hand to an agent (a Task the review rounds gave back, a Question they answered); offering it there and then leaving the session refused at its claim would fail in the session, not in the form.
- **The person types the first message, prefilled with the Task.** The claim instruction could be edited away, and the session would then work the Task without holding it; the server builds the message, and the person's words go after it as a note.

## Consequences

- Once the Task is sent, the person is off it whatever the session does next: a session that ends after it got the Task but before claiming leaves the Task unassigned and unclaimed, as a hand-back would ([ADR 0266](0266-ready-for-pickup-hands-a-task-back-to-agents-and-the-dispatchers-counts-start-again.md)). Imprint does not wait for the claim to hand over, since the claim needs the person off the Task first.
- While Cursor starts, the Task's card still shows the person on it.
- Between Start and Cursor's claim, which takes Cursor's start and its first step (opening the ACP session alone took 19 seconds through WSL when [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)'s start timeout was set, per `imprint/hosted/sessions.py`), the Dispatcher or another agent can claim the Task first; the session is then refused and told to stop and say so in the panel.
- The session works in the project's own folder, not in a worktree: a hosted session runs where the project lives ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)), and the repository's own instructions say how it commits.
- Cursor follows the instruction as a model does: Imprint does not verify that the session claimed. The Board shows its claim (client `cursor`) once made.
- A note is at most 4,000 characters; the first message stays within a hosted message's 20,000.
- The simple dashboard now shows hosted sessions on Live, so a person there sees the no-sandbox notice on each.

## Invalidation conditions

- If a hosted session's Imprint server can be identified before it starts (a session id Imprint chooses and Cursor passes on), then Imprint could claim for it at Start and close the gap.
- If agents may claim Tasks assigned to the person, then the hand-over is no longer needed.
- If the person wants the session in a worktree of its own, as Dispatched work is, then the start prepares one first and runs there.

## Validation

- `tests/test_hosted_sessions.py` (`TaskStartTests`, 7 tests, Linux, the fake ACP agent): the first prompt Cursor receives starts with the Task's id and title, lists its criteria, holds the claim call with the workspace and the imprint-tasks skill, and ends with the note, in the Task's project, with `task` in the view and the saved record and no claim on the Board; long criteria are cut to fit; a Done, Cancelled, Feature or live-held Task, an unknown id and an over-long note start nothing; a Stale claim is taken over; a Task assigned to the person stays theirs while Cursor starts and is handed over as the Task is sent, and stays theirs when the launch fails, when the fake Cursor ends by itself before its session opens (no prompt sent), when the device is full, when the person moves the Task to Done while Cursor starts, and when they stop the session before it opens; the API starts on a Task, refuses a Done one (409), and its options name a Task's project without a folder as unavailable with the reason. All pass with the 13 earlier hosted tests.
- Browser tests (`imprint/ui/tests/hosted.spec.ts`) at 1280 and 390 pixels: the Board's card menu offers it for a Ready and a Stale Task and not for a live-held one; the form shows the Task, its criteria, where it runs and the hand-over note, asks the options with the Task's project, and starts with `{task, text, model, mode}`; the panel opens over the Board named by the Task. At 390 pixels: a Done Task's drawer does not offer it; another's does, closes, and a project without a folder here keeps Start off and asks Cursor for no models. The simple dashboard's Tasks page starts a session with New Cursor session and opens its panel, at both widths. The Board, Live, Agents, simple pages, tours, Needs you, History and dashboard-mode specs pass (129 tests).
- Not run: a real `cursor-agent acp` session on a Task, so a real Cursor taking the claim from the first message is unverified; macOS and the Windows desktop app.
