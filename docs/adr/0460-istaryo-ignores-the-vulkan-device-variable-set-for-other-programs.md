---
title: ADR 0460 — Istaryo ignores the Vulkan device variable set for other programs
description: Istaryo drops GGML_VK_VISIBLE_DEVICES from its own processes and from setup's GPU check, so a value set for another llama.cpp program cannot hide the GPU; model.gpu_device alone picks it.
---

- Status: Accepted
- Date: 2026-12-16
- Amends: [ADR 0087](0087-llama-cpp-runs-each-model-on-one-gpu.md) — `GGML_VK_VISIBLE_DEVICES` is dropped, not only unused
- Related: [ADR 0049](0049-llama-gpu-offload-through-vulkan-wheels.md), [ADR 0125](0125-integrated-gpus-can-be-chosen-beside-a-discrete-one.md)

## Context

On 2026-12-16 the user's Windows desktop embedded on the CPU although it has a Radeon 8060S and the `gpu` install profile. The Windows user variable `GGML_VK_VISIBLE_DEVICES=1` was set on 2026-11-09 for Ollama, when an external GTX 1060 was Vulkan device 0 and the Radeon device 1. With the GTX 1060 unplugged, the Radeon is device 0. llama.cpp then printed `Invalid device index 1 in GGML_VK_VISIBLE_DEVICES` and listed no GPU.

Setup keeps llama.cpp's GPU build only when that build finds a GPU (ADR 0049). During the update to v0.78.0 its check found none, so it installed the CPU build and wrote one line to its log. `istaryo doctor` said that llama.cpp found no GPU it can use, not that the GPU build was gone.

ADRs 0087 and 0125 rejected the variable as the way Istaryo picks a GPU, but Istaryo's processes still inherited it.

## Decision

- `imprint/llama_runtime.py` removes `GGML_VK_VISIBLE_DEVICES` from its process when it is imported. Every model loads through this module, and llama.cpp reads the variable once, when it first lists devices.
- Setup removes it before it checks whether the GPU build finds a GPU.
- When setup falls back to the CPU build, it warns and shows what llama.cpp said. Doctor and Settings tell an installed CPU build apart from a GPU build that finds no GPU.

## Rejected alternatives

- **Honour the variable and only explain it.** Its index changes meaning when an external GPU is plugged in or out, and `model.gpu_device` already chooses among the GPUs llama.cpp lists.
- **Ignore it only when it names no GPU.** llama.cpp reads it once per process, so finding that out takes a second process for each start, and an index that names the wrong GPU would still count.

## Consequences

- A value set for Ollama or another program no longer affects Istaryo. That program still reads it.
- Nobody can hide a GPU from Istaryo with this variable. `model.gpu_device` picks another GPU, and `model.device` and the GPU layer settings keep models on the CPU.
- Programs an Istaryo process starts after it loads `llama_runtime`, Dispatched sessions included, do not see the variable.
- `CUDA_VISIBLE_DEVICES` still counts: it concerns ONNX Runtime's CUDA build, not llama.cpp's Vulkan build.

## Invalidation conditions

- If listing a GPU crashes llama.cpp on some machine, so that hiding it is the only cure, then honour the variable there or add a setting that hides a GPU.
- If llama.cpp takes the list of visible devices through its API, then pass the choice there and drop this.

## Validation

On 2026-12-16, on the user's desktop (Windows 11 x64, Radeon 8060S, llama-cpp-python 0.3.36 with Vulkan):

- With `GGML_VK_VISIBLE_DEVICES=1`, setup's check printed False and v0.78.0's doctor reported the CPU. With the variable removed, `istaryo setup` kept the GPU build and doctor named the Radeon.
- With the variable set to 1, this change's `llama_runtime.gpus()` listed the Radeon, also when `llama_cpp` was imported first, and its doctor check named it. `tests/test_llama_runtime.py` passed there.
- Embedding 16 excerpts (8,255 tokens) ran at 1,395 tokens/s on the Radeon and 180 on 8 CPU threads, while another job kept the processor at 93%. The vectors matched at cosine 0.9997 or more. The CPU figure is low because of that load.

On Linux the changed Python and Go tests pass, and each new test for the variable fails without its part of the fix.

Not verified: this change's setup on Windows, a machine with several GPUs, and Linux with the Vulkan build.
