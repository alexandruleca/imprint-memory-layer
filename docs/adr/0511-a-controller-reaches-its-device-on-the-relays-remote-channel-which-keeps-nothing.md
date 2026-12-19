---
title: ADR 0511 — A controller reaches its device on the relay's /_remote channel, which keeps nothing
description: A device keeps a WebSocket to the relay's /_remote path and announces a hash of each controller's key, as it announces link proofs on /_share; a controller connects by an id derived from that hash, the relay forwards frames sealed end to end that it cannot read, within limits of its own and ADR 0383's, routed between instances as ADR 0415 routes links, offered by default unless the operator passes --no-remote, and it keeps nothing.
---

- Status: Proposed
- Date: 2026-12-19
- Related: [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (`/_share` and its proofs), [ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md) (who may connect to `/_share`), [ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md) and [ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md) (the relay's limits), [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) and [ADR 0416](0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md) (several instances), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) (Presentation visitors, whose limits these follow), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) (the live link's frames), [ADR 0509](0509-remote-control-is-a-switch-on-each-agent-session.md), [ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md), [sync](../sync.md#end-to-end-encryption), [threat model](../threat-model.md#remote-control), Feature T-cm4yh, Artifact A-h26zc

## Context

A controller is a browser page ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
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
  It withdraws a controller's hash when the controller is revoked or expires ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
- The relay keeps only in-memory maps: from each id to the connections that announced it, and from each id to the controller joined by it.
- `/_remote` answers on the relay's own names, as the sync rooms do, never on a Public link's names.
  A device's connection carries no `Origin`, as a `/_share` provider's may not, so no web page answers for controllers; no instance forwards one.

**Key hashes and ids.**
- A controller's *key hash* is SHA-256 of `imprint-remote-key-v1`, a zero byte and the controller's raw uncompressed P-256 public key.
  It is 32 bytes, sent in base64url without padding (43 characters), as a share proof is.
  The device and the browser compute it; the relay never sees a key.
- The relay derives the controller's *id* from the hash as it derives a Public link's id from its proof, with a label of its own: the first 15 bytes of SHA-256 of `imprint-remote-v1`, a zero byte and the hash, in base32 lower case, 24 characters.
  A device can announce only ids whose hashes it knows, and the id a controller connects by is never the hash itself.
- Remote ids and link ids live in separate maps, and among instances in separate registrations.

**A browser that has just scanned the QR reaches the device the same way.**
- While a pairing token is valid, the device announces a one-time *pairing* key hash derived from the QR's secret.
  It withdraws it when the pairing is used or after 10 minutes ([ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md)).
- The relay does not tell pairing hashes from controller hashes: there is no other path.
- Withdrawing a hash stops new connections by it, and a connection already joined goes on until the device closes it, so the browser finishing its pairing keeps its connection.
- How the hash comes from the QR's secret is for the device's and the browser's sides to settle (Remote control 06, Task T-d286x).

**A controller connects by its id.**
- The controller opens `/_remote/<id>`, and the relay joins it to the device connection that announced that id last.
- An id no connection announces, on this instance or on another, is refused with 404 before the upgrade.
- Any origin may open it: the controller's page lives on another origin, and the connection carries no cookie or other ambient credential, as a sync room's does not.

**The protocol, in brief.**
- On the device's connection, text frames are JSON control.
  The device sends `{"op":"announce","keys":[…]}`, `{"op":"withdraw","keys":[…]}` and `{"op":"close","conn":N}`, which ends one controller's join.
  The relay answers announce and withdraw with `{"op":"announced","ids":[…]}` and `{"op":"withdrawn","ids":[…]}`, the ids in the order of the keys.
  It sends `{"op":"open","conn":N,"id":"…"}` when a controller joins and `{"op":"closed","conn":N,"reason":"…"}` when one leaves, but not for a close the device asked for.
  The reason is `left`, `replaced`, `fell behind`, `device behind` or `broke a limit`.
- Data travels in binary frames: from and to the device, a 4-byte big-endian connection number, then the payload; from and to a controller, the payload alone.
  The relay numbers a device connection's controllers from 1, passes every payload on unchanged and never parses it.
- A malformed message, a bad key hash, an unknown op or a frame for a connection number the relay never gave ends the device's connection with 1008 and why.
  A frame for a controller that already left is dropped.
- A text frame from a controller closes it with 1008.
- `cmd/relay_remote.go` describes the messages.

**Frames are sealed end to end.**
- Over WSS, every frame between a controller and its device is sealed with AES-256-GCM, under keys derived with HKDF from a P-256 ECDH between the controller's key and the device's.
  The relay forwards frames it cannot read.
- Inside the seal, frames are versioned and bounded as on the live link: a hello that names the version, requests that get an answer or a refusal, and a limit on a frame's size ([ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
  The operations a device serves are those of [ADR 0510](0510-a-browser-paired-by-qr-controls-remote-sessions-and-approves-with-a-passkey.md).

**Limits.**
- A payload is at most 1 MiB, either way; a larger frame closes its sender with 1009.
- A device connection announces at most 64 key hashes.
- A device connection takes at most 16 controllers at once.
  The 17th is refused with 503 before the upgrade, as one Presentation visitor too many is ([ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)).
- One connection per id: a newer controller replaces the older, which is closed with 1000 and reason `replaced`.
- Each connection has a token bucket of frames: a controller's holds 100 and refills 50 a second, a device's 400 and 200, since it carries all its controllers.
  A frame that finds the bucket empty closes its sender with 1008.
- Each direction of each join may hold 4 MiB waiting at the relay, and every join of an instance 128 MiB together.
  A controller that takes its device's frames too slowly is closed with 1013 and its device hears `fell behind`; one that sends faster than its device takes is closed the same way, and its device hears `device behind`.
  Either way only that join ends, never the device or its other controllers.
  A device that leaves 4 MiB of the relay's own messages unread is closed, and a write to either side has the 30 seconds a write on `/_share` has.
  A connection closed this way, whose waiting frames the relay drops, has 5 seconds to take the frame already being written to it. If it takes none of it, its socket is cut without a close frame, since one could only follow that frame. The close handshake itself is bounded by the WebSocket library: 5 seconds to write, then 5 for the answer.
- Connections to `/_remote` count against ADR 0383's connection limits per process and per address, as `/_share` connections do.
  A forwarded controller counts on each instance it passes, as a forwarded room client does.
- The relay pings both sides as it pings room members ([ADR 0416](0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md)).
- When a device connection ends, its controllers are closed with 1001 (1012 while the relay drains) and its ids vanish; when a controller leaves, its device hears `closed`.

**Offered by default.**
- A relay offers `/_remote` without an operator's token, as it offers sync rooms, bounded by the limits above.
- `istaryo relay --no-remote` turns it off, and both paths then answer 404.
- `/health` reports `"remote": true` or `false`.

**Several instances.**
- `/_remote` ids have a home, chosen by the same rendezvous as a Public link's, under a key of their own.
- The device's connection stays on the instance it reached, which registers each id it announces with that id's home, in a set apart from its links.
- A controller reaching another instance is forwarded to the home over the peer port.
  The home joins it when a device there announced the id, forwards it to an instance that registered the id otherwise, and refuses it with 404 when none did.
- A home that cannot be reached is passed over for the next in line, and a home forgets what an instance registered once it goes away, as with links.

**The relay keeps nothing.**
No message, conversation or key is stored, and when either side leaves, the join ends.
The relay logs no payload and no id.

## Rejected alternatives

- **Keeping the conversation on the server while the person is connected,** as Claude Code's Remote Control does. A-h26zc keeps the transcript on no server: the relay forwards frames and stores nothing.
- **Offering `/_remote` only to holders of an operator's token,** as `/_share` is offered ([ADR 0413](0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)). That token protects the operator's share domain, which serves every shared page to the public. `/_remote` serves nothing to the public and joins only a controller that knows a hash to the device that announced it, as a sync room joins only peers that know its code, so limits bound it as they bound the rooms.
- **Reaching a just-scanned browser by the device id the QR carries.** That id lasts beyond the pairing and would need a second kind of route. A pairing hash expires with the token and uses the path controllers use.

## Consequences

- No port opens on the laptop or the phone: both connect out to the relay.
- The relay sees addresses, ids, the sizes and timing of frames, how many ids one device announces, how many controllers it has joined at once and when they join and leave; never content.
- A relay can refuse or delay frames: it can deny service, but cannot read or forge them.
- A controller that floods or stops reading ends only its own join, never its device's connection or the device's other controllers.
  Its socket may hold one write, up to 1 MiB, for up to 30 seconds after its join ended.
- A device that reconnects is reached on its newest connection at once.
  Among instances, a home holding the same id from two instances picks one at random, until the old connection fails its pings.
- A relay older than this record has no `/_remote`, so controllers cannot reach a device that syncs through one; its `/health` has no `remote`.
- A relay operator runs one more path, and an operator of several instances needs nothing new beyond ADR 0415's settings.
  During a rolling update, a controller whose id's home still runs an earlier release is refused there until it runs this one.

## Invalidation conditions

- If anyone without the device's key can answer a controller's sealed frames, the channel is broken and controllers stop until it is fixed.
- If the relay must hold messages for a device that is offline, this record reopens together with [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md)'s rule that the relay keeps nothing.
- If `/_remote` traffic saturates an instance before ADR 0383's limits are reached, limits of its own are revisited.
- If abuse of the public relay's `/_remote` shows up that the limits do not stop, offering it behind an operator's token is reopened.
- If the controller's real use needs more than 16 controllers per device or frames over 1 MiB, those limits are revisited.

## Validation

Proposed: the relay's side is built and tested; devices and browsers do not use it yet.
Remote control 05 (Task T-c12ep) built `/_remote` in `cmd/relay_remote.go`, the remote-id registrations and routing in `cmd/relay_cluster.go`, and `--no-remote` and `/health`'s `remote` in `cmd/relay.go`.

Its Go tests in `cmd/relay_remote_test.go` ran on Linux (WSL2) with Go 1.27, and those of `-run 'Remote|Relay|Cluster|Health'` again in a `golang:1.25` container. They cover:
- the id's derivation, against a vector computed apart from the code;
- refusal with 404 before the upgrade of an id never announced, a withdrawn id, the ids of a device that left and malformed ids;
- frames passing both ways byte for byte, empty frames and bytes that are not UTF-8 included, with `open` and `closed` and the right connection numbers;
- each malformed message and bad key hash, and the 65th key hash, closing the device with 1008;
- the 17th controller refused with 503, a controller on the same id replacing the older, and frames over 1 MiB closing their sender with 1009;
- the token buckets, as a unit and on live sockets, and a controller's text frame closing it;
- a device that leaves closing its controllers, and a join cut, not the device, when either side falls a queue behind (the test lowers it from 4 MiB), with the instance's pool empty afterwards;
- a controller that falls behind and reads again hearing 1013, and the socket of one that never reads again closed within the cut grace (lowered to 200 ms) plus the library's 10-second close handshake, which the relay may already have begun, not after the write timeout. The paused readers receive into 256 KiB: below loopback's 64 KiB segment, a reader that starts again is fed by zero-window probes, which under load in a `golang:1.25` container ran past the write timeout;
- connections counted against the per-address limit and refused with 429 at it, and a device from a web page refused with 403;
- `--no-remote` answering 404 on both paths, none of them a room, and `/health`'s `remote`;
- three instances on loopback over mutual TLS: ids homed on the device's instance and on another, reached through the home, from the home itself and from a third instance, a replacement across instances, refusal once the device left, and a home keeping remote ids apart from links and forgetting them with their holder.

Not verified: macOS and Windows; a deployed relay behind Traefik or Cloudflare; the 1012 a drain gives a device's controllers.
The device's side comes with Task T-cz49p and the browser's with Task T-d286x.
