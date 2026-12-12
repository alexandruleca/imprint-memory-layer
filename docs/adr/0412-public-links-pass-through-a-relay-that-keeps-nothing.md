---
title: ADR 0412 — Public links pass through a relay that keeps nothing
description: A Public link shows one Version for a limited time through the relay, which forwards each visitor's request to an online paired device holding that Version and sees only ciphertext, since the key lives in the link's fragment.
---

- Status: Proposed
- Date: 2026-12-12
- Related: [ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md), [ADR 0407](0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md), [ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md), [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md), [ADR 0383](0383-relay-work-is-bounded-by-connection-and-message-limits.md), [ADR 0388](0388-the-relay-streams-paired-messages-and-counts-clients-behind-a-trusted-proxy.md), [ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md)

## Context

The owner wants no public access to Artifacts at first, and later a way to create a temporary public link through the relay, if possible.
The relay (`imprint relay`, Go) keeps everything in memory, and its explainer page tells visitors it stores nothing.
It serves WebSocket rooms, `GET /health` and that page; every other path answers 404 on purpose, so a path carrying a share code never reads as a page of its own.
Traffic between paired devices is end-to-end encrypted (SPAKE2, then AES-256-GCM, [ADR 0018](0018-single-sync-implementation-and-end-to-end-encryption.md)); the relay sees room ids, sizes, timing and addresses.
The default public relay, `sync.alexandruleca.com`, is the owner's.
Paired devices already keep a live link through the relay for request and answer ([ADR 0251](0251-paired-devices-show-each-others-agents-over-a-live-link.md)).
With Artifacts syncing to every paired device ([ADR 0408](0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)), more than one device can answer for the same Version.

## Decision

This is the design for the third Artifacts Feature, to be detailed when it starts; nothing of it is built with the first.

- The person creates a **Public link** for one Version from the dashboard; agents cannot.
- It lasts 24 hours by default and 7 days at most, can be revoked at any time, and shows how often it was opened.
- When it is created, the Version is bundled into one file and encrypted with a fresh key that goes only in the link's `#fragment`, which browsers never send.
- The relay keeps nothing: it serves a small viewer page and forwards each visitor's request for the ciphertext to whichever of the person's paired devices is online and holds that Version, over a room keyed by the link's token.
- The viewer decrypts in the visitor's browser and shows the page in a sandbox that allows no forms, popups or top-level navigation, under a fixed banner saying it was shared by an Imprint user and asking visitors not to enter passwords.
- Links are served from a host name of their own, such as `share.alexandruleca.com`, so a blocklisted link cannot take sync down.
- The relay serves Public links only when its operator turns them on with a flag.

## Rejected alternatives

- **The relay keeps a copy until the link expires.** It would work with every device asleep, but it would break the relay's promise to store nothing and need quotas and abuse handling on the public relay.
- **The relay forwards plaintext.** Simpler, but the relay's operator would read every shared page.
- **Serving links from the sync host.** One phishing report against a shared page could put the sync relay on a blocklist.

## Consequences

A Public link works only while one of the person's devices holding the Version is online; an always-on device such as a home server covers a laptop that sleeps.
The relay gains HTTP routing for one path prefix and a host name, and its explainer page must describe Public links.
A pinned Version is never pruned while its link lives ([ADR 0406](0406-artifacts-are-versioned-records-each-workspace-keeps.md)).
Bundling a multi-file page into one file can break pages that load their own files by computed paths; the bundler maps them where it can, and the dashboard warns when it cannot.

## Invalidation conditions

- If browsers stop keeping URL fragments out of requests and the Referer header, move the key out of the URL.
- If people need links that outlive every device being asleep, revisit a copy kept by the relay with the operator's quotas.

## Validation

Nothing is implemented yet; this records the design agreed on 2026-12-12.
