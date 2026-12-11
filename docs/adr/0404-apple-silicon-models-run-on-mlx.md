---
title: ADR 0404 — Apple Silicon models run on MLX
description: Use locked MLX packages for local text, Qwen embeddings and Echo on macOS 14 and newer.
---

- Status: Accepted
- Date: 2026-12-11
- Scope: Apple Silicon macOS releases and their Python environments
- Supersedes: [ADR 0090](0090-macos-installs-llama-cpp-wheels-built-here.md)
- Amends: [ADR 0007](0007-verified-runtime-and-desktop-baseline.md) — macOS minimum version
  - [ADR 0044](0044-native-desktop-voice-platforms.md) — Apple Silicon speech engine
  - [ADR 0047](0047-bundled-private-voice-engine.md) — Apple Silicon release packaging
  - [ADR 0086](0086-embeddings-run-on-llama-cpp-without-cuda.md) — Apple Silicon model execution

## Context

Apple Silicon releases used a repository-built llama.cpp Python wheel for text and embeddings and a separate C++ executable for Echo.
The maintainer requested MLX acceleration on Apple Silicon and approved raising the minimum to macOS 14, the baseline offered by the pinned MLX wheels.

## Decision

Install the hash-locked MLX, MLX LM and MLX Audio wheels on Apple Silicon.
Use revision-pinned Safetensors checkpoints for the default Qwen helper, Qwen embedding backbone and Echo's LFM2.5 Audio.
Keep Echo's private worker process and its authenticated loopback stream.
Choose the Apple GPU when available and use MLX's CPU where configured or when Metal is unavailable.
Use the existing llama.cpp integrations for Linux and Windows.

## Rejected alternatives

Continuing to use the repository's Metal llama.cpp wheel on Apple Silicon would preserve the old macOS baseline and GGUF configuration but would retain the execution path the maintainer requested replacing.

## Consequences

Apple Silicon installers and bootstrap require macOS 14 or newer.
The first use of each model downloads its MLX checkpoint.
A custom local chat or tagger model needs a compatible Safetensors model directory or Hub repository.
The embedding profile changes and triggers the migration in [ADR 0405](0405-reindex-apple-silicon-workspaces-in-place.md).

## Invalidation conditions

If pinned MLX packages cannot execute a supported Apple Silicon model or OS version, reopen the runtime and platform requirements with measurements from the affected hardware.

## Validation

The lock resolves against Apple Silicon macOS 14 wheels for Python 3.12. The pinned embedding, text and speech models ran on MLX CPU on Linux x86_64. Native Metal execution, installer execution and comparative performance require an Apple Silicon runner.
