---
title: ADR 0436 — Agents know the device and platform they run on
description: The MCP handshake carries one line naming the device, its OS and version, architecture, Apple Silicon, the WSL distribution a session runs in and where embeddings run; device_context returns the same facts as a platform object, and a Dispatched session's prompt names them.
---

- Status: Accepted
- Date: 2026-12-15
- Related: [ADR 0026](0026-windows-installer-wsl-client-bridge.md) (WSL clients of a Windows runtime), [ADR 0086](0086-embeddings-run-on-llama-cpp-without-cuda.md) and [ADR 0087](0087-llama-cpp-runs-each-model-on-one-gpu.md) (where embeddings run), [ADR 0170](0170-skills-and-personas-reach-every-mcp-client-through-imprints-server.md) (the handshake's other blocks), [Device provenance](../devices.md), [MCP tools](../mcp.md)

## Context

Alex asked on 2026-12-15 that agents know by default which OS they run on, and whether it is ARM, x64 or Apple Silicon, so Tasks can later be marked for a platform (Feature T-2n2qg).

An agent learned the device only by calling `device_context`.
That tool returned `{id, name, os}`, with `os` from `platform.system()`, and nothing about the architecture, the OS version or the accelerator.
Two cases misled agents:
- A Claude Code or Codex session in WSL talks to the Istaryo runtime on the Windows host (ADR 0026). Its server process reports `windows`, while the agent's shell, builds and tests run in Linux.
- Nothing told a session on an Apple Silicon Mac that it was on arm64 with MLX. Work that needs that Mac (T-6y1f8) had to say so in prose.

The handshake instructions (`_instructions` in `imprint/server.py`) reach every MCP client at connect: Imprint's own text, the user's guidelines (ADR 0129) and the skills index (ADR 0170).
`imprint/dispatch/dispatched.py` builds a Dispatched session's whole prompt.

## Decision

`imprint/platform_profile.py` computes the facts, with no network and no GPU probe:
- **Device:** the device name.
- **OS:** `windows`, `linux` or `macos`, and the version people say:
  - Windows 11 is recognized by a build of 22000 or higher when Python still calls it release 10, and a server keeps its own release name (`2025Server`);
  - the macOS version;
  - the Linux distribution's `PRETTY_NAME`, falling back to the kernel release.
- **Architecture:** `x64` or `arm64`.
  - It is the machine's own: an x64 build under Rosetta reports `arm64`.
  - Apple Silicon means `macos` on `arm64`.
- **WSL:** the distribution a session runs in.
  - A Windows server serving a WSL client reads it from `IMPRINT_WSL_DISTRO`.
  - A server inside WSL reads it from `WSL_DISTRO_NAME`, or only learns it is WSL from `/proc/version`.
- **Where embeddings run:** the label the embedding runtime recorded in `data/platform.json` the last time it loaded, in the doctor's words: `GPU: <name>`, `CPU`, `MLX GPU (Apple Silicon)` or `MLX CPU`. The handshake never imports llama.cpp to find it.

A session inside WSL counts as `linux`, whether its server runs in the distribution or on the Windows host.
Only a native Windows session counts as `windows`.
`task_platform()` gives that session OS with the architecture, for matching a Task's platform in a later part of the Feature.

Agents get the facts in three places:
- **The handshake.** It carries one line after Imprint's own text and before the user's guidelines, at most 200 characters, for example `This device: Dalaran, macOS 15.2, arm64 (Apple Silicon); embeddings on MLX GPU (Apple Silicon).`
  - A WSL session's line adds `; this session runs in WSL (Ubuntu), Linux`.
  - A device whose facts cannot be read leaves the line out.
- **`device_context`.** It returns the facts as a `platform` object beside `device`.
- **A Dispatched session's prompt.** It has a `- Device:` line. A run in a WSL distribution, whose worktree is a Linux path there, runs the session in Linux.

## Rejected alternatives

- **RAM, CPU core counts and the GPU's memory.**
  - These change what a Task can run, but no Task asked for them, and they would lengthen every handshake.
  - A GPU requirement comes later, with the field that needs it (T-2n2qg, P4).
- **Facts only in `device_context`, as before.**
  - Agents call it rarely: the session that asked for this Feature did not know its platform until it looked.
  - A line in the handshake costs about 25 tokens a session.
- **Probing the GPU at connect.**
  - `llama_runtime.gpus()` imports llama.cpp and enumerates devices. That takes seconds on a cold start, in a path that must answer at once.
  - The label from the last model load is right in practice, because the setting that moves embeddings (`model.device`, `model.gpu_device`) reloads the model, which records the new place.
- **Calling a WSL session `windows`, because its server is.**
  - The agent's commands run in Linux, so the platform is wrong for every build and test (T-2n2qg, P6).

## Consequences

- Every client's first context names the platform, so an agent can choose commands and judge whether work fits the device without a tool call.
- `data/platform.json` is device-local and never syncs. It is empty until the embedding model first loads, and the line then has no accelerator.
- A label can be stale after a driver change that leaves the settings alone. It updates at the next model load.
- The handshake text depends on the environment. Tests that compare it whole must patch the platform or allow for the line.

## Invalidation conditions

- If MCP clients gain a standard field for the host's platform, then the handshake line repeats it and should go.
- If agents need a GPU or memory class to choose work (a Task platform field for GPUs), then `platform_profile` adds it, and this record is amended with what the line carries.
- If a session can run on another device than its server (a remote runtime), then the line must name the session's device, not the server's.

## Validation

Run on Northrend (WSL2 Ubuntu on Windows 11, x64) on 2026-12-15:
- `tests/test_platform_profile.py` mocks the platform calls for:
  - native Windows 11, Windows 10 and Windows Server 2025;
  - a WSL client of a Windows server, and a server inside WSL, with and without its variables;
  - Linux arm64, Linux without `os-release`, and another CPU;
  - Apple Silicon, an x64 build under Rosetta, and an Intel Mac.

  It also checks:
  - the accelerator file, and that loading the model on llama.cpp or MLX records it;
  - the 200-character limit;
  - the line in the handshake for every client name, before the user's guidelines;
  - `device_context`'s `platform` object.
- `tests/test_dispatch_platform.py` checks the Dispatched prompt's device line: a run in a WSL distribution with its Linux worktree path, a worktree on a `\\wsl.localhost` share, and a device that cannot be read.
- `tests/test_dispatch_wsl.py` starts a Task in a distribution and checks that its prompt names the distribution.

Not run: the handshake on a real Mac, on Windows on ARM, and through a WSL client of the Windows runtime. The tests mock those platforms.
