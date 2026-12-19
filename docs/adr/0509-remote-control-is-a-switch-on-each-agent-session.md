---
title: ADR 0509 — Remote control is a switch on each agent session
description: Each agent session has a remote-control switch, kept on its device and never synced, which the person sets from Live or `istaryo rc` and the agent may set for its own session through a new core MCP tool that returns no secret; a controller sees only sessions with it on, paired devices keep today's view, and the switch ends with its session.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0117](0117-the-dashboard-shows-each-agent-session-and-its-calls.md) (each session records itself in `agent_activity.sqlite3`), [ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md) (Live), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) and [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (what paired devices see and do, unchanged), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (Dispatched sessions), [ADR 0393](0393-coding-client-mcp-sessions-can-use-a-core-tool-profile.md), [ADR 0401](0401-coding-client-mcp-sessions-default-to-the-core-tool-profile.md) and [ADR 0410](0410-agents-publish-artifacts-through-two-core-mcp-tools.md) (the core tool profile), [ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md) (controllers), [ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md) (remote-ready sessions), [threat model](../threat-model.md#remote-control), Feature T-cm4yh, Artifact A-h26zc

## Context

On 2026-12-19 the person asked for a remote control like Claude Code's `/remote-control`, for every client connected to Istaryo: Claude Code, Codex, Cursor, Grok and OpenCode (Feature T-cm4yh).
The design, with the alternatives weighed and the person's eight decisions, is Artifact A-h26zc, version 4.

Claude Code turns its Remote Control on per session (`/remote-control`, `/rc`) or for every session (`remoteControlAtStartup`).
Istaryo already knows every agent session on its device: each client's MCP server records itself in `data/agent_activity.sqlite3` ([ADR 0117](0117-the-dashboard-shows-each-agent-session-and-its-calls.md)), and Live reads what each one is doing ([ADR 0233](0233-live-reads-running-agents-from-local-records-and-transcripts-without-a-model.md)).
Paired devices already see each other's agents over the live link ([ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md)) and act on them when the agent's device grants it ([ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)).

A controller is a browser the person pairs with a device, not a paired device ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
Something has to say which sessions it may see.
An agent can be steered by text it reads ([threat model](../threat-model.md#what-istaryo-does-not-protect-against)), so nothing an agent can switch may give access to anyone new.

The person decided on 2026-12-19:
- decision 1: the scope is every connected client, and an agent controlling another agent is out of scope;
- decision 2: the person turns remote control on per session, from Live or `istaryo rc`, and the agent may turn it on for its own session through MCP;
- decision 7: that MCP access is a new core tool, the 13th, rather than an action on `device_context`;
- decision 8: a controller sees only the sessions with remote control on, and paired devices keep today's view.

## Decision

**A switch per session.**
- Each agent session on a device has a remote-control switch.
- It is kept with the session in `agent_activity.sqlite3`, with who turned it on and when, and it is never synced.
- It ends with its session and never passes to another session.
- A controller sees only the sessions whose switch is on, in the workspaces it is scoped to ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
- Paired devices keep today's view and actions: the switch changes nothing they see or may do ([ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md), [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)).

**The person sets it on Live and in a terminal.**
- Live has a **Remote control** switch on the session's card and in its conversation panel.
  Below it, Live says who turned it on, for example "turned on by the agent, at your request, 3 min ago".
- `istaryo rc` lists the sessions of the current folder with their switches, and `istaryo rc on` and `istaryo rc off` set one.
  With one running session in the folder, the API selects it.
  With several, both actions require the session id or a unique prefix.
  An exact id wins, and an ambiguous choice returns the list of sessions without changing any switch.
  The dashboard sends the id with the folder and authenticates a change as the person ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)).
  `istaryo rc` acts as the person, as `istaryo tasks` does: it writes this device's own store, which a process able to write the data folder could change anyway, so it gives an agent no reach its shell lacks, and it is refused in a Dispatched run.
  `istaryo rc start` fills in **New session** on the dashboard, and the person's Start there starts the session ([ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)).

