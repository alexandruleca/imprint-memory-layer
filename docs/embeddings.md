---
title: Embeddings
description: Pinned Qwen3 embeddings, GPU placement, model identity and reindexing.
---

Istaryo embeds code, documents, decisions and conversations locally. Apple Silicon uses MLX with the pinned Qwen3-Embedding-0.6B Safetensors checkpoint and the same query instruction and 2048-token default cap. Windows and Linux use llama.cpp. [ADR 0404](adr/0404-apple-silicon-models-run-on-mlx.md)

On Windows and Linux, the default is [Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B), Apache-2.0, through Qwen's own [GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF), run by llama.cpp (llama-cpp-python 0.3.36). It runs on a GPU when llama.cpp finds one and on the CPU otherwise ([GPU embeddings](#gpu-embeddings), [ADR 0086](adr/0086-embeddings-run-on-llama-cpp-without-cuda.md)). The runtime uses 1024 dimensions and a 2048-token cap. The upstream model's advertised 32K context does not change this runtime cap. Weights download when first needed for a write or reindex. Search uses any available local checkpoint without downloading it.

## Apple Silicon upgrades

After upgrading and restarting connected Istaryo clients, open the dashboard to schedule **Reindex workspace embeddings** for each matching Qwen GGUF workspace in local, Istaryo-managed Qdrant.
Follow progress, cancel, or retry in **Queue**.
Restarting the dashboard also schedules unfinished migrations.
Each job runs in a background process and re-embeds the stored text, including manually stored memories and sources that no longer exist.
It preserves point IDs, memory content, workspace names and data held in the other stores.

Semantic search and indexing in a workspace wait until its job finishes.
Each completed batch has fresh vectors and drops any provisional markers and saved copies of received vectors.
The job checkpoints completed batches and can safely repeat a batch after a stop.
The Apple Silicon upgrade requires macOS 14+.
A backup taken before changing the embedding profile can be used to roll back to the previous runtime.
Older precomputed vector snapshots retain their earlier profile.

For custom or unversioned collections, or a separately managed Qdrant server, keep the original collection and follow the new-workspace instructions below. A custom MLX embedding checkpoint must use the Qwen3 embedding architecture, Safetensors and last-token pooling. Set `model.file` to `auto`. [ADR 0405](adr/0405-reindex-apple-silicon-workspaces-in-place.md)

## Encoding contract

Documents have no instruction prefix. Queries use `Instruct: Retrieve relevant source code, documentation, and engineering decisions for the query\nQuery: <query>`. `model.query_instruction` overrides the task text. Qwen reads its vector at the last token: Istaryo retains the end-of-text token with either runtime, and each input is capped at `model.seq_length` tokens including it, so a long input loses text from its end and keeps that token. Before tokenizing, text is cut to 8 characters per token of the cap (16,384 characters by default). A learned conversation's long tool event, one chunk longer than `chunker.hard_max`, is embedded from a reduced view of its header, opening, error and closing lines instead ([ADR 0162](adr/0162-long-tool-events-are-one-chunk-embedded-from-a-reduced-view.md)). A piece of a data file kept whole is embedded from its digest and a reduced sample of its data ([ADR 0195](adr/0195-data-files-are-kept-whole-and-found-by-a-digest.md)). Vectors are checked for dimension, finite values and nonzero norm, then L2-normalized. Qwen dimensions from 32 through the model's width can be truncated (Matryoshka) and renormalized; changing dimensions requires a new index.

On Windows and Linux the default artifact is `Qwen3-Embedding-0.6B-Q8_0.gguf`, 639 MB, at revision `370f27d7550e0def9b39c1f16d3fbaa13aa67728`. Its SHA256 is checked against the source-controlled profile in [`model_profiles.py`](../imprint/model_profiles.py), once per unchanged file: `<file>.verified.json` beside it records the path, size, modification time and inode the check passed at, and a process that finds them unchanged loads the model without hashing it again ([ADR 0358](adr/0358-a-verified-embedding-gguf-is-hashed-again-only-when-it-changes.md)). The GGUF carries its tokenizer. Models are stored under `data/models/embeddings/<repo-and-revision-key>/`. Custom repositories use `main` unless `model.revision` is explicitly pinned, and must name their GGUF file in `model.file`; only the default artifact has a built-in checksum. Pin custom revisions explicitly: updates to a mutable `main` reference cannot be detected by the configuration fingerprint alone.

