---
title: ADR 0262 — Cursor CLI uses its sandbox on macOS
description: Probe the Cursor sandbox on macOS and end marked processes when a run stops.
---

- Status: Accepted
- Date: 2026-11-30
- Scope: macOS execution remains unverified on a native machine.
- Amends: [ADR 0247](0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md) — sandbox availability and stopping on macOS

## Context

ADR 0247 refused Cursor CLI on macOS before checking whether its sandbox was available. The owner requested that it work where the sandbox starts. Cursor shell processes can outlive their client's process group.

## Decision

On macOS, run Cursor's helper preflight when present; otherwise try a harmless command under Seatbelt using `sandbox-exec`. Keep `--sandbox enabled` and the existing refusal of bypass flags. Native Windows remains unavailable; WSL uses the Linux probe. Report Seatbelt failures separately from Linux Landlock failures. On macOS, find run-marked processes using `ps -E` and end them on stop or completion.

## Rejected alternatives

- Refuse every macOS installation without checking its sandbox: this rejects working installations.
- Disable the sandbox when the probe fails: this would weaken the Dispatcher's security boundary.

## Consequences

Availability is based on a preflight, while Cursor still enforces its sandbox at launch. Process discovery depends on macOS exposing inherited environment variables through `ps`; processes that hide or clear their environment may escape the sweep. The native macOS behavior and Cursor's own fail-closed behavior there have not yet been verified.

## Invalidation conditions

If Cursor no longer refuses to start when its enabled sandbox is unavailable, stop dispatching it until its sandbox can be verified. If macOS stops exposing marked environments, replace the stop mechanism.

## Validation

Linux tests exercise simulated macOS probe results and process listings. A real Cursor CLI run and stop on Outland, including Seatbelt enforcement, have not yet been run; they must be recorded when available. Native Windows was not tested.
