---
title: ADR 0481 — The Windows desktop waits for setup before replacing a stopped service
description: The Windows desktop defers starting the service while setup holds the runtime lock and retries a failed start when the installer reopens the app.
---

- Status: Accepted
- Date: 2026-12-16
- Related: [ADR 0084](0084-setup-frees-the-runtime-before-replacing-its-files.md), [ADR 0050](0050-registered-dashboard-server-and-supervised-restart.md)

## Context

During three Windows updates the desktop started before provisioning ended and the dashboard stayed down.
Setup frees the runtime by stopping unregistered processes, including a Python child still waiting for the runtime lock.
That exit carries no restart request.
A second launch can reach the same Electron process at its error screen.

## Decision

On Windows the desktop checks for a sharing violation when reading the runtime lock before spawning Python and when its child fails.
Setup locks the whole file, whereas a released lock leaves a readable file.
While busy, the owner defers the start and checks again every 250 milliseconds, allowing a full readiness interval after setup.
A second launch in the error state uses the existing retry path.
Explicit quit cancels a pending start.

## Rejected alternatives

Retrying every failure could conceal a broken runtime in a restart loop.
Waiting only inside Python leaves that process exposed to setup before it registers.

## Consequences

An exit during setup can recover without a person opening the dashboard.
An unrelated failure outside setup still reaches the error screen.
Already running older desktop code gains this recovery after it is replaced and reopened.

## Invalidation conditions

If setup changes its lock range or stops using the Windows file lock, replace the busy check and repeat the interrupted startup test.

## Validation

The desktop tests passed on Windows and Linux.
A native Windows trial used a disposable interpreter, the Go runtime lock and freeRuntime, a real desktop server and a test CLI version.
Both an interrupted waiting child and a cold start returned the replacement version from /api/version after release.
The trial did not install a release over an existing user profile.
