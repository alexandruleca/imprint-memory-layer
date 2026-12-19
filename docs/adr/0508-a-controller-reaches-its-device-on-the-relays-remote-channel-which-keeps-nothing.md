---
title: ADR 0508 — A controller reaches its device on the relay's /_remote channel, which keeps nothing
description: A device keeps a WebSocket to the relay's /_remote path and announces a hash of each controller's key, as it announces link proofs on /_share; a controller connects by its id, the relay forwards frames sealed end to end that it cannot read, within ADR 0383's limits and routed between instances as ADR 0415 routes links, and it keeps nothing.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (`/_share` and its proofs), [ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md) (who may connect to `/_share`), [ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md) and [ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md) (the relay's limits), [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) and [ADR 0416](0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md) (several instances), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) (the live link's frames), [ADR 0506](0506-remote-control-is-a-switch-on-each-agent-session.md), [ADR 0507](0507-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md), [sync](../sync.md#end-to-end-encryption), [threat model](../threat-model.md#remote-control), Feature T-cm4yh, Artifact A-h26zc

## Context

A controller is a browser page ([ADR 0507](0507-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
The device it controls is a laptop or a server behind a router, and the dashboard answers only loopback.
Neither can reach the other directly, so both must connect out to a meeting point.

The relay already joins strangers to a device without reading what passes between them.
On `/_share`, a device announces the proofs of its Public links, the relay computes each link's id from its proof, and it keeps only an in-memory map from ids to the connections that announced them, so only a device that knows a proof can answer for its link ([ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md)).
The relay bounds its work by connection and message limits ([ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md), [ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md)).
Several instances act as one by forwarding each connection to the home instance of its room or link ([ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md)).

Claude Code's Remote Control keeps the conversation on Anthropic's servers while the person is connected.
A-h26zc's design keeps it on the person's devices, and the relay keeps nothing.

## Decision

**The device keeps one more connection.**
- A device with controllers keeps a WebSocket to `/_remote` on the relay it syncs through, beside its `/_share` connection, while its dashboard server runs.
- On it the device announces a hash of each of its controllers' keys, as it announces link proofs on `/_share`.
  It withdraws a controller's hash when the controller is revoked or expires ([ADR 0507](0507-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
- The relay keeps only an in-memory map from what was announced to the connection that announced it.

**A controller connects by its id.**
- The controller opens `/_remote` naming its id, and the relay joins it to the device connection that announced that id.
- A controller whose id no connection announces is refused.

**Frames are sealed end to end.**
- Over WSS, every frame between a controller and its device is sealed with AES-256-GCM, under keys derived with HKDF from a P-256 ECDH between the controller's key and the device's.
  The relay forwards frames it cannot read.
- Inside the seal, frames are versioned and bounded as on the live link: a hello that names the version, requests that get an answer or a refusal, and a limit on a frame's size ([ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
  The operations a device serves are those of [ADR 0507](0507-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md).

**Limits.**
- Connections to `/_remote` count against ADR 0383's connection limits per process and per address, as `/_share` connections do.
- Limits of its own (controllers per device, requests at once, frame size) are open.

**Several instances.**
- `/_remote` ids follow their home as Public links do in ADR 0415.
  The device's connection stays on the instance it reached, which registers each id it announces with that id's home instance.
  A controller's connection reaching another instance is forwarded there over the peer port.

**The relay keeps nothing.**
No message, conversation or key is stored, and when either side leaves, the join ends.

**Open.**
Remote control 05 (Task T-c12ep) settles these:
- the exact hash and how the id is derived from it;
- how a browser that has just scanned the QR reaches the device before it is a controller, by the device id the QR carries or otherwise;
- whether a relay offers `/_remote` only behind an operator's flag or token, as it offers `/_share` ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)), and what `/health` reports about it;
- the limits above.

## Rejected alternatives

- **Keeping the conversation on the server while the person is connected,** as Claude Code's Remote Control does. A-h26zc keeps the transcript on no server: the relay forwards frames and stores nothing.

A-h26zc records no other alternative for the channel.

## Consequences

- No port opens on the laptop or the phone: both connect out to the relay.
- The relay sees addresses, ids, the sizes and timing of frames, and how many ids one device announces, so how many controllers it has; never content.
- A relay can refuse or delay frames: it can deny service, but cannot read or forge them.
- A relay older than this record has no `/_remote`, so controllers cannot reach a device that syncs through one.
- A relay operator runs one more path, and an operator of several instances needs nothing new beyond ADR 0415's settings.

## Invalidation conditions

- If anyone without the device's key can answer a controller's sealed frames, the channel is broken and controllers stop until it is fixed.
- If the relay must hold messages for a device that is offline, this record reopens together with [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md)'s rule that the relay keeps nothing.
- If `/_remote` traffic saturates an instance before ADR 0383's limits are reached, limits of its own are revisited.

## Validation

Proposed: nothing is built yet.
Remote control 05 (Task T-c12ep) builds and tests the endpoint in `cmd/relay*.go`, including its limits and the routing between instances.
