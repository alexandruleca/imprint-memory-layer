---
title: ADR 0506 — Public links open in an independent viewer
description: The person chooses who supplies the browser code that can read a Public link, independently of the relay that carries it.
---

- Status: Accepted
- Date: 2026-12-19
- Scope: The external client and relay contract, independently deployable viewer and staged compatibility mode.
- Amends:
  - [ADR 0412](0412-public-links-pass-through-a-relay-that-keeps-nothing.md) — viewer delivery, address and share event
  - [ADR 0415](0415-relay-instances-find-each-other-and-forward-connections.md) — routing a visitor by path
  - [ADR 0417](0417-the-person-and-public-link-visitors-comment-on-artifact-versions.md) — visitor Comment destination
  - [ADR 0418](0418-presentations-let-a-public-links-visitors-follow-the-person-live.md) — visitor socket and replica delivery
  - [ADR 0432](0432-the-relay-and-public-links-move-to-quentistaryo-com.md) — v2 names belong to the viewer gateway

## Context

A relay that serves the viewer can replace its script and read the fragment, even when every bundle is encrypted.
Self-hosting a relay must remain possible without a second service.
Chat crawlers need a title and description in the initial response and cannot decrypt the Artifact.

## Decision

Open new external links directly at the locally chosen viewer, defaulting to quentistaryo.com.
Use fresh viewer and page origins bound to the link id, canonical paired relay origin and random key.
Have the browser validate that binding before contacting the relay and use only its encrypted data API.
Serve pinned releases through a separately deployed static gateway that verifies every object against its own release manifest and has no storage credentials.
The operator approved using an existing storage project whose keys are on the physical relay host, outside the relay container.
Compromise of those keys can interrupt delivery and damage other storage in the project.
Keep the gateway, release manifest and DNS control independent, and prefer dedicated storage credentials in a separate project.
Let the person publish editable preview text in the URL or turn the preview off before creating the link.
Keep embedded viewing a separate explicit trust choice.

## Rejected alternatives

A redirect through the relay lets it substitute the first response.
Reusing old names gives previously installed service workers control.
Adding fields alone to a shared event lets older devices issue a legacy address with the new key.

## Consequences

Use a distinct shared_external event so old readers skip the link.
Require updated devices to serve, manage and retain its Version.
Keep the proof, bundle and live channels unchanged.
The viewer operator, release pipeline and browser remain trusted.
Public preview text can persist in logs and chats after revocation.

## Invalidation conditions

If a relay can deliver executable viewer code or a legacy client can expose the key at a relay origin, suspend external issuance.
If independent web delivery cannot be trusted, reconsider a signed native viewer.

## Validation

On Linux the pre-change client accepted a shared event with extra v2 fields and projected a legacy link.
The same client stored an unknown shared_external event without projecting a link.
On Linux the Go suite, vet, targeted Python relay and sync tests and browser checks passed.
Chromium opened the independent viewer against a separate TLS proxy and relay, checked the origin binding, refused redirects, HTML and invalid ciphertext, sent a Comment and showed a Presentation replica.
The embedded browser suite passed 181 checks.
Chromium also completed the external flow against a standalone relay in a scratch container.
Local workerd verified cross-link cache reuse, fresh response policies and fail-closed behavior on a cold cache miss during a simulated storage outage.
Operational rollout is separate from this decision.
Native Windows, macOS and real third-party chat previews remain unverified.