Q8_0 matches the full-precision model closely. On 160 real conversation chunks (1,726 tokens on average) and 8 queries, compared with the full-precision model run through transformers in fp32, Q8_0 on an RTX 4080 Laptop GPU had a mean cosine of 0.9994 (minimum 0.995), and its query top 10 matched the full model's 100%; on the CPU, 0.9990 and 95%. The int8 ONNX export used before: 0.84 (minimum 0.74) and 58% ([ADR 0086](adr/0086-embeddings-run-on-llama-cpp-without-cuda.md)).

On Windows and Linux, other models need a GGUF that llama.cpp runs as an embedding model. `model.pooling=auto` uses the last token for Qwen3, CLS for BGE-M3 and the GGUF's own pooling metadata for any other model; `cls`, `mean` and `last` override it. Matryoshka truncation applies to the Qwen3 family only; for other models `model.dim` must equal the model's width. EmbeddingGemma-300M infers 768 dimensions if `model.dim` is not explicitly set, but its legacy prompt contract is not implemented here. Review and test any custom model before use.

## Search without the model

Search reads only, so it never downloads the embedding model.
When the GGUF is missing, or llama.cpp cannot load or run it (a blocked library, a GPU fault, a failed checksum), hybrid search ranks the exact-term channel alone and says so in one line: `Semantic channel unavailable: <reason>. Results are exact-term matches only.`
The `search` tool, `recall` and the dashboard's `/api/search` (`notes`) carry the line; `mode="semantic"` fails with the error, and a missing model is reported as not downloaded on this device.
Storing a memory, `istaryo ingest` or `istaryo learn` downloads a missing model ([ADR 0356](adr/0356-hybrid-search-ranks-the-lexical-channel-alone-when-the-query-cannot-be-embedded.md), [ADR 0357](adr/0357-read-tools-never-download-the-embedding-model.md)).

## Rebuild for a different embedding profile

For workspaces outside the Apple Silicon migration, existing explicit environment/config settings take precedence over these defaults. Restart MCP/dashboard processes after model configuration changes. A release that changes the embedding profile, as the move to llama.cpp did, refuses a collection built by an earlier one with `Embedding profile mismatch`; build a new workspace with the new profile. `istaryo config` lists your overrides. To return to the default profile, reset the `model.*` overrides you did not choose deliberately, then build a new workspace:

```bash
istaryo config reset model.name
istaryo config reset model.revision
istaryo config reset model.file
istaryo config reset model.dim
istaryo config reset model.pooling
istaryo config reset model.query_instruction
istaryo config reset model.device
istaryo config reset model.seq_length
istaryo config reset model.batch_size
istaryo workspace switch qwen-gguf
istaryo ingest /path/to/project
```

A new workspace preserves the old workspace's notes, graph and vectors. Reimport conversations, documents, URLs and durable memories you want available there; indexing a code directory does not reconstruct manually stored notes. Workspace migration and snapshot imports copy existing vectors and cannot convert an old embedding index; live sync between paired devices embeds what it receives under another profile instead ([vectors received through sync](#vectors-received-through-sync)). Back up irreplaceable memories before choosing to wipe instead. No upgrade automatically wipes, switches workspaces or starts a rebuild.

In the dashboard, **Memory index needs rebuilding** reports this compatibility conflict and leaves the workspace menu available to create and switch to a new workspace. The API returns HTTP 409 with `error: "embedding_profile_conflict"` and the rebuild explanation. Earlier releases returned HTTP 500 while the dashboard said **Failed to connect to API** and suggested `istaryo ui start`; restarting the server cannot change a collection's embedding profile. For those releases, `istaryo workspace switch qwen-gguf` followed by reloading the dashboard selects a fresh index while keeping the old one; choose another new name if that workspace already exists. Then reindex and reimport the sources you need.

