---
title: ADR 0383 — Relay work is bounded by connection and message limits
description: The sync relay limits admitted sockets, room buffers and I/O time while keeping paired and one-shot sync compatible.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md), [sync](../sync.md), [threat model](../threat-model.md)

## Context

The public relay forwards encrypted messages for one-shot and paired sync. Per-message limits alone leave process-wide connection and memory use unbounded. Waiting rooms need to keep their first messages so either peer can connect first. The same relay also serves a small HTTP page and its health endpoint.

## Decision

- Each process allows 256 WebSocket connections, up to 64 per TCP peer address, and 128 rooms. Admission uses the socket address, including behind a reverse proxy.
- A waiting room can hold up to 64 messages or 1 MiB, with up to 32 MiB held across the relay. The read checks the available capacity before any message enters the queue. The reservation remains in place until the message reaches its peer or is discarded.
- Up to four complete paired messages can be buffered for forwarding, each up to 80 MiB. A message read or write has a two-minute deadline. Unpaired rooms expire after an hour. Between messages, a paired read has an inactivity limit of ten minutes.
- The HTTP listener allows ten seconds for headers and one minute for idle keep-alive connections.

## Rejected alternatives

- Immediate streaming to each paired receiver would cut allocation further. Keeping a bounded number of complete messages preserves the current message-size check before the receiver gets any of the message, even when that receiver has stopped reading.
- Using forwarded address headers would distinguish users behind proxies, but it would require an explicit trusted-proxy boundary. The socket address works consistently without deploy-time trust configuration.

## Consequences

- The public relay keeps resource use bounded under concurrent sync work and preserves the order of waiting messages and the existing per-message size limit.
- Users behind one NAT or reverse proxy share a cap. When the relay is at capacity, new connections or messages can wait briefly or be refused. An active transfer can keep sending successive messages without a session-wide time limit.

## Invalidation conditions

- If ordinary reconnect bursts routinely hit the per-address cap at a shared proxy, revisit admission with an explicit proxy trust configuration.
- If a future sync protocol requires a message above 80 MiB or longer than the message deadline, change the protocol or revisit the relay limits and rerun compatibility checks.

## Validation

On Linux, `go test ./...` passed, including relay admission and bounded waiting-read tests. The sync-pair, sync-delta and ADR suites passed 56 Python tests. A locally built Go relay passed one-shot encrypted sync and a paired reconnect using isolated device profiles. The Go race detector needs a native C compiler, which was unavailable. Native Windows and macOS were not exercised.
