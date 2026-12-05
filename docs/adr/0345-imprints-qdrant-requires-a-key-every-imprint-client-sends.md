---
title: ADR 0345 — Imprint's Qdrant requires a key every Imprint client sends
description: The managed Qdrant daemon starts with an API key kept in data/qdrant.key, readable by the user alone, and every Imprint client connects with it; a daemon an earlier release started keeps running without one until it is stopped.
---

- Status: Accepted
- Date: 2026-12-05
- Related: [ADR 0063](0063-auto-spawned-local-qdrant-server.md) (the auto-spawned server on loopback), [ADR 0024](0024-enforce-local-service-boundaries.md) (loopback-only services), [ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md) (the dashboard's per-launch secret), [ADR 0204](0204-qdrant-logs-its-own-events-and-its-log-stays-bounded.md) (the daemon's other settings)

## Context

Every Imprint process reaches one Qdrant daemon on loopback ([ADR 0063](0063-auto-spawned-local-qdrant-server.md)).
Loopback keeps other machines out, but not the device's own programs.
Any program running as any user, and a web page the browser lets reach loopback, could read, change or delete every memory in every workspace, since the daemon required nothing.
Imprint's other local services already check who calls: the dashboard API checks the Origin, and its person-only writes need a per-launch secret ([ADR 0320](0320-only-the-persons-dashboard-may-act-for-the-person-on-the-api.md)).

Qdrant has an API key setting (`service.api_key`).
With it set, Qdrant 1.17.1, the pinned release, answers `401` to every request without the key, wrong keys included, and still answers its health probes (`/readyz`, `/healthz`, `/livez`) and its version at `/` without one.
A daemon without a key ignores the header, so a client that sends one works with either.

The audit of 2026-12-05 (T-32wn6) confirmed that the daemon answered collection requests without any credential on dev at 088a054b.

## Decision

- **The managed daemon requires a key.**
  [`qdrant_runner.py`](../../imprint/qdrant_runner.py) starts it with `QDRANT__SERVICE__API_KEY` set to the key and drops an inherited `QDRANT__SERVICE__READ_ONLY_API_KEY`.
- **The key is the installation's own.**
  It is 32 random bytes from `secrets`, kept in `data/qdrant.key`, which is created with mode `0600` by the first process that needs it, under a lock so that processes starting together share one.
  `IMPRINT_QDRANT_API_KEY` overrides the file.
- **Every Imprint client sends it.**
  `qdrant_runner.client()` is the one place a client is made: the vector store, `imprint workspace delete`, `imprint wipe`, the runtime smoke and the memory measurement use it, and the snapshot download sends `qdrant_runner.headers()`.
  It connects over plain HTTP to loopback, as before, and silences the client library's warning about a key over HTTP: the key keeps out other programs and pages, not someone reading loopback traffic, which needs the same access as reading the key file.
- **A key the server refuses stops the client with the way out.**
  `client()` asks the server how it treats the key (`qdrant_runner.access()`), and on a refusal says to run `imprint server stop`, after which the next command starts the daemon with the key.
- **A daemon an earlier release started keeps running without a key.**
  Clients work with it as before.
  `imprint status` and `imprint doctor` say it requires no key and how to restart it; it requires the key from its next start: after `imprint server stop`, a reboot or `imprint disable`.
- **An external server (`qdrant.no_spawn`) gets a key only when given one**, in `data/qdrant.key` or `IMPRINT_QDRANT_API_KEY`; Imprint never makes one for it.

## Rejected alternatives

- **Restart a keyless daemon on upgrade.**
  Processes of the earlier release (MCP servers that clients keep open, the dashboard until it restarts) send no key, and would lose their memories until restarted.
  A daemon runs until the device restarts or the person stops it, so the key takes effect at a point the person chooses or that restarts every process anyway.
- **Keep the key in `config.json`.**
  `imprint config` and the dashboard's settings print every setting, and the settings API is open to reads ([ADR 0344](0344-the-dashboard-secret-also-guards-the-board-core-memories-skills-sync-and-settings.md)).
- **TLS on loopback.**
  It would need a certificate for every client to trust and would not tell Imprint's processes from other local programs; the key does.
- **A Unix socket or named pipe with file permissions.**
  Qdrant serves TCP only.

## Consequences

- Programs on the device without the key file can no longer read or change memories through Qdrant, and neither can a web page that reaches loopback.
  A program running as the same user can still read `data/qdrant.key`, as it can read Qdrant's storage folder; the key does not stop it.
- After an upgrade, the daemon requires the key only once it is restarted; until then `imprint status` shows the warning.
- A process of an earlier release that connects to a daemon started with the key gets `401` and must be restarted (a client reconnect, or `imprint ui restart`).
- Tools that called Qdrant's HTTP API directly need the key from `data/qdrant.key`, sent as the `api-key` header.
- Deleting or replacing `data/qdrant.key` while the daemon runs makes every client refuse to start until `imprint server stop`.

## Invalidation conditions

- If Qdrant gains Unix-socket or named-pipe serving, then file permissions on the socket replace the key.
- If Qdrant stops exempting its health probes from the key, then `is_running()` sends the key too.
- If a later Qdrant release changes how it answers a wrong or missing key, then `access()` and its tests follow it.

## Validation

On 2026-12-05, in WSL on Linux x64, with the repository's virtual environment and Qdrant v1.17.1 downloaded through the runner (its digest checked):
- `tests/test_qdrant_security.py`'s `QdrantKeyTests`: the daemon's environment carries the key from `data/qdrant.key` (mode `0600`) and not an inherited read-only key; 16 concurrent callers get one key; the variable overrides the file; an external server gets none unless given; `access()` tells `key`, `open`, `refused` and `unknown` apart; the client is made with the key over HTTP without a warning; a refused key raises with `imprint server stop`.
- Against the real binary: a keyless daemon left by an earlier release answered `200` without a key and reported `open`; after `qdrant_runner.stop()` the next `client()` started it with the key; `/collections` answered `401` without a key and with a wrong one and `200` with it, `/readyz` `200` without; the points written before the restart were there; a replaced key file made `client()` refuse with the way out.
- `scripts/smoke-runtime.py --with-storage`, which CI runs, passes and checks that its daemon requires the key.
- The Go CLI builds and `go vet ./cmd/` passes with Go 1.27.4.

Not verified: Windows and macOS (the file mode is POSIX-only; on Windows the key file has the data folder's permissions), and the desktop app's packaged runtime.