Qdrant collection metadata stores an embedding fingerprint covering repository, revision, file, dimensions, pooling, query instruction, token cap and encoder version. The runtime refuses a different profile, including equal-dimension changes. Nonempty legacy collections without identity require an explicit rebuild; empty compatible collections can acquire identity. Topic prototypes have separate caches keyed by this fingerprint and label inventory, so old prototypes are not reused.

For a complete refresh **within the same profile**, use:

```bash
istaryo ingest /path/to/project --force
# Or:
istaryo refresh /path/to/project --force
```

`--force` bypasses both unchanged-file hashing and logical-ID vector dedup. It also works for single-file ingest and queued ingest/refresh (`force: true`, optional `batch_size`). The CLI batch size controls source flush grouping; `model.batch_size` controls the texts per embedding call. It preserves source replacement's upsert-before-prune behavior. It cannot resize or relabel an incompatible collection. Indexing failures exit nonzero through the Go CLI rather than printing a successful completion.

## Vectors received through sync

Snapshot imports require matching collection identities.
Live sync keeps vectors made with the receiver's profile and embeds new memories from other profiles on arrival ([ADR 0421](adr/0421-paired-devices-on-different-embedding-profiles-re-embed-what-they-receive.md)).

Between the shipped MLX Safetensors and llama.cpp Q8_0 GGUF checkpoints, that work waits for upkeep ([ADR 0437](adr/0437-synced-memories-of-the-other-embedding-runtime-keep-their-vector-until-upkeep-re-embeds-them.md)).
The receiver computes the other checkpoint's identity using its own dimensions, token cap, pooling and query instruction.
A matching, finite vector of the right dimension is immediately searchable if redaction leaves the text unchanged.
The point carries `vector_provisional=true` and the original `vector_identity`.
[Sync](sync.md#embedding-profile-compatibility) forwards that identity as `embedding_identity`, so a device using the original runtime can keep the vector as its own.

With `sync.reembed_received=true` (the default), [upkeep](queue.md) replaces provisional vectors one embedding call at a time, 8 on a GPU and 1 on the CPU, and removes both markers.
Search and store do not wait for it, and a queued job waits only for the call in hand ([ADR 0468](adr/0468-re-embedding-received-vectors-stays-on-and-gives-way-after-each-embedding-call.md)).
Before replacing a provisional vector from the other shipped runtime, upkeep saves it as little-endian float16 encoded in base64 in `received_vector` and records its original identity in `received_identity` ([ADR 0439](adr/0439-a-device-keeps-the-other-runtimes-vector-and-forwards-it-to-peers-of-that-runtime.md)).
Search uses the new local vector.
Full and delta sync send the saved copy only to a peer that advertises the same embedding identity as that copy.
The two payload fields stay local.
Forced reindexing, restoring a note and scrubbing a secret from the text all discard the saved copy.

Run `istaryo upkeep` to do this in the foreground or `istaryo upkeep --dry-run` to count the vectors waiting.
Turning the switch off leaves those vectors searchable and defers the work until you turn it back on.
Search can mix both runtimes' vectors in the meantime.
Their effect on cosine similarity and ranking has yet to be measured.

## Resource controls

| Setting | Default | Behavior |
| --- | --- | --- |
| `model.device` | `auto` | `auto` embeds on a GPU when llama.cpp finds one and on the CPU otherwise. `cpu` forces the CPU. `gpu` asks for the GPU, and warns and embeds on the CPU when there is none. Changing it installs nothing; running processes use it once they restart. |
| `model.gpu_device` | `auto` | The GPU that runs embeddings and the local LLM. `auto` takes the discrete GPU with the most memory, and an integrated GPU only when there is no discrete one; a number names any GPU Settings lists, discrete ones first, then integrated ones ([ADR 0087](adr/0087-llama-cpp-runs-each-model-on-one-gpu.md), [ADR 0125](adr/0125-integrated-gpus-can-be-chosen-beside-a-discrete-one.md)). |
| `model.batch_size` | `0` | Texts per embedding call. Auto uses 8 on a GPU, where llama.cpp packs them into one pass, and 1 on the CPU, so progress moves after every text. |
| `model.seq_length` | `2048` | Token cap per input, end-of-text token included; long documents are chunked beforehand. |
| `model.threads` | `0` | CPU threads for CPU embedding and the privacy filter; `0` uses half the logical CPUs. |
| `model.idle_seconds` | `120` | Seconds without embedding after which a process frees the model, 0 to 86400. `0` keeps it loaded while the process runs. |

Texts are batched by similar length. Each process that embeds (every MCP server, the dashboard, each learner) loads its own copy of the model, 1 to 2 GB with its compute buffers, and runs one embedding call at a time. It frees the copy after `model.idle_seconds` without an embedding call and loads it again for the next one, which takes one to three seconds, so open agent chats that are not searching or storing hold no model ([ADR 0466](adr/0466-a-process-frees-the-embedding-model-when-it-stops-embedding.md)). A GPU that cannot load the model, for example one with too little free memory, leaves it on the CPU with a note on standard error. Model downloads and runtime overhead still require memory and disk beyond the artifact size.

## GPU embeddings

On Apple Silicon, `model.device=cpu` selects MLX CPU inference. `auto` and `gpu` use the Apple GPU when available. The GPU device selector applies to llama.cpp platforms.

Embeddings run on any GPU llama.cpp's installed build supports: Vulkan on Windows x64 and Linux x64, for NVIDIA, AMD and Intel GPUs through the graphics driver alone. On Apple Silicon, MLX uses the integrated GPU through Metal when available. No CUDA, toolkit or vendor library is installed. The install profile picks the build: `gpu` and `auto` install the GPU build and keep it when llama.cpp finds a GPU, and the CPU build otherwise ([installation](installation.md#llamacpp-and-onnx-runtime)). Linux arm64 and any other platform embed on the CPU. The local LLM uses the same build and the same `model.gpu_device` ([local models](local-models.md)).

Each model runs whole on one GPU ([ADR 0087](adr/0087-llama-cpp-runs-each-model-on-one-gpu.md)). llama.cpp would otherwise split its layers across every discrete GPU, and a slow card paces a fast one. Measured on an i9-13900HX laptop with an RTX 4080 Laptop GPU and a GTX 1060, embedding the 160 chunks above:

| Runtime | Tokens/s |
| --- | --- |
| llama.cpp Vulkan, RTX 4080 Laptop alone | 7,316 (5,525 through Istaryo's own code) |
| llama.cpp Vulkan, its default split over both GPUs | 1,763 |
| llama.cpp Vulkan, GTX 1060 alone | 632 |
| llama.cpp CPU (16 threads) | 438 |
| Earlier int8 ONNX export, ONNX Runtime CPU (WSL, 16 threads) | 291 |

Settings → GPU holds every GPU setting: **GPU device** (`model.gpu_device`) lists the GPUs llama.cpp found, integrated ones included, and the embeddings' **Device** says what `auto` and `gpu` do on this device with the saved GPU device. A GPU device number is a position in that list: unplugging an external GPU renumbers the rest, and a number that names no GPU runs the models on the CPU. **Device** and `istaryo doctor` then name the number instead of saying llama.cpp found no GPU. The local helper's and chat's GPU layers are there too. `istaryo doctor` reports where embeddings run. When setup found no GPU, it installed the CPU build, and Settings and doctor say so: after installing or updating the graphics driver, run `istaryo setup` again on the `gpu` or `auto` profile. Istaryo ignores `GGML_VK_VISIBLE_DEVICES`, which people set for other programs that run llama.cpp, such as Ollama; `model.gpu_device` picks its GPU ([ADR 0460](adr/0460-istaryo-ignores-the-vulkan-device-variable-set-for-other-programs.md)).

Changing the device does not change the embedding fingerprint, so an existing index keeps working. GPU and CPU vectors of the same text are close but not bit-identical; reindex with `--force` after switching when consistent ranking matters.

See [local model analysis](local-model-selection.md), [helper setup](local-models.md), [configuration](configuration.md), accepted [ADR 0010](adr/0010-qwen-defaults-and-explicit-reindex.md), [ADR 0086](adr/0086-embeddings-run-on-llama-cpp-without-cuda.md) and [ADR 0087](adr/0087-llama-cpp-runs-each-model-on-one-gpu.md). Overall retrieval quality, and embedding on macOS and on AMD or Intel GPUs, still require separate evaluation.
