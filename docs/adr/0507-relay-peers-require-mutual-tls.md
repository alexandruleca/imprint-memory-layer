---
title: ADR 0507 — Relay peers require mutual TLS
description: Every inter-relay connection uses TLS 1.3, a private cluster CA, a distinct relay identity and discovery membership.
---

- Status: Accepted
- Date: 2026-12-19
- Amends: [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) — peer authentication, transport and discovery authorization
- Related: [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md), [ADR 0416](0416-relay-instances-drain-on-shutdown-and-free-dead-roles.md), [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)

## Context

The challenge in `cmd/relay_peer_auth.go` proved possession of one shared secret.
After the challenge, `cmd/relay_cluster.go` sent HTTP and upgraded connections across the network without confidentiality or integrity protection for that hop.
The operator requested protection for coordination, client addresses, routing information and forwarded traffic while keeping dynamic discovery and end-to-end device encryption.

## Decision

Require mutual TLS 1.3 on every peer connection, including Presentation streams.
Use Go's [standard certificate checks](https://pkg.go.dev/crypto/tls#Config) with only the operator's private cluster roots and require both client and server usage.
Each leaf names the exact discovery group and one member by IP or by a separate DNS name that resolves to its address.
Each end checks the remote socket against that identity and discovery membership.
A relay rejects its own key and binds peer process ids to the authenticated public key plus a random process suffix so that a restart still triggers registration.
The public health endpoint exposes only the suffix.
A successful discovery change removes unlisted holders from routing and blocks further requests to and from unlisted addresses.
A failed lookup retains the last successful list.

The deprecated HMAC challenge can run only inside the authenticated connection.
An explicit transitional mode permits rolling removal of the shared secret.
Read one complete credential generation at startup and rotate through rolling replacements with overlapping private roots for a planned CA change.
[Operations](../relay-peer-tls.md) covers certificate issuance, Docker Secrets, migration and rotation.

## Rejected alternatives

- Falling back to plaintext after a failed handshake would leave traffic exposed precisely when a peer could not be authenticated.
- A certificate shared by replicas would let one replica present the others' identity and prevent independent key replacement.
- Requiring only static IP certificates would force reissuance on every change of task address.

## Consequences

Cluster operators manage DNS and a separate key per instance.
The old HMAC-only group and the new group need a coordinated cutover because they cannot share rooms.
A compromised key remains usable within its authorization until expiry or removal of trust, so isolate affected members and terminate their sessions.
Standalone relays need no provisioning.
Device encryption, client protocols and the public proxy are unchanged.

## Invalidation conditions

If operators need to revoke individual certificates immediately without replacing trust roots, add an explicit revocation mechanism that covers live streams.
If a supported orchestrator hides task addresses behind a shared proxy, replace address verification with a verifiable per-task identity mapping before admitting that topology.

## Validation

On Linux amd64, the Go suite passed with Go 1.27.5, as did focused relay tests with Go 1.25.0 and a separate race-enabled run of peer and forwarding tests.
The Go tests include malformed and expired credentials, other authorities and clusters, mismatched identities, absent client certificates, TLS 1.2, plaintext, HMAC retirement and CA rotation.
The Python cluster tests started three relay processes, rolled individual keys and exercised sync, Public links, Presentations, failure and reconnection.
Two containers discovered each other by DNS on a private Docker bridge and reconnected after one was replaced.
The Swarm configuration was parsed with `docker stack config`.
A live Swarm deployment, encrypted multi-host overlay, Windows and macOS were not exercised.
