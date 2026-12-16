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
Two entries were not rewritten: Claude Code's was only checked for its presence, and the one releases before [ADR 0057](0057-copilot-home-as-store-config-and-hook-root.md) wrote for VS Code was left alone.
Setup now puts `-P` into both when they are as an earlier release wrote them, in the file itself, and leaves everything else in them.
An entry the person wrote in their own way stays as it is.

**The start folder's settings and programs do not count either.**

- FastMCP takes settings from a `.env` in the start folder. One with `FASTMCP_TRANSPORT=http` made the server listen on the network without a sign-in, and an unknown value stopped it. Istaryo turns that file off and names stdio as the server's transport.
- Windows looks for a program in the start folder before `PATH`, so a project's `git.exe` ran when Istaryo started `git`. Istaryo sets `NoDefaultCurrentDirectoryInExePath` for itself.
- `uv` takes package settings from a `uv.toml` in the start folder, and another package index could supply the build tools of a package. Setup has `uv` work in Istaryo's own folder. The person's own `uv` settings still count.

Agents that Istaryo starts get neither of the first two variables: their project may need its `.env` and its folder.

## Rejected alternatives

- **`PYTHONSAFEPATH` in each entry's environment.** It has the same effect and passes to every process Istaryo starts, among them agents and the person's own Python programs, which may need their folder.
- **`-I` everywhere.** It also ignores `PYTHONPATH`, which is how Istaryo is found.
- **Starting the server in Istaryo's own folder.** The start folder is how the server knows the project.
- **Removing the folder from the module path as Istaryo's first step.** A file named `imprint` in the project runs before that step.
- **Renewing Claude Code's entry with `claude mcp remove` and `claude mcp add`.** When `add` failed the entry was gone, with the variables the person had put in it. On Windows `claude.cmd` also cuts a value at `&`.
- **`UV_NO_CONFIG` for setup.** It turns off the person's own `uv` settings too, such as a company's package index.

## Consequences

- A client that runs while Istaryo updates keeps its old server until it starts a new one.
- An entry written by hand, and one in a client's configuration that setup does not know, keeps loading code from the start folder until the person adds `-P`.
- Hooks name their script by its path. Python then looks in the script's folder instead of the current one, so they are not affected.
- A command for development such as `python -m imprint.api --dev`, typed in a checkout, still loads the checkout's code. That is its purpose.
- Setup writes Claude Code's `~/.claude.json` once, as disconnect already does. Should a running Claude Code write it in the same moment, one of the two changes is lost; a lost `-P` is added by the next setup.
- A `.env` in the project no longer configures Istaryo's server. FastMCP settings in the client's entry still do, except for the transport.

## Invalidation conditions

- If a client stops starting the server in the project's folder, or names the folder in another way, the server can start in a folder of Istaryo's own.
- If a supported Python no longer has `-P`, choose again.

## Validation

- `cmd/start_folder_test.go` runs setup for each client in a scratch home, then starts the command from the entry it wrote in a folder with a planted `json.py` and `imprint` package. None of the planted files ran, for eight clients on Linux and for Claude Desktop's command through `wsl.exe` from its inner command on. The same start without `-P` ran them.
- The same file covers the entries of earlier releases for Claude Code and VS Code, the macOS package's among them, the folder `uv` works in, the Go runner, and a search for starts that go around it.
- `tests/test_mcp_contract.py` starts the real server in a project whose `.env` names another transport and an unknown log level.
- On native Windows a project's `git.exe` ran before the change and does not after it.
- `tests/test_start_folder.py` searches Istaryo's Python, the desktop app, the container and the installers for a start without `-P` or `-I`, starts each queue job in such a folder, and runs a job with nothing but its own environment to find Istaryo.
- By hand on 2026-12-16 in WSL: the real server, started in a folder with a planted `json.py`, ran it and died without `-P`, and answered a client with `-P`. Claude Code's real `claude mcp add` wrote the entry with the kept variables in a scratch profile.
- The test files passed on native Windows as well.
- Not verified: an update of an installed release, and anything on a real Mac. The macOS package's entry was tested on Linux with the check for macOS taken out.
