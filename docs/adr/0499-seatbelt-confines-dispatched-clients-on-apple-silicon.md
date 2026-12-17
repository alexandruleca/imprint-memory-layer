---
title: ADR 0499 — Seatbelt confines Dispatched clients on Apple Silicon
description: Grok and OpenCode can run Dispatched work on Apple Silicon when the local Seatbelt and client probes succeed.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Apple Silicon macOS, Dispatched sessions only
- Amends: [ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md) — macOS eligibility for Dispatched Grok and OpenCode sessions

## Context

T-g6hp6 asks for both clients to work on a Mac with a linked Task checkout.
A disposable profile previously exercised Git commits and protected paths.
The live client checks were deferred by the owner until after shipping.
The Linux sandbox uses bind mounts that Seatbelt does not provide.

## Decision

Use the system sandbox-exec program on Apple Silicon.
Pass filesystem paths as parameters and refuse a missing launcher, failed probe or incompatible repository.
Give the client a private home, its Task checkout and scratch directory.
Allow the linked checkout's Git metadata and object writes, and the current Task ref and its log.
Keep the worktree links, configuration, other refs and hooks protected.
Deny Unix socket connections, including Docker.
Deny opening applications and sending Apple events, because what macOS starts that way runs outside the profile.
Hide the contents of the home folder, and show only the metadata of the folders that lead to what the client may read, which Git needs to resolve a path.
Run the MCP server outside Seatbelt and connect through the run's named pipes.
Give OpenCode private XDG folders and point Grok at its per-run configuration with read-only access to the existing sign-in.
Retain client-level approval rules and the checks before starting work.

## Rejected alternatives

Allowing the client to run when the OS launcher fails would leave the checkout unconfined.
Using the person's ordinary client folders would mix session data and settings across runs.

## Consequences

This path depends on sandbox-exec and file-based Git refs.
Client runtimes or credentials that need additional access may make a client unavailable.
Hosted sessions retain their previous platform limits.
Network access to model providers remains necessary.

## Invalidation conditions

If the profile permits a write outside the granted paths or a connection to Docker, then disable native launches until isolation is restored.
If macOS removes sandbox-exec, then keep both clients unavailable there until a replacement is ready.

## Validation

The first version landed without checks.
CI on an Apple Silicon Mac (macOS 26.6.2) then showed that Git could not resolve a worktree under the hidden home folder, so no Task commit was possible.
A probe there on 2026-12-17 also showed that `open` started an application outside the profile, while `launchctl submit` and `launchctl bootstrap` were refused.
Both are fixed, and `tests/test_seatbelt.py` checks them through the production launcher on every CI run: the Task commit, the refused writes, the private reads, the socket and the opened application.
Apple events could not be checked, because the same request without the profile got no answer on that Mac.
A real Dispatched run of Grok and of OpenCode on a Mac, with its tool connection, remains unverified.
