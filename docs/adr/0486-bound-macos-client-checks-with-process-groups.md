---
title: ADR 0486 — Bound macOS client checks with process groups
description: Use the Dispatcher's process cleanup on macOS without requiring GNU timeout.
---

- Status: Accepted
- Date: 2026-12-16
- Scope: Client checks on macOS only. Neither Grok nor OpenCode is enabled for Dispatched or hosted work on macOS by this change.
- Related: [ADR 0449](0449-istaryo-starts-grok-and-opencode-only-where-its-sandbox-holds.md), [ADR 0269](0269-the-dispatcher-starts-cursor-cli-on-macos-where-its-sandbox-runs.md)

## Context

The command used to check Grok and OpenCode starts GNU `timeout` before the client.
The Apple Silicon runner lacks this program.
A check can therefore fail before its command even starts, masking the actual availability of the client.

## Decision

Start each native macOS check in its own process group with a fresh marker.
Bound communication with the command and use the Dispatcher's cleanup for the group and any marked descendants when time expires.
Preserve the existing timeout result, captured output and private standard input.
Linux and WSL keep their existing command.

## Rejected alternatives

- Requiring Homebrew coreutils would add an installation prerequisite to client detection.
- Killing only the first process leaves children running and can keep the output pipes open.

## Consequences

The native check can run on a stock Mac.
It does not establish that a client can be safely Dispatched there.
The test-only Seatbelt profile is limited to disposable fixtures pending separate client validation.

## Invalidation conditions

Revisit this if the Dispatcher gains a shared command runner with bounded input and process group cleanup, or if macOS stops exposing the process information the Dispatcher uses.

## Validation

- `test_dispatch_opencode.LimitTests` checks standard input and output without GNU timeout, the timeout error and termination of a command's child process.
- `test_seatbelt` compares the linked worktree write rules in disposable repositories and does not start either client.
- On 2026-12-16, [Apple Silicon job 153708148479](https://github.com/alexandruleca/istaryo/actions/runs/49873677963/job/153708148479) ran both timeout tests and the probe successfully.
  On macOS and Linux under WSL, the probe wrote to scratch and the worktree, committed on `task/probe`, and was refused writes to the home folder, main checkout, protected Git files and refs.
  Both refused the private fixture reads and the connection to a disposable Unix listener named `docker.sock`.
  The Mac runner found neither client on PATH.
  Real Dispatched runs on a Mac and a live Docker daemon remain unverified.
