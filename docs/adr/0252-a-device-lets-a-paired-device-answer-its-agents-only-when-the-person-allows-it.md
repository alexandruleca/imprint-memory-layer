---
title: ADR 0252 — A device lets a paired device answer its agents only when the person allows it
description: Answering an agent's permission prompt or question, messaging it and stopping its Dispatched run from another device go over the live link only when the person, on the agent's own device, has ticked that paired device; off by default, never granted from the asking side, and every remote action says which device sent it.
---

- Status: Amended
- Date: 2026-11-29
- Amended by:
  - [ADR 0507](0507-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md) — proposed: a browser controller paired with this device also acts on its agents, under permissions of its own and with a passkey for each approval; a controller's request a paired device forwards runs under this record's grant to that device and names both
  - [ADR 0510](0510-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md) — proposed: a second switch per paired device, "Let `<device>` start sessions here", off by default and set only on the device that would run the session
- Related: [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) (the live link), [ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md) (answering a prompt from this device's dashboard), [ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md) (messages to an agent), [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) (Dispatched runs and their stop)

## Context

The owner asked on 2026-11-29 to answer other devices' agents "like we do for the local agents".

On this device, the dashboard answers an agent's permission prompt and its choice questions ([ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md)). Allowing a prompt lets the agent run the command, edit the file or fetch the page it asked for. Answering from another device is therefore remote approval of commands on this machine.

Pairing ([ADR 0020](0020-explicit-pairing-and-automatic-workspace-sync.md)) already trusts a device with memories, skills and Board work. But nothing a paired device sends today makes an agent here act at once without the person here.

In the question round, the owner chose "opt-in per device" over three other options:
- questions only remotely;
- any paired device;
- view only.

## Decision

- **A switch per paired device, on the agent's side.** Each device's pair record has "Let `<device>` answer my agents". It is off by default, and the person sets it only on this device: on the Devices page, or on the Agents page under that device's name. It is not synced, and nothing a peer sends can turn it on.
- **It covers every action on this device's agents from that device:**
  - answering a permission prompt (Allow, Allow always, Deny);
  - answering a choice question or a plan;
  - sending the agent a message;
  - stopping a Dispatched run.

  With the switch off, the link refuses each such request and says why. The asking device's page then shows those actions disabled, with "`<device>` doesn't let this device answer its agents".
- **This device checks every request itself.** It checks the switch, that the pair is still active, and that the agent and prompt exist. Only then does it act, through the same code as its own dashboard ([ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md), [ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md)). The asking device's checks are only for its display.
- **Every remote action names its device.** The answer or message carries the asking device's name. The agent's conversation shows "from `<device>`", and a Board comment written for a message says the device too. The agent's own dashboard shows the prompt as answered from that device.
- **Viewing is not covered by the switch.** A device shares the Live reports and conversations of its agents in the workspaces it sends to a paired device, through pairs both devices have on, over the link with it ([ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md), which opens one only between devices that send to each other), as it already shares learned conversations through sync.

The grant is attached to the local pairing record for one workspace. If two devices share more than one workspace, a pair's grant covers only the agents shared through that pair. The link advertises grants with its pair ids. Before acting, the receiving device reads its current pair records and verifies the target against its own Live agents. The authenticated pair supplies the source name. A terminal session's taken remote prompt answers are shown in its trail for up to 24 hours. Hosted sessions keep this attribution in their own conversation record. The Dispatcher's existing stop reason includes the source and appears in the trail and the Task's end-of-run note.

## Rejected alternatives

The owner weighed these on 2026-11-29:

- **Any paired device answers everything.** Pairing is trusted already, but a stolen or compromised paired device would then approve commands here with no step by the person here.
- **Questions only remotely.** It keeps permission prompts local, which is the riskier half, but it still leaves the agent blocked when the person is away from it, which is the problem the owner asked to solve.
- **View only.** It doesn't unblock anything.

## Consequences

- Answering from another device needs one tick, per device, on the device that runs the agents, made before it is needed.
- A device that allows a peer accepts that peer's approvals as its own. "Allow always" adds the rule the agent's client suggested on the agent's device.
- Refused requests cost one frame each and change nothing.
- A peer whose link is older than this record cannot answer, and its page shows the actions disabled.

## Invalidation conditions

- If the owner wants different trust for questions and permissions (questions from any peer, permissions only from some), split the switch in two.
- If pairs gain per-device roles of their own (a phone, a server), tie the switch to a role instead of one device.
- If the agent's client starts recording who approved each call, record the remote device there instead of in Imprint's notes.

## Validation

- A two-process relay test with separate pair stores exercises default refusal with no effects, an allowed answer delivered to the hook, a message copied to the Task, and a Dispatched stop. It checks workspace isolation, revocation and the authenticated source in the trail.
- Playwright covers both local settings surfaces and remote controls in cards, List rows and the conversation panel, including revocation with the panel open.
- On Linux (WSL), an isolated Claude Code 2.1.332 pty used a loopback model fixture to request a harmless Bash command. The first remote answer was refused. After the owning device granted access, the real PermissionRequest hook delivered the answer, the command wrote its test marker and the prompt record named the viewer. This pty check was run on Linux.
- The hosted Cursor extension (T-rehzr) was checked with a stub ACP connection in `tests/test_live_link.py`. Two devices see the hosted record and pending prompts, exercise the host's per-workspace answer grant, and check first-answer behavior and source attribution. Playwright's `live.spec.ts` covers the paired device's hosted prompt controls with a mocked API. A real Cursor session across paired devices was not exercised.
