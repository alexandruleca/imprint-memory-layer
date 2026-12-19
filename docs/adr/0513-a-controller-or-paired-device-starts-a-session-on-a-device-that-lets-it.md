---
title: ADR 0513 — A controller or paired device starts a session on a device that lets it
description: From a controller or a paired device the person starts a new remote-ready session on any connected device of theirs, in a known project or in a fresh git repository under `remote.ideas_dir`, choosing the client and the first prompt; another device must first grant "Let <device> start sessions here", off by default and set only on that device, and a controller confirms each start with a passkey.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (would amend it once accepted: a second switch per paired device, "Let `<device>` start sessions here", off by default and set only on the device that would run the session, beside the switch for answering, as ADR 0252's invalidation conditions foresee splitting it), [ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md) (hosted sessions and `agents.hosted_max`), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (agents start no session), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) (the live link), [ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md), [ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md), [ADR 0511](0511-a-controller-reaches-its-device-on-the-relays-remote-channel-which-keeps-nothing.md), [ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md), [hosted sessions](../agents/hosted-cursor.md), [threat model](../threat-model.md#remote-control), Feature T-cm4yh, Artifact A-h26zc

## Context

A hosted session starts from the dashboard of the device that runs it ([ADR 0278](0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)), or from the **New session** that `istaryo rc start` in its terminal fills in there ([ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)).
Its form offers the projects that device knows a folder for.
When nothing runs and the person has an idea away from the computer, there is no session to control and often no folder for the idea yet.

A-h26zc lists new sessions from the phone among what Istaryo copies from Claude Code's remote control.
The person decided on 2026-12-19 (decision 8) that from a controller they can also start a new remote session on any connected device of theirs, in a known project or in a new idea folder.
Decision 4 has a controller confirm each start with a passkey.

Starting a session puts a new agent to work on a device.
ADR 0252's switch lets a paired device answer, message and stop the agents of the device that grants it; it covers no start.
Its invalidation conditions foresee splitting that switch when the person wants different trust for different actions.

## Decision

**Who can start, and where.**
- A controller with the `start` permission ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)), or a paired device, the Android app included, can start a new session on any of the person's connected devices.
- On the device a controller is paired with, the controller's `start` permission and its passkey are what is checked.
- Any other device must first grant **Let `<device>` start sessions here** to the device the request comes from: the paired device itself, or the device that forwards a controller's request ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
  - It is off by default.
  - The person sets it only on the device that would run the session, as ADR 0252's switch.
  - It is not synced, and nothing a peer sends can turn it on.
  - It is separate from "Let `<device>` answer my agents": either can be on without the other.
- A new operation, `start`, carries the request, on the live link and on `/_remote` ([ADR 0511](0511-a-controller-reaches-its-device-on-the-relays-remote-channel-which-keeps-nothing.md)).

**What the person chooses.**
1. The device.
2. Where the agent works: a project that device knows, or a **new idea**.
   A new idea is a new folder under `remote.ideas_dir`, by default `~/istaryo-ideas`, made a fresh git repository and named by the date and a slug of the idea's text.
3. The client, among those installed there (all five once Remote control 08 lands), its mode and model, and the first prompt.
4. From a controller, a passkey confirms the start, every time.

**What starts.**
- A hosted, remote-ready session ([ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)) with its remote-control switch on ([ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md)), which opens on the controller or device that asked.
- The device that runs it checks the request itself: the grant or the controller's permission and passkey, the project, the client, and `agents.hosted_max`.
- The session names who started it, as every remote action names its source.
- No agent can use `start`: no MCP tool starts a session, and a Dispatched session starts none ([ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md)).

**Open.**
Remote control 11 (Task T-2vxtz) settles these:
- the exact form of an idea folder's name, and what happens when one already exists;
- which workspace and project an idea folder belongs to;
- which projects a device offers a controller or paired device to choose from.

## Rejected alternatives

- **New sessions only in folders the person made available beforehand.** The third version of A-h26zc proposed it. The fourth replaced it with a known project or a new idea folder, so a session can start when nothing runs and no folder exists for the idea yet.
- **Letting ADR 0252's switch for answering cover starts too.** The Feature's plan splits it instead, as ADR 0252's invalidation conditions foresee: letting a device answer an agent here does not let it start new ones.

## Consequences

- The person can start work from the phone on any of their devices that allows it, in a project or from an idea.
- A device that grants start accepts new agents from that peer, working under the client's own permission checks and answered as any hosted session is.
- Idea folders gather under `remote.ideas_dir`; the design does not say when they are removed.
- The device that runs the session must have its dashboard server running, as for every hosted session.

## Invalidation conditions

- If the person wants agents to start sessions on other devices, this record and [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) reopen.
- If pairs gain roles of their own (a phone, a server), the start grant follows the role, as ADR 0252's switch would.
- If idea folders must live inside existing projects or workspaces rather than in one folder per device, `remote.ideas_dir` is revisited.

## Validation

Proposed: nothing is built yet.
Remote control 11 (Task T-2vxtz) builds it after Remote control 08, 09 and 10.
