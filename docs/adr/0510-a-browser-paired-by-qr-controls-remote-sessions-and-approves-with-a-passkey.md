---
title: ADR 0510 — A browser paired by QR controls remote sessions and approves with a passkey
description: A phone's browser, or any browser, becomes a controller of one device by scanning a QR code with a one-time token valid for 10 minutes and confirming a 6-character code on the device; its key stays non-extractable in the browser, a passkey confirms every Allow, Allow always and session start, it acts under permissions and a workspace scope of its own, the device checks every request, and it is revoked at once or expires after 30 unused days.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md) (would amend it once accepted: who may act on this device's agents from elsewhere: also a browser controller paired with this device, under permissions of its own and with a passkey for each approval; and a controller's request that a paired device forwards runs under ADR 0252's grant to that device and names both), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) (the live link), [ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md) (answering prompts), [ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md) (messages), [ADR 0225](0225-a-running-dispatched-session-stops-when-it-no-longer-holds-its-claim.md) (stopping a Dispatched run), [ADR 0024](0024-enforce-local-service-boundaries.md) and [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md) (the dashboard answers only this device), [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (a key kept in the URL's fragment), [ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md), [ADR 0511](0511-a-controller-reaches-its-device-on-the-relays-remote-channel-which-keeps-nothing.md), [ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md), [ADR 0513](0513-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md), [ADR 0514](0514-remote-sessions-send-encrypted-web-push-when-they-need-the-person-or-finish.md), [threat model](../threat-model.md#remote-control), Feature T-cm4yh, Artifact A-h26zc

## Context

Today only a paired device acts on another device's agents: over the live link, when the agent's device has ticked "Let `<device>` answer my agents" for it ([ADR 0252](0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)).
A paired device is a full Istaryo install, so a phone without Istaryo cannot be one.
The Android app (Feature T-qyb18) will pair as a satellite device and reach agents over the live link, but A-h26zc estimates its MVP at 6 to 9 weeks with the risk of its Chaquopy spike, and it covers neither iOS nor other browsers.
The dashboard API answers only this device ([ADR 0024](0024-enforce-local-service-boundaries.md), [ADR 0355](0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)), so a phone cannot open it.

Approving a prompt from the phone means running a command on the laptop.
ADR 0252 already treats an answer from elsewhere as remote approval of commands.

A page that holds a controller's key must not come from the relay: a relay that serves the page can replace its script and read what the page holds.
The design "Public links open in an independent viewer", in progress on another branch, serves link pages from pinned releases on an origin independent of the relay.

The person decided on 2026-12-19:
- decision 3: build a phone-browser controller, an installable web app served from the independent viewer's origin, in addition to the Android app;
- decision 4: Allow, Allow always and starting a session from a controller each need a passkey (WebAuthn user verification), every time.

## Decision

**A controller is a browser, not a device.**
- A controller is an installable web app in a phone's browser, or any browser.
  It holds no memories, syncs nothing and is not a paired device.
- Its page is served from the independent viewer's origin, never by the relay.
- It pairs with one device, which keeps its record: a name, its ECDH public key, its passkey's public key, its push subscription ([ADR 0514](0514-remote-sessions-send-encrypted-web-push-when-they-need-the-person-or-finish.md)), its permissions and scope, when it was last seen, and whether it is revoked.

**Pairing by QR.**
1. The person opens **Devices → Add a controller**, or runs `istaryo rc pair`, and the device shows a QR code.
   The QR holds the relay's address, the device's id and a one-time token in the URL's fragment, valid for 10 minutes.
   Browsers send no fragment to a server.
2. The phone opens the controller page from the viewer's origin.
   The browser generates a P-256 ECDH key pair, non-extractable, and keeps it in IndexedDB.
3. Both screens show the same 6-character code.
   The pairing is taken only when the browser proves it holds the token: a hello alone leaves the QR valid.
   The person compares the codes, confirms on the device and names the controller.
4. The phone registers a passkey (WebAuthn with user verification: a fingerprint, a face or the phone's PIN) for approvals.
   The device keeps the public key from that registration's authenticator data, and only when the ceremony verified the person.
5. Optionally, the person adds the page to the home screen and allows notifications.

After the confirmation the token opens nothing; access lives in the phone's key.
Only the person pairs a controller, from the dashboard or the CLI.
No MCP tool can ([ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md)).

**A passkey for what runs or starts something.**
- Allow, Allow always and starting a session ([ADR 0513](0513-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md)) each need a WebAuthn assertion with user verification, every time.
- The phone signs the prompt's id and the decision, and the device verifies the signature against the passkey registered at pairing before it acts.
- Deny, messages, prompts and stops need the controller's key alone.
- Whether answering a choice question or a plan needs the passkey is open: decision 4 names Allow, Allow always and starting a session.

**Permissions and a scope per controller.**
- Each controller holds permissions by action:
  - `see`: the switched-on sessions and their conversations;
  - `write`: messages and prompts;
  - `approve`: answers to permission prompts and questions;
  - `stop`: stopping a turn or a Dispatched run;
  - `start`: new sessions ([ADR 0513](0513-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md)).
- It sees only the sessions with remote control on ([ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md)) in the workspaces the person scoped it to.
- A new controller holds `see`, `write`, `approve` and `stop`; `start` is off until the person turns it on, since it needs another device's grant ([ADR 0513](0513-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md)).

**The device checks every request.**
- A remote host in the dashboard server takes the controller's requests from the relay ([ADR 0511](0511-a-controller-reaches-its-device-on-the-relays-remote-channel-which-keeps-nothing.md)).
- For each one it checks that the controller is known, not revoked and not expired, that it holds the permission, that the session's switch is on and its workspace in scope, that the prompt still waits, and, where needed, the passkey's signature.
- Only then does it act, through the same code as Live and the conversation panel ([ADR 0249](0249-the-person-answers-claude-codes-permission-prompts-and-questions-from-the-dashboard.md), [ADR 0245](0245-the-persons-messages-reach-an-agent-session-through-its-inbox-or-its-next-imprint-call.md)).
  What the controller checks serves only its display, as on a paired device.
- The dashboard API stays on loopback: the remote host calls that code inside the server.
- It reuses the live link's handlers for `watch`, `live`, `trail`, `message`, `answer` and `stop`, and adds `prompt` and `cancel` ([ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)), `start` ([ADR 0513](0513-a-controller-or-paired-device-starts-a-session-on-a-device-that-lets-it.md)) and `push` ([ADR 0514](0514-remote-sessions-send-encrypted-web-push-when-they-need-the-person-or-finish.md)).
  It does not serve `claim` to a controller.
- What it sends is redacted at the source by the existing readers of Live and of the conversation.

**Every action names its controller**, in the conversation, on the Task and in the history, as ADR 0252 names a device.

**Revocation and expiry.**
- **Devices → Controllers** lists the controllers, and Revoke takes effect at once: the device stops announcing the controller on the relay and refuses its requests.
- A controller unused for 30 days expires.
- A revoked or expired controller pairs again with the same browser key, when the person confirms a new pairing. A controller that is still usable is not paired twice.
- `istaryo rc controllers` and `istaryo rc revoke` do the same from the CLI.

**Sessions on the person's other devices.**
- A controller pairs with one device.
  To reach a session on another of the person's devices, its device forwards the request over the live link ([ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
- The forwarding device checks the controller as above.
  The other device acts only when it has granted the forwarding device ADR 0252's switch and the session's own switch is on.
- The action names both, for example "Alex's Pixel, via Northrend".
- What paired devices see and do for themselves stays as ADR 0252 has it.

## Rejected alternatives

A-h26zc weighed these across its versions; the first three were the person's decisions 3 and 4 on 2026-12-19:

- **Only paired Istaryo devices, as today.** A phone would need Istaryo installed; what was missing is a way in from a phone without it.
- **Reach agents from the phone only through the Android app, or wait for it and let it embed the controller.** The first version of the plan had the app embed it later; the third asked whether the app alone was enough. The app is a paired satellite on the live link and needs neither `/_remote` nor controller pairing. The browser controller comes weeks earlier (2 to 3 weeks after the switch, against 6 to 9 for the app's MVP), covers iOS, any browser and people who do not install an APK, and costs little to keep, since its handlers are the live link's and only the transport differs.
- **A passkey once every 15 minutes, or none** (decision 4). Every time was chosen, so a key stolen from the browser is not enough to approve. Claude Code's Trusted Devices is optional.
- **Trust from an account login**, as Claude Code's Remote Control has with claude.ai. Istaryo has no account; trust comes from pairing with the same code on both screens.
- **The relay serves the controller page.** A compromised relay could then deliver a script that steals the key; the independent viewer serves pinned releases instead.

## Consequences

- A phone without Istaryo reaches the person's agents after one pairing, with no account and no open port.
- The Android app is unaffected: it stays a paired device on the live link, under ADR 0252.
- A controller with `write` sends prompts without a passkey, and to a remote-ready session a prompt is the person's turn ([ADR 0512](0512-istaryo-hosts-claude-code-and-codex-so-every-client-can-run-remote-ready.md)).
  An agent may then do whatever its client allows without asking.
- The passkey proves the person was present when it signed; it does not prove what the page showed them.
  The viewer's code stays trusted ([threat model](../threat-model.md#remote-control)).
- A non-extractable key in IndexedDB and a passkey are both bound to an origin, so the controller page needs one stable origin on the viewer's domain; which name it takes is open.
  A browser that clears the site's data loses its key and is paired again.
- On iOS, notifications reach only a page added to the home screen.
- The scanning browser reaches the device on the relay by the hash of the QR's token, which the device announces until a browser takes it.
  The code is derived with the join's keys from an ECDH exchange that the token joins, so a relay that knows only the hash cannot sit between the two ([sync](../sync.md#remote-control-channel)).
- The passkey is registered once, within 10 minutes of the confirmation, and never replaced: whoever holds a controller's key alone cannot swap in a passkey of their own, and a lost passkey means pairing again.

## Invalidation conditions

- If a supported browser lets a page's script export a non-extractable key, a stolen page could copy the key away, and which actions need the passkey reopens.
- If WebAuthn with user verification does not work on the viewer's origin in a supported phone browser, how an Allow is confirmed reopens.
- If the independent viewer cannot be deployed, controllers wait for it: the relay does not serve their page instead.
- If the person wants approvals without a passkey every time, decision 4 reopens.

## Validation

Proposed.
Remote control 06 (Task T-d286x) built pairing, the remote host, **Devices → Controllers** and `istaryo rc pair`, `controllers` and `revoke`.
[`test_remote_host.py`](../../tests/test_remote_host.py) runs them over the relay built from the checkout, with a browser and a software passkey in Python: the token works once and for 10 minutes, pairing waits for the code, a controller sees only switched-on sessions in its workspaces, a revoked one is cut off at once, and Allow reaches the permission hook only with a valid passkey, naming the controller.
Remote control 02 (Task T-wwn1c) checks WebAuthn on the viewer's origin, 07 (Task T-ykma5) builds the controller page, and 10 (Task T-x8ysj) the forwarding to other devices.
