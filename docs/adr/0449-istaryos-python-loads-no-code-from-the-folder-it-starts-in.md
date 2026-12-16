---
title: ADR 0449 — Istaryo's Python loads no code from the folder it starts in
description: Every start of Istaryo's Python passes -P, so a project's own files never run in place of Python's or Istaryo's modules; setup and updates renew the entries of connected clients.
---

- Status: Accepted
- Date: 2026-12-16
- Related: [ADR 0026](0026-windows-installer-wsl-client-bridge.md) (the WSL bridge, which already leaves the folder out), [ADR 0072](0072-projects-name-their-workspace-and-each-device-approves-it.md) (why the server starts in the project's folder), [ADR 0448](0448-a-client-without-a-full-sandbox-runs-inside-istaryos.md) (the server outside a sandbox)

## Context

`python -m` and `python -c` look for modules in the current folder first, before Python's own library and before `PYTHONPATH`.
Clients start Istaryo's MCP server in the person's project, because the folder names the project and its workspace.
The `istaryo` command starts its Python wherever the person stands.

On 2026-12-16 a folder holding only an `httpx.py` was enough: `python -m imprint`, started as clients start it, ran that file.
A repository the person opens could so run its own code through Istaryo, outside the client's sandbox and without its approval prompt.
The same rule caused two quieter faults: a project with a module named like one of Istaryo's could break the server, and in a checkout of Istaryo the checkout's version learned conversations against the installed one's data.

## Decision

**Every start of Istaryo's Python passes `-P`**, which leaves the start folder out of the module path.
Installs need Python 3.12, and `-P` exists since 3.11.

- The entries setup writes for clients hold `-P -m imprint`.
- The Go command starts Python only through `runner.Python` and `runner.PythonOutput`, which add it.
- Istaryo's own Python, the desktop app and the container's entrypoint write it out where they start a process.
- A script that runs in a WSL distribution's own `python3`, which may be older, gets `-I`.

**A process is told where Istaryo is.** Some starts relied on the start folder being Istaryo's own.
They pass `PYTHONPATH` now.

**Connected clients get it with the next update.** An update runs setup, and setup rewrites the entry of each installed client that differs.
Claude Code's entry was only checked for its presence. Setup now registers it again when it is the one an earlier release wrote, and keeps the variables the person added.
An entry the person wrote in their own way stays as it is.

## Rejected alternatives

- **`PYTHONSAFEPATH` in each entry's environment.** It has the same effect and passes to every process Istaryo starts, among them agents and the person's own Python programs, which may need their folder.
- **`-I` everywhere.** It also ignores `PYTHONPATH`, which is how Istaryo is found.
- **Starting the server in Istaryo's own folder.** The start folder is how the server knows the project.
- **Removing the folder from the module path as Istaryo's first step.** A file named `imprint` in the project runs before that step.

## Consequences

- A client that runs while Istaryo updates keeps its old server until it starts a new one.
- An entry written by hand, and one in a client's configuration that setup does not know, keeps loading code from the start folder until the person adds `-P`.
- Hooks name their script by its path. Python then looks in the script's folder instead of the current one, so they are not affected.
- A command for development such as `python -m imprint.api --dev`, typed in a checkout, still loads the checkout's code. That is its purpose.
- `uv` reads `uv.toml` from the folder setup is started in. Releases install packages by their hashes, so a project's settings cannot bring in another package.

## Invalidation conditions

- If a client stops starting the server in the project's folder, or names the folder in another way, the server can start in a folder of Istaryo's own.
- If a supported Python no longer has `-P`, choose again.

## Validation

- `cmd/start_folder_test.go` runs setup for each client in a scratch home, then starts the command from the entry it wrote in a folder with a planted `json.py` and `imprint` package. None of the planted files ran, for eight clients on Linux and for Claude Desktop's command through `wsl.exe` from its inner command on. The same start without `-P` ran them.
- The same file covers Claude Code's renewed entry, the Go runner, and a search for starts that go around it.
- `tests/test_start_folder.py` searches Istaryo's Python, the desktop app, the container and the installers for a start without `-P` or `-I`, starts each queue job in such a folder, and runs a job with nothing but its own environment to find Istaryo.
- By hand on 2026-12-16 in WSL: the real server, started in a folder with a planted `json.py`, ran it and died without `-P`, and answered a client with `-P`. Claude Code's real `claude mcp add` wrote the entry with the kept variables in a scratch profile.
- Both test files passed on native Windows as well.
- Not verified: an update of an installed release.
