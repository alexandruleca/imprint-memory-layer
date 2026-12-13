---
title: ADR 0416 — Relay instances drain on shutdown and free dead roles
description: A relay told to stop takes no new connections, reports itself draining and closes every socket with 1012 so devices reconnect within seconds, and it pings every room member so a dead socket frees its role instead of locking its device out.
---

- Status: Proposed
- Date: 2026-12-13
- Related: [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) (relay instances forward to each other), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md) (live links), [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (devices answer for Public links over `/_share`)

## Context

The relay has no graceful shutdown: it runs `ListenAndServe` until the process ends (`cmd/relay.go:286`), so a redeploy drops every connection without a close frame, and clients see 1006.
Devices then wait their normal retry: a paired device tries about once a minute (`imprint/sync_pairs.py:466-501`), and a live link backs off from 1 to 60 seconds.
A role in a room is refused to a newcomer while it is held (`cmd/relay.go:622-635`), and the relay does not ping sync peers, only `/_share` connections.
A half-open socket left by a network change therefore keeps its role until TCP gives up on it, and the device that owns it cannot rejoin its own room until then.
On 2026-12-13 Alex decided that redeploying or removing an instance should only make its clients reconnect, at once, and that dead sockets must not lock devices out (T-k7g9x grilling, Q23 and Q24).

## Decision

- **A relay told to stop drains.**
  - On SIGTERM it stops taking new connections and answers `/health` with 503 and `"status": "draining"`, so the proxy stops routing to it.
  - It closes every client socket, forwarded ones included, with 1012 "service restart", and ends after the last one closes or 10 seconds, whichever comes first.
  - Its rooms and links are not copied anywhere: they exist only while their clients are connected, and those reconnect.
- **Devices reconnect at once after 1012.**
  - A paired device's sync worker, a live link and the share provider each reconnect within 0 to 5 seconds, randomized so they do not all arrive together, instead of their normal wait.
  - A sync exchange cut by the close resumes from the chunks the other side already acknowledged.
  - Any other close keeps today's backoff, so a relay that fails over and over is not hammered.
- **The relay pings every room member.**
  - Every 30 seconds it pings each client of a sync or live-link room, as it already pings `/_share` connections.
  - A client that has not answered within 10 seconds is closed, and its role in the room is free.
  - A newcomer to a role whose holder answers its pings is still refused with 1008, so nobody can push out a working peer.
- **Deploy configuration.** The relay's compose files keep start-first updates and give the old instance a 15-second stop grace period, enough to drain.

## Rejected alternatives

- **A newcomer replaces the role's holder.** Anyone who knows the room name could then push out a working peer, and two devices that both believe they hold one role would push each other out forever.
- **Waiting for TCP keepalive.** Its defaults detect a dead peer only after hours.
- **Reconnecting at once after any close.** A relay that keeps failing would be hammered by every device at once. Only 1012 says that reconnecting now will work.

## Consequences

A redeploy costs each device a few seconds instead of up to a minute, and a cut sync exchange resumes rather than starts over.
Pings add one small frame every 30 seconds for every room member.
A device on an older release ignores 1012 and reconnects at its normal pace, so nothing breaks for it.

## Invalidation conditions

- If clients sit behind networks that drop idle WebSockets sooner than every 30 seconds, ping more often.
- If the 10-second drain is not enough for the proxy to stop routing to a draining instance, lengthen it together with the stop grace period.

## Validation

Proposed: not built yet. It will be built under Feature T-k7g9x.