**The agent sets it for its own session only.**
- A new core MCP tool, `remote_control`, takes the actions `on`, `off` and `status`.
- It acts only on the session that calls it, never on another session.
- It returns no link, token, key or address, and it pairs nothing.
- It is refused in a Dispatched run (`IMPRINT_DISPATCH_RUN` set).
- It is the 13th tool of the core profile and is in the full profile too.
- A built-in skill, `/istaryo-rc`, which `istaryo connect` installs in every client, has the agent call it, so "turn on remote control" works from inside any client.

**Defaults for new sessions.**
- `remote.sessions` takes `off`, `hosted` or `all`, and is `off` by default.
  With `hosted`, the sessions Istaryo hosts start with the switch on.
  With `all`, every interactive session does, terminal sessions included.
- `remote.dispatched` takes `off` or `on` and defaults to `off`.
  It alone sets the initial switch for Dispatched runs, so a person who chooses `all` for interactive sessions still opts in separately to exposing unattended runs.
- The switch records `setting`, `person` or `agent` and the time it turned on.
  Turning it on again preserves both, and turning it off clears both.
- A session that `istaryo rc start` or a controller starts has its switch on from the start ([ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md), [ADR 0513](0513-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md)).

**The switch grants nothing.**
Turning it on exposes the session only to controllers the person has already paired.
Pairing a controller is the person's own act, from the dashboard or the CLI, confirmed on the device's screen ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
With no controller paired, the switch exposes nothing.

## Rejected alternatives

The person weighed these on 2026-12-19 (A-h26zc, "Decizii"):

- **Only the person turns it on, from the dashboard and the CLI** (decision 2). Letting the agent turn it on for itself was chosen because the switch exposes the session only to controllers the person already paired. It also lets the person ask from inside the session, as `/remote-control` does in Claude Code.
- **An action on `device_context` instead of a new tool** (decision 7). A tool of its own was chosen for clarity.
- **A controller sees the whole workspace, read-only** (decision 8). Showing only the sessions with the switch on follows Claude Code, and paired devices stay as they are.
- **An agent controlling another agent** (decision 1). Out of scope: the tool never acts on another session.

## Consequences

- The core profile grows from 12 tools to 13, so every coding session that uses it receives one more schema.
- Live and the conversation panel gain the switch and the line saying who turned it on.
- An agent can expose its own conversation to the person's controllers while the person is away; it cannot reach anyone else, and Live names the agent as the one that turned it on.
- A terminal session that is switched on gets only what its client allows a controller to do; full control needs a remote-ready session ([ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)).
- Conversations that one MCP process serves at the same time, as a shared OpenCode server does, have independent switches once the client identifies them.
  A client that answers one conversation at a time keeps one switch for its window: after Grok's `/new` the card goes on with the new conversation ([ADR 0478](0478-grok-and-opencode-sessions-are-read-as-exports-that-only-grow.md)), and the switch moves with it, on or off.
  A hosted session and its MCP bridge share one switch.

## Invalidation conditions

- If an agent can turn the switch on for another session, or obtain a link, token or key through any tool, this record is breached and the tool is withdrawn until that is fixed.
- If the person wants a controller to see sessions with the switch off, decision 8 reopens.
- If agents controlling other agents comes into scope, a new record decides how one agent may reach another's switch.

## Validation

The Python part of Remote control 03 (Task T-cz49p) implements the switch, tool, skill and local API.
`tests/test_remote_control.py` covers client isolation, defaults, lifetime, sync exclusion, skill installation and authenticated selection, and `tests/test_mcp_contract.py`, `tests/test_mcp_core_guidance.py` and `tests/test_recall.py` check the profiles.
`imprint/ui/tests/live-remote-control.spec.ts` checks the Live card and conversation panel against mocked API responses at 1280 and 390 pixels, including attribution, authenticated changes, errors and paired devices.
`cmd/rc_test.go` checks the arguments `istaryo rc` takes, and `tests/test_cli_rc.py` lists sessions with who and when, sets the only session, refuses an ambiguous or unknown choice without changing a switch, selects by unique prefix, starts a hosted Cursor session with its switch on through a loopback dashboard where the terminal holds the secret, leaves a start request for the dashboard's **New session** when it has none, and refuses Claude Code and Codex until Remote control 08.
Controller access still needs validation.
