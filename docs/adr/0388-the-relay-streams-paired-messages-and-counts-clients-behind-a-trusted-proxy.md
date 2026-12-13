---
title: ADR 0388 — The relay streams paired messages and counts clients behind a trusted proxy
description: A paired room passes each message on in 64 KiB pieces instead of holding it whole, and a relay told which proxies to trust counts their connections under the client X-Forwarded-For names, so a relay behind a proxy is not limited as one address.
---

- Status: Amended
- Date: 2026-12-05
- Amends: [ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md) — paired forwarding holds a piece, not a message; admission behind a proxy the operator trusts
- Amended by: [ADR 0420](0420-the-relay-counts-cloudflare-visitors-by-the-address-cloudflare-names.md) — behind Cloudflare and a proxy that does not trust it, visitors are counted by the address Cloudflare names
- Related: [sync](../sync.md), [Docker deployment](../docker.md), [threat model](../threat-model.md)

## Context

[ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md) bounds the relay's connections, rooms and waiting data, and re-arms a two-minute deadline after every 64 KiB moved.
Two of its limits did not hold as stated:
- **Paired forwarding held whole messages.** Each paired connection read a complete message, up to 80 MiB, before writing any of it. Nothing bounded the sum across connections, and a message kept moving, however slowly, held its memory for as long as it moved.
- **Admission behind a proxy counted the proxy.** It used the socket address. Behind a reverse proxy every connection has the proxy's address, so the per-address caps, 64 connections and 4 MiB of waiting data, applied to every client of the relay together, not the larger global caps that ADR 0383 named. A relay with a few dozen online device pairs reached them.

## Decision

- **Paired messages stream.** A paired room passes each message on as it arrives, reading and writing it in 64 KiB pieces (`forwardRelayMessage` in [`cmd/relay.go`](../../cmd/relay.go)).
  - A connection holds one piece, not a message. The 80 MiB limit per message still applies, counted as the message passes.
  - Every piece read or written re-arms both the sender's and the receiver's two-minute deadline, so a transfer that moves at either end goes on, and one that moves at neither is cut.
  - A message the relay stops partway, because it is too large or stalled, is never finished. The room's end then sends the receiver a close frame inside the message, which every client reads as an error, never as a whole message.
  - A sender whose connection ends cleanly between frames reads to the websocket library as the end of its message, so that message is passed on as sent, as before this change. Sync's end-to-end seal (AES-GCM) rejects it.
- **Trusted proxies.** `imprint relay --trusted-proxy <ranges>` (addresses or CIDR ranges, comma-separated, repeatable) names the proxies whose `X-Forwarded-For` the relay believes.
  - A connection from a trusted address is counted, for admission and the waiting budget, under the right-most address in the header that is not itself trusted, since each proxy appends the address it received from.
  - When the header has no such address, or one that cannot be parsed, the connection counts under the last proxy that vouched for it. The header is read from the right one entry at a time, at most 16 entries, so a long header costs nothing.
  - A range written as IPv4-mapped IPv6 names the IPv4 range.
  - From any other address the header is ignored.
- **The Swarm deployment trusts its overlay network.** [`docker-compose.relay.yml`](../../docker-compose.relay.yml) passes the private ranges, because only Traefik reaches the relay there and the relay publishes no port.
- The transfer deadline is a variable, so tests can cross it.

## Rejected alternatives

- **Keep reading whole messages and charge them to a relay-wide byte budget.** Every connection would still hold up to 80 MiB until the budget refused it, and a refused message would end the session. Streaming holds 64 KiB per connection with no budget to tune.
- **Believe `X-Forwarded-For` from every connection.** Any client could name any address and escape its limits. The header counts only from proxies the operator names.
- **Proxy-specific client headers (`CF-Connecting-IP`) or the PROXY protocol.** They tie the relay to one proxy. `X-Forwarded-For` is what Traefik, Caddy, nginx and CDNs all send.
- **An idle timer for paired rooms.** It would cut the live links of paired devices and one-way pulls ([ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md)). With clients counted one by one behind the proxy, one client's idle sockets no longer fill the relay.

## Consequences

- A relay forwarding large paired messages uses about 64 KiB per active transfer rather than up to 80 MiB.
- The receiver gets a message's first pieces while the sender is still sending it, and an oversized message is refused once it passes the limit, after its first 80 MiB reached the receiver. The receiver's own 64 MiB frame limit refuses it before that.
- The public relay's limits apply per client once it runs with `--trusted-proxy`. A relay without the flag keeps counting socket addresses.
- An operator who trusts addresses that clients can also connect from lets those clients name any address.
- With a CDN in front of the proxy, the proxy itself must trust the CDN's forwarded header, and the relay must list the CDN's ranges too, or the CDN's edge addresses count as clients.
- **Migration:** a relay deployed from the compose file picks up the flag on its next update. Self-hosters behind a proxy add it themselves.
- **Rollback:** an earlier relay reads whole messages and counts socket addresses again. Clients notice no difference.

## Invalidation conditions

- If a future sync protocol needs the relay to inspect whole messages, streaming no longer fits.
- If the public relay moves behind a proxy that does not send `X-Forwarded-For`, admission needs that proxy's own mechanism.

## Validation

On 2026-12-05, in WSL on Linux x64, with Go 1.27, `go test ./cmd/ -run Relay`:
- the consumer receives all but the last piece of a 48 MiB message before the provider finishes it, and the relay's heap grows by less than 8 MiB while the message is in flight;
- a message moving one byte every 200 ms against a 300 ms deadline goes through, and one that starts and stops is cut, with the consumer seeing an error rather than a message;
- an oversized message is refused, and the consumer sees an error rather than the part it received;
- a silent paired room outlives the transfer deadline between messages;
- the counted address for trusted and untrusted sockets, chains of proxies, several headers, addresses that cannot be parsed and IPv6;
- one client behind a trusted proxy reaching its limit while another gets in;
- an IPv4-mapped range, the 16-entry cap, and a 1 MiB header of commas read without allocating it;
- a consumer that stops reading: the room ends at the deadline, and with the receiver's deadline disabled it stays open.

The streaming test fails with whole-message forwarding restored, and the proxy test fails with socket-address admission or with every socket trusted. The other relay tests pass.

The repository's sync scenarios also ran through a relay built from this change, in place of the tests' stand-in. These were a two-way encrypted one-shot sync, a receive-only join, a pull-only join, a wrong PIN, and a paired sync with mutual opt-in and repeated reconnects. Each completed as it does through the stand-in; only the stand-in's own frame records were absent.
