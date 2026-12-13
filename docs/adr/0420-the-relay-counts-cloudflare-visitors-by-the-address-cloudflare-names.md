---
title: ADR 0420 — The relay counts Cloudflare's visitors by the address Cloudflare names
description: Behind Cloudflare and a shared proxy that does not trust it, a relay given Cloudflare's ranges counts a client at one of Cloudflare's edges under the CF-Connecting-IP Cloudflare set, and ignores that header from any other address.
---

- Status: Accepted
- Date: 2026-12-13
- Amends: [ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md) — clients behind Cloudflare and a proxy that does not trust it are counted one by one
- Related: [ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md) (per-address limits), [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) (Public links), [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) (instances forward the client they counted)

## Context

The relay's limits per client address only work when it knows each client's address ([ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md)): 64 connections and 4 MiB of waiting data per address, and 32 concurrent Public link downloads per address.
[ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md) added `--trusted-proxy`, and its docs say that behind a CDN the proxy must trust the CDN's forwarded header and the relay must list the CDN's ranges.
The production relay runs behind Cloudflare and a Traefik that other stacks share (T-0cm75).
That Traefik does not trust Cloudflare's `X-Forwarded-For`, so it replaces the header with the address it received from: one of Cloudflare's edges.
It publishes its ports in host mode, not through Swarm's ingress network, so the address it received from is the edge's own (checked on the server on 2026-12-13).
With `--trusted-proxy` alone, the relay would count every visitor under a handful of Cloudflare edge addresses, which turns its per-address limits into limits for many visitors at once.
Making the shared Traefik trust Cloudflare's ranges would change the client address every other service behind it sees, which this decision should not do.
Cloudflare sets `CF-Connecting-IP` on every request it passes, replacing any value a visitor sent.

## Decision

- **`--cloudflare` lists Cloudflare's ranges.**
  - It takes them comma-separated, or as `@FILE` with one range per line, where `#` starts a comment.
  - Cloudflare publishes them at https://www.cloudflare.com/ips/, and the operator refreshes the file and restarts the relay when they change.
- **A client counted at one of those ranges is counted as the visitor Cloudflare names.**
  - After the usual `--trusted-proxy` reading of `X-Forwarded-For`, a client address inside Cloudflare's ranges is replaced by the address in `CF-Connecting-IP`.
- **From any other address the header is ignored.**
  - A visitor who reaches the server directly, past Cloudflare, is counted at the address the trusted proxy names for it, whatever `CF-Connecting-IP` it sends.
- **Only one well-formed header counts.**
  - Two `CF-Connecting-IP` headers, or one that does not hold a single address, leave the client counted at Cloudflare's edge.
- **Forwarding between instances is unchanged.**
  - The instance a client reaches counts it this way and names it to the others ([ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md)).

## Rejected alternatives

- **Make the shared Traefik trust Cloudflare's ranges** (`forwardedHeaders.trustedIPs` on its HTTPS entrypoint) and list them in `--trusted-proxy`.
  This is the general route ADR 0388 documents and stays available to operators with a proxy of their own.
  Rejected for production because the entrypoint serves every stack on that server, and the change would alter the client addresses they log and limit by.
- **Trust `CF-Connecting-IP` from any trusted proxy.**
  Traefik passes the header through unchanged, so a visitor who connects to the server directly could name any address and escape the limits.
  The test of the edge's address is what makes the header Cloudflare's.
- **Ship Cloudflare's ranges inside the relay.**
  They would go stale with no release to notice it, while the operator's file changes without one.
- **Require zone-level Authenticated Origin Pulls on the relay's route.**
  Cloudflare recommends this mutual TLS for public origins that must accept only their own zone's traffic, and its global certificate is shared by every Cloudflare account, so only a zone's own certificate would do.
  Deferred, not refused: it needs a certificate uploaded to the zone and client-certificate options on the shared Traefik's router, to close a gap that needs an Enterprise zone and gains no more than the relay's global limits allow (see Consequences).

## Consequences

- Behind Cloudflare and a proxy that does not trust it, each visitor gets its own connection, waiting-data and download limits again.
- The operator keeps the ranges file current.
  A range Cloudflare adds and the file lacks counts that edge's visitors together, as before this change, and never lets a forged header through.
- A relay without `--cloudflare` behaves as before.
- Cloudflare says visitor address headers are not credentials ([HTTP headers](https://developers.cloudflare.com/fundamentals/reference/http-headers/)), and its edge is shared by all its customers.
  A Worker sets `CF-Connecting-IP` for its own zone's requests through `x-real-ip`, and another customer may point a zone at this server's address.
  Such a request reaches the relay only if Traefik routes it there, which needs the relay's host name; overriding the `Host` header in [Origin Rules](https://developers.cloudflare.com/rules/origin-rules/) is offered on Enterprise plans only.
  A customer who manages that could count itself under addresses it chooses: escape the per-address limits up to the relay's global ones (256 connections, 32 MiB of waiting data), or fill one chosen address's allowance.
  Before this change any client could already fill the allowance of the edge it shared with others.

## Invalidation conditions

- If Cloudflare stops replacing `CF-Connecting-IP` on the requests it passes, or connects to origins from addresses it does not publish, drop `--cloudflare` so visitors are counted at the edge again, and supersede this record.
- If production moves to a proxy of its own that can trust Cloudflare itself, take the general route of ADR 0388 there, drop `--cloudflare` and supersede this record.
- If requests from another Cloudflare customer that name chosen addresses are seen, or Cloudflare offers `Host` overrides on every plan, require zone-level Authenticated Origin Pulls on the relay's route and amend this record.
- If Traefik's ports move to Swarm's ingress network, the relay sees no edge address and counts every visitor together; publish them in host mode again or revisit this record.

## Validation

- `cmd/relay_test.go`: `TestRelayCountsCloudflaresVisitorsByTheAddressCloudflareNames` covers Traefik naming an edge, IPv6, Cloudflare connecting without a proxy, forged headers from a direct visitor and a direct socket, a missing, malformed or doubled header, the `@FILE` form and refused values; removing the edge-range check makes it fail.
- `TestRelayArgsRefuseAValueFlagWithNothingAfterIt` shows a bare `--cloudflare` at the end of the command, as a shell variable that expands to nothing leaves it, refuses to start the relay; it failed before the fix.
- An independent review on 2026-12-13 reproduced that a forged `X-Forwarded-For` or `CF-Connecting-IP` from outside Cloudflare's ranges is ignored, that IPv4-mapped, zoned and doubled values are handled, and that an instance forwards the client it counted.
- `go vet ./cmd/` and `go test ./cmd/ -run 'Relay|Share'` passed on 2026-12-13.
- Production check after deployment: two visitors from different networks are counted separately (T-0cm75).
