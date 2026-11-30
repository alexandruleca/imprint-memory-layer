---
title: ADR 0260 — Dispatched Codex sessions may reach loopback addresses
description: On Linux and in WSL, the Codex runner turns on Codex's network proxy with a permission profile that allows local binding, so a Dispatched session's commands bind and connect on a loopback of their own while the device's services and every outside address stay unreachable.
---

- Status: Accepted
- Date: 2026-11-29
- Scope: Codex 0.171 on Linux, WSL included. On Windows and macOS the Codex runner's command line is unchanged.
- Amends: [ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md) — its "Runners": the Codex command line gains Codex's network proxy and a permission profile of Imprint's own where the binary that starts offers them; and its refused flags: Codex settings that would open network beyond loopback
- Related: [ADR 0221](0221-dispatched-sessions-review-tasks-in-review-with-another-client.md) (reviews in another client), [ADR 0229](0229-dispatched-sessions-cannot-switch-the-dispatcher-on-or-start-more-sessions.md) (what the dashboard's API refuses a Dispatched session)

## Context

Codex does most Dispatched reviews on Northrend, beside Claude Code's work. On Linux, its workspace-write sandbox refuses every socket, loopback included. On 2026-11-29 three reviews said they could not run part of the tests:

- T-2jctz: "The sandbox blocked Playwright's local server".
- T-xrrmd: "The sandbox blocked Playwright's local server" and "the broader Go suite hit the sandbox's loopback restriction".
- T-qhy1a: "The full Go suite was blocked by sandbox restrictions on loopback sockets".

Codex 0.171 has an `allow_local_binding` setting and a loopback network proxy (strings in its binary). Whether they allow loopback alone, with outside network still off, was found by the runs in *Validation*. What they showed, on WSL Ubuntu 26.04:

| Settings | Loopback inside the sandbox | The device's loopback services | Outside |
| --- | --- | --- | --- |
| workspace-write, as the runner ran it | refused (`EPERM`) | refused | refused |
| a permission profile with `network.enabled = true` alone | open | open | open |
| that profile with `--enable network_proxy` | open, but clients that honour the proxy variables get 403 from the proxy for their own servers | unreachable | unreachable; the proxy refuses it |
| that profile with `--enable network_proxy` and `allow_local_binding = true` | open, local addresses in `NO_PROXY` | unreachable | unreachable; the proxy refuses it |

With the proxy, Codex runs commands in a network namespace of their own, so their 127.0.0.1 is not the device's. Its HTTP and SOCKS5 proxies, which allow no domain, refused the device's 127.0.0.1, `localhost`, `::1`, the LAN and the internet with 403 or SOCKS reply 2.

On Windows the sandbox works another way: plain workspace-write already lets commands bind and connect on loopback and reach the device's own services there, while outside addresses are refused, and the same profile with the proxy opened every address.

## Decision

On Linux and in WSL, the Codex runner adds to its command line:

```
--enable network_proxy
-c default_permissions="imprint-dispatch"
-c permissions.imprint-dispatch.extends=":workspace"
-c permissions.imprint-dispatch.network.enabled=true
-c permissions.imprint-dispatch.network.allow_local_binding=true
```

`imprint-dispatch` is a permission profile of Imprint's own: the workspace-write sandbox, with its writable roots, and network only through Codex's proxy, which allows no domain.

- **Where it is offered.** As a run starts, after its claim reached the paired devices and just before the client's process, the runner asks the binary that run starts what it may do where it runs, in the worktree it starts in (`Runner.offers`, through `clients.offers`; `wsl.exe --cd` in a distribution, as the launch does), and only that answer goes into the command line. Codex offers loopback only on Linux or in a WSL distribution, only when that binary is a Linux program, and only while its `codex features list` lists `network_proxy` at a stage other than removed: Codex accepts a removed feature's name without a word but drops what it did, and network enabled without the proxy opens everything. A listing that fails, times out or leaves the feature out leaves the flags off. The hourly client check is never asked: a Codex updated in place, or another one its setting names, since that check would otherwise get the profile without the proxy.
- **A Linux program, by the file that starts.** WSL runs a Windows executable through interop, from a path its setting names or from the Windows folders on PATH, and a Windows Codex lists `network_proxy` as live too, so neither the distribution nor the path is proof. A shell probe where Codex runs (`runners.LINUX_PROBE`) follows the binary's links and reads the file's first bytes, answering between two markers so that a warning `wsl.exe` prints on every call neither counts nor turns loopback off, and the runner accepts two answers: an ELF executable, or Codex's npm launcher: the file `@openai/codex` publishes as its `bin/codex.js`, its links followed to a path ending in `node_modules/@openai/codex/bin/codex.js`, whose first line names `node` and nothing else, with `node`, as found on that PATH, an ELF (the launcher starts the build for the platform its node runs on). Anything else leaves the flags off: a Windows executable (`MZ`), a wrapper script, which may start anything, a Node script elsewhere included (a wrapper of the person's could start a Windows Codex, which lists the live proxy too), a script under another program, a file the probe cannot read, a probe that fails.
- **Nothing found from a folder.** A file looked up from the folder a command runs in may be another file in the worktree than in the folder the probe ran in, so the runner never relies on one: a relative binary is not probed, and a launcher whose first line names a relative interpreter (the kernel looks it up from the folder), or names `node` through `env` on a PATH with an empty or relative entry, leaves the flags off, wherever the probe runs.
- **Elsewhere** the command line stays as it was: on Windows the sandbox already reaches loopback, and the profile there opens all network; on macOS it was never run.
- **Refused for every runner**, as the bypass flags are, with each `-c` setting read as Codex reads it (TOML, inline tables opened): `sandbox_workspace_write.network_access` on, network enabled without `--enable network_proxy`, `--disable network_proxy` or `features.network_proxy=false`, a domain allowed through the proxy, any of its `dangerously_` settings, and `danger-full-access` in any form (`-s`, `--sandbox=`, a quoted `-c` value, the built-in `:danger-full-access` profile). A short option's value counts however it is written, separate, after `=` or attached (`-cKEY=VALUE`, `-sdanger-full-access`), as Codex's parser accepts all three.

