---
title: ADR 0383 — Relay work is bounded by connection and message limits
description: The sync relay limits admitted sockets, room buffers and I/O time while keeping paired and one-shot sync compatible.
---

- Status: Amended
- Date: 2026-12-05
- Amended by: [ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md) — paired messages stream in pieces; clients behind a trusted proxy are counted one by one
- Related: [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md), [sync](../sync.md), [threat model](../threat-model.md)

## Context

The public relay forwards encrypted messages for one-shot and paired sync. Per-message limits alone leave process-wide connection and memory use unbounded. Waiting rooms need to keep their first messages so either peer can connect first. The same relay also serves a small HTTP page and its health endpoint. Early drafts of the limits used a process-wide pool of forward slots and a per-connection paired idle timer; those stopped unrelated rooms and cut one-way transfers.

## Decision

- Each process allows 256 WebSocket connections, up to 64 per TCP peer address, and 128 rooms. Admission uses the socket address, including behind a reverse proxy. On the default public relay behind Cloudflare or Traefik, many clients share one address, so the global connection and room caps are the real bounds there; self-hosters without a shared proxy get per-address isolation.
- A waiting room can hold up to 64 messages or 1 MiB. Across the relay, up to 32 MiB is held in the shared pool, and one socket address may contribute at most 4 MiB to that pool. Each room may always hold 16 KiB for its handshake outside those shared caps. The read checks the available capacity before any message enters the queue. The reservation remains until the message reaches its peer or is discarded.
- Paired forwarding has no process-wide slot pool: each room reads a complete message (still capped at 80 MiB by `SetReadLimit`) and writes it on its own, so a stalled peer only delays its room. Reads and writes move the body in 64 KiB pieces and re-arm a two-minute deadline after each piece, so a large websocket buffer cannot hold the timer across many mebibytes. Unpaired rooms expire after an hour. A paired room has no between-message idle timer: one peer of a one-shot sync may only receive for the whole transfer; the room ends when a peer disconnects or a transfer stalls.
- The HTTP listener allows ten seconds for headers and one minute for idle keep-alive connections.

## Rejected alternatives

- A small process-wide pool of complete forward buffers stopped every room once those slots were held by stalled peers. Per-room reads avoid that without a trusted-proxy setup.
- A ten-minute paired read deadline per connection cut one-way streams whose silent side never sends. Connection and room caps, plus the per-transfer deadline, already bound abandoned sockets.
- Using forwarded address headers would distinguish users behind proxies, but it would require an explicit trusted-proxy boundary. The socket address works consistently without deploy-time trust configuration.

## Consequences

- The public relay keeps resource use bounded under concurrent sync work and preserves the order of waiting messages and the existing per-message size limit.
- Users behind one NAT or reverse proxy share the per-address connection and held-byte caps. When the relay is at capacity, new connections or messages can wait briefly or be refused. An active one-way or two-way transfer keeps going until a peer disconnects or a single message transfer stalls.

## Invalidation conditions

- If ordinary reconnect bursts routinely hit the per-address cap at a shared proxy, revisit admission with an explicit proxy trust configuration.
- If a future sync protocol requires a message above 80 MiB or longer than the progress-based message deadline, change the protocol or revisit the relay limits and rerun compatibility checks.

## Validation

On Linux, `go test ./cmd/ -run Relay` covers admission, waiting-budget accounting, stalled-room isolation, one-way paired streams, oversized frames and handshake reserve. The sync-pair, sync-delta and ADR suites should pass after landing. A locally built Go relay should still pass one-shot encrypted sync and a paired reconnect using isolated device profiles. The Go race detector needs a native C compiler. Native Windows and macOS were not exercised.
