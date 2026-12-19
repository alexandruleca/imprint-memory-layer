---
title: ADR 0514 — Remote sessions send encrypted Web Push when they need the person or finish
description: For sessions with remote control on, the device sends "needs you" and "finished" events to its controllers' browser push endpoints as Web Push encrypted with RFC 8291 and signed with VAPID keys of the device's own, through the sender shared with Task T-qb5tt; push services see the endpoint, timing, size and urgency of each message, never its content.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md) (the switch), [ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md) (controllers and their records), [ADR 0246](0246-live-tells-which-agents-need-the-persons-answer-by-three-rules.md) (when a session needs the person), [ADR 0241](0241-a-needs-you-list-shows-what-waits-for-the-person.md) (Needs you), [threat model](../threat-model.md#remote-control), Feature T-cm4yh, Feature T-qyb18, Task T-qb5tt, Artifact A-h26zc

## Context

A controller is a web page ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
While it is closed it learns nothing, so an agent waiting for an Allow waits until the person happens to look.
A-h26zc lists push when the agent needs the person or finishes among what Istaryo copies from Claude Code's remote control.

A browser's Push API gives each subscription an endpoint at the browser's own push service (FCM for Chrome, APNs for Safari, Mozilla's service for Firefox) and the keys a sender encrypts for.
RFC 8291 encrypts a message's content for those keys, and VAPID signs the request with the sender's own key pair.
On iOS, web push reaches only a web app added to the home screen.

The Android Feature (T-qyb18) already chose encrypted Web Push (RFC 8291) for the phone app's "needs you" notifications.
Its Task T-qb5tt builds the sender, `imprint/web_push.py`, with RFC 8291 `aes128gcm` content encryption and VAPID ES256 signatures, on the Android Feature's branch.
The app receives through an FCM gateway on the relay; a browser has a push service of its own and needs no gateway.

The person decided on 2026-12-19 (decision 6) that push sends both "needs you" and "finished", as encrypted Web Push sharing T-qb5tt's sender.

## Decision

**Two events, for remote sessions only.**
- **Needs you:** a session with remote control on ([ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md)) waits for the person, with a permission prompt or a question.
- **Finished:** such a session's agent finishes.
  Whether that is each turn's end or only the session's is open.
- A session with remote control off sends neither.

**Who receives.**
A controller receives an event when it allowed notifications, holds `see`, and the session is in its scope ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
Its push subscription is kept in its record on the device it paired with, and goes with that record when the controller is revoked or expires.

**The device sends directly.**
- The device posts a Web Push request to the subscription's endpoint, signed with VAPID (ES256) keys it holds, one pair per device.
- The content is encrypted with RFC 8291 (`aes128gcm`) for the subscription's keys.
- No gateway carries it: the browser's own push service delivers it.
- What the content holds is redacted at the source, like everything a controller receives; its exact fields are open.
- For a session on another device, reached through the device the controller paired with, which device sends is open.

**One sender.**
Remote control uses the sender Task T-qb5tt builds (`imprint/web_push.py`).
It adds the controllers' subscriptions, the per-device VAPID keys and the "finished" event.

**What push services observe.**
A push service sees the endpoint, when each message is sent, its size and its urgency, never its content.
It also sees the sending device's address and its VAPID public key, which ties together the messages one device sends.

## Rejected alternatives

A-h26zc weighed these across its versions:

- **A wake-up without content, or no notifications** (question 6 of the first version). Encrypted content was recommended, since the push service sees only when the phone rings, not what it says; the Android Feature's choice of encrypted Web Push settled the form in the third version.
- **"Needs you" only** (decision 6). "Finished" is sent too, but only for sessions with remote control on.
- **A sender of remote control's own** (`imprint/remote_push.py` in the plan's first version). The third version shares T-qb5tt's sender, so one RFC 8291 implementation serves the phone app and the controllers.

## Consequences

- A closed controller learns within seconds that an agent needs the person, or has finished.
- Push services learn when and how often the person's remote sessions need them or finish, and how large each message is.
- On iOS the person adds the controller to the home screen to get notifications.
- Push for controllers waits for T-qb5tt's sender to land.

## Invalidation conditions

- If a supported browser stops delivering encrypted Web Push content, notifications carry no content and the controller fetches the details once opened.
- If the Android Feature drops T-qb5tt's sender, remote control builds the sender itself.
- If the person wants notifications for sessions with remote control off, decision 6 reopens.

## Validation

Proposed: nothing is built yet.
Remote control 02 (Task T-wwn1c) checks Web Push sent from Python to Chrome on Android and to a home-screen web app on iOS.
Remote control 12 (Task T-ntay2) builds it.