## Rejected alternatives

- **`sandbox_workspace_write.network_access=true`.** It opens all network to an unattended session.
- **`danger-full-access`.** It is a refused flag ([ADR 0222](0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)).
- **A permission profile with `network.enabled = true` without the proxy.** The run showed every address open, the device's loopback services, the LAN and the internet.
- **The proxy without `allow_local_binding`.** Loopback opens, but `NO_PROXY` is empty: clients that honour the proxy variables (Python's urllib, Node with `NODE_USE_ENV_PROXY`, which Codex sets) send requests for their own test servers to the proxy, which answers 403.
- **The same flags on Windows.** The run there opened every address.
- **Taking the place as proof: a Linux runtime, a WSL distribution, a Linux-looking path.** From WSL, the VS Code extension's Windows `codex.exe` ran through interop and listed `network_proxy` as experimental, as the Linux build does, so it would have been given the profile that opens every address on Windows. Any script whose interpreter is a Linux program was rejected for the same reason: a `#!/bin/sh` wrapper can `exec` a Windows `codex.exe`.
- **Asking from the Dispatcher's own folder.** A Codex review built a launcher that names `node` through `env`, with a relative PATH entry: the probe answered yes from the Dispatcher's folder and no from the worktree, so the run would have started a node that was never probed. `codex features list` read the Dispatcher's folder too, not the one the run reads its settings in. Asking in the worktree alone still leaves the probe and the launch reading a folder twice, so a folder-relative lookup is refused as well.
- **Leaving it as it is.** Reviews would keep skipping browser and server tests.

## Consequences

- Codex reviews and work on Linux and in WSL can run Playwright, local API servers and the Go suite's loopback tests.
- A session's loopback is its own: it cannot reach the dashboard's API or any other service on the device's loopback, which it could not reach before either.
- A test that needs a service already running on the device (a database, the dashboard) still cannot reach it; the reviewer says which tests it could not run.
- The flags rest on an experimental Codex feature. A Codex release that removes it turns loopback off again rather than opening the network; one that changes what it does is covered by the conditions below.
- On Windows nothing changes: Codex sessions there already reach loopback, the device's services included.
- A Codex started through a wrapper script of the person's own, or through a launcher other than node, runs without loopback even when it is a Linux build: the probe cannot tell what a wrapper starts. So does one whose launcher finds node through an empty or relative PATH entry.
- Each run starts two short commands where Codex runs, in its worktree, before the client: the probe and `codex features list`.

## Invalidation conditions

- If a Codex release lets a command under this profile reach the device's own loopback services or an outside address, stop passing the flags until a new record decides.
- If Codex's network proxy becomes stable and its profile settings are renamed, update the flags; if the proxy is removed, drop them.
- If Codex's Windows or macOS sandbox gives commands a loopback of their own with outside network off, pass the matching settings there too.
- If Codex's npm launcher stops choosing the build by its node's platform, or Codex ships a Linux launcher of another kind, revisit which files the probe accepts.
- If a test that a Dispatched session must run needs a service on the device's loopback, decide in a new record which ports to open, if any.

## Validation

- 2026-11-30, the fourth review's two findings: a Node script whose node is an ELF but which is not Codex's launcher in its package (a wrapper starting `/mnt/c/.../codex.exe`, the launcher's text copied elsewhere, a `codex/bin/codex.js` outside `node_modules/@openai`) gets no flags, in the real probe on Linux files and in the simulated answers for every place; the launcher reached through a bin link, and in npm's, bun's or pnpm's global folder, still does. `-csandbox_workspace_write.network_access=true`, `-cfeatures.network_proxy=false`, an attached quoted `sandbox_mode`, `-sdanger-full-access` and `-s=danger-full-access` are refused. Each case failed on 609a62b. `test_dispatch_run`, `test_dispatch_clients`, `test_dispatch_wsl` and `test_adr_records` pass on Linux (WSL Ubuntu 26.04); the launcher's path was taken from `codex-cli/package.json` (`"bin": {"codex": "bin/codex.js"}`), not from an npm install on this device.
- Codex 0.171.0-alpha.13.2 (the VS Code extension's Linux binary) on WSL Ubuntu 26.04, 2026-11-29, a probe that binds and connects on 127.0.0.1 and ::1, connects to 1.1.1.1:443 and the LAN gateway, resolves a name, sends HTTP, CONNECT and SOCKS5 requests to Codex's proxies, and fetches a server on the device's 127.0.0.1, under `codex sandbox` with each row of the table in *Context*; the results are the table's. Written as an inline table (`network={enabled=true}`) without the proxy, the profile also opened every address, which is why the check reads settings as TOML.
- A real run of `codex exec --approve-for-me` with the runner's command line and these flags, in a throwaway repository: the probe's bind and connect on 127.0.0.1 and ::1 succeeded, 1.1.1.1 and the LAN gave `ENETUNREACH` and no name resolved. A second run, asked to run a folder's tests and to check a dev server on the device: two tests that start an HTTP server on 127.0.0.1 and fetch it by `127.0.0.1` and by `localhost` passed, and `curl` to the server on the device's 127.0.0.1 failed with exit 7. Neither run asked for escalation.
- The same build's Windows binary, `codex sandbox` from the Windows 11 host: plain workspace-write reached loopback and a server on the device's 127.0.0.1 and refused 1.1.1.1 (`WinError 10013`); with the profile and the proxy, 1.1.1.1 and the LAN were reachable.
- The probe and `offers` with the same build on 2026-11-29, from WSL and from the Windows runtime through `wsl.exe -d Ubuntu-26.04`: the extension's Linux `codex` answered as an ELF (`7f454c46`) and was offered loopback; its Windows `codex.exe`, named by its `/mnt/c/...` path, ran through interop, listed `network_proxy` as experimental, answered as `MZ` (`4d5a7800`) and was offered nothing (a Codex review's finding: before the probe it would have got the profile). The probe gave the same answers under bash as under dash.
- A Codex review's case, with the real probe on 2026-11-29: a `#!/usr/bin/env node` launcher with `PATH=bin:…` was a Linux program from a folder whose `bin/node` is an ELF and was not from one where it is a script. Before the change the probe ran in the Dispatcher's folder, and the client started in the worktree. Now the probe answers no from both folders, and the probe and `codex features list` run in the worktree.
- `tests/test_dispatch_run.py`: the command line with and without loopback, its settings parsed as TOML, every refused form above, and what `offers` returns on Linux, in WSL, elsewhere, with the feature removed or missing, and when `codex features list` fails; which probe answers earn loopback, wherever Codex runs and with `wsl.exe` warnings around them, the features never asked otherwise; and, on Linux and macOS, the probe itself on real files: an ELF and a link to one, the npm launcher under an ELF node, a `MZ` file, a wrapper script, the launcher without node, under a node that is a script, under `env -S` or with a CRLF first line, a folder and a missing file; from two folders, one whose `node` and `bin/node` are an ELF and one where they are scripts, a launcher found through an empty, `.` or relative PATH entry, a `#!node` or `#!bin/env node` line and a relative binary are refused from both, and a node on absolute entries alone is accepted from any folder. `tests/test_dispatch_clients.py`: a run with a faked Codex gets the flags on Linux and not off Linux, once the feature is removed or when it is not a Linux program, and gets none when, after an hourly check that saw the proxy, the binary at that path or one its setting now names lists it as removed (a Codex review's finding: with the check's answer carried into the run, both got the profile); the faked Codex, a Python script, gets no flags from the real probe; the probe and `codex features list` run in the worktree the client starts in, not the Dispatcher's folder (both checks failed before the change). `tests/test_dispatch_wsl.py`: in a distribution they go through `wsl.exe --cd` the worktree. The `test_dispatch_*` modules pass on Linux and Windows.
- Not run: a Dispatched Codex review through the Dispatcher itself with these flags, and macOS.
