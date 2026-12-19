<p align="center">
  <img src="screenshots/logo.svg" alt="Istaryo" width="96" height="96" />
</p>

<h1 align="center">Istaryo</h1>

<p align="center">
  <strong>Intelligence without boundaries.</strong>
</p>

<p align="center">
  A local-first, distributed intelligence substrate that enables AI agents<br/>
  to remember, learn, collaborate and evolve independently of their underlying models.
</p>

<p align="center">
  <a href="https://istaryo.com"><strong>istaryo.com →</strong></a>
</p>

<p align="center">
  <a href="https://github.com/alexandruleca/istaryo/actions/workflows/ci.yml"><img src="https://github.com/alexandruleca/istaryo/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/alexandruleca/istaryo/releases/latest"><img src="https://img.shields.io/github/v/release/alexandruleca/istaryo?sort=semver&display_name=tag" alt="Latest Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License"></a>
  <img src="https://img.shields.io/badge/benchmarks-auditable-6366f1" alt="Auditable benchmarks">
</p>

---

![Istaryo dashboard overview: 9,988 memories with a column per month, counts of projects, sources, topics and languages, and the most recently added sources](site/src/assets/dashboard-overview.png)

### Beyond the model

Istaryo is the operating layer for independent intelligence: a persistent environment in which agents keep knowledge, coordinate work and act across models and machines.
It runs on your devices.
Your agents reach it through MCP, whichever client they run in and whichever model drives them.

- **Remember.** Knowledge, context and decisions outlast the session.
  Claude Code, Codex, Cursor, Copilot, Cline, OpenCode and Grok search one memory, by meaning and by exact terms.
- **Learn.** Finished conversations are learned into memory.
  Organize proposes where unsorted sources belong and drafts guidelines from your preferences, which you approve.
  Your skills and personas reach every connected client.
- **Collaborate.** Agents in different clients and on different devices share one Board of Tasks: they claim work, record checkpoints, hand off and message each other.
  Switch on the Dispatcher's Work role and it starts sessions for Ready Tasks; switch on its Review role and a fresh session checks the work, in a different client when one is available.
- **Evolve.** Work builds on what came before instead of starting from zero.
  A new session takes a Task up from its last checkpoint, and what one agent learned is there for the next, whichever model it runs on.

Your intelligence, your infrastructure.
Storage, embeddings and the local models run on your machine by default, and a remote model receives text only when you choose one.
Sync between your devices is end-to-end encrypted.
Retrieval, token, cost and latency measurements are published with their evidence, failures and uncertainty in [BENCHMARK.md](BENCHMARK.md).

### One platform, five umbrellas

Istaryo is the product.
Five umbrellas group its features; they are not separate products.

| Umbrella | What it groups |
|---|---|
| **Istaryo Imprint** · memory | Search and recall, your own Notes, ingest and learn, snapshots and restore, tagging, Organize, core memories, facts, URL ingest, and the Istaryo Capture browser extension |
| **Istaryo Echo** · assistant | Chat, voice, "Hey Echo", reminders, recordings and transcription, and the floating orb |
| **Istaryo Forge** · your agents working as one | The Board and its Tasks, the Dispatcher and its roles, the Agents page, hosted Cursor, Grok and OpenCode sessions, and skills and personas |
| **Istaryo Mesh** · sync and share | Pairing and sync, the live link, the relay, Artifacts, Public links, Presentations and Comments |
| **Istaryo Core** · runtime | Local models and the GPU, the vector store, workspaces, redaction and the privacy filter, connections to Claude Code, Codex, Cursor and other clients, the queue and upkeep, and install, updates and the CLI |

Reports, documents, diagrams and mockups your agents make become versioned [Artifacts](docs/artifacts.md).
They open in a sandbox in the dashboard and stay on your paired devices.
A Public link shows one Version to anyone for a time you choose, through a relay that keeps nothing.

<table>
  <tr>
    <td width="50%"><img src="site/src/assets/dashboard-graph.png" alt="Istaryo dashboard graph: four projects linked by shared topics, with the qdrant topic open in a side panel" /></td>
    <td width="50%"><img src="site/src/assets/dashboard-search.png" alt="Istaryo dashboard search: six ranked results for a question about Qdrant, the first open with its source, fingerprint and similarity" /></td>
  </tr>
  <tr>
    <td align="center"><sub>Graph: projects linked by the topics they share</sub></td>
    <td align="center"><sub>Search: ranked results, each with its source</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src="site/src/assets/artifacts/library.png" alt="The Artifacts page: eight Artifacts (pages, documents, diagrams and an SVG) with their Version, who made them and when" /></td>
    <td width="50%"><img src="site/src/assets/artifacts/present.png" alt="Presenting a pricing page: the viewers' pointers over the page and the presenting bar with Callout, Highlight, Arrow, Chapter and Stop" /></td>
  </tr>
  <tr>
    <td align="center"><sub>Artifacts: what your agents made, every Version kept</sub></td>
    <td align="center"><sub>Present an Artifact live, with everyone's pointers</sub></td>
  </tr>
</table>

<p align="center"><sub>The real dashboard, shown with a sample workspace.</sub></p>

### Istaryo Imprint: memory on your machine

Imprint's engine runs on your machine and spends no API credits by default: embeddings, chunking, tagging, vector search and the fact graph.

- **Embeddings**: Qwen3-Embedding-0.6B, run locally with no network calls and no per-token cost.
  On Windows and Linux, llama.cpp runs Qwen's Q8_0 GGUF on a GPU of any vendor through its Vulkan build when it finds one, with no CUDA, and on the CPU otherwise.
  On Apple Silicon, MLX runs the pinned Safetensors checkpoint on the Apple GPU through Metal, or on the CPU.
  The local LLM runs the same way and uses the same GPU.
- **Vector store**: Qdrant auto-spawned as a local daemon on `127.0.0.1:6333`. Your data never leaves the box unless you sync it to another device.
- **Chunking**: Contiguous source spans with bounded overlap and complete redacted source snapshots. [Coverage and reconstruction](docs/source-memory.md).
- **Tagging**: deterministic rules + zero-shot cosine similarity against pre-embedded labels. A local LLM call per chunk if you want it, run in the background so `learn` and `ingest` finish once memories are searchable.
- **Imprint graph**: temporal facts in SQLite, one database per workspace.
- **Secret redaction**: API keys, tokens, private keys and assigned passwords become `[REDACTED:<kind>:<length>]` before anything is stored, embedded, synced or sent to a tagging or summary model. A scrub on one device reaches every synced device. OpenAI Privacy Filter can be added as an opt-in local model. See [secret redaction](docs/redaction.md).

The ingestion flow: scan dir → detect project → chunk files → tag (lang/layer/kind/domain/topics) → redact secrets → embed chunks → upsert into Qdrant. A Stop hook auto-extracts decisions from Claude transcripts; a PreCompact hook saves context before window compression. Search goes straight to the local vector DB — no round-trip to any provider.

**Optional cloud LLM tagging** is opt-in only (`istaryo config set tagger.llm true`) if you want more granular topics and are fine spending credits. Providers: Anthropic, OpenAI, Gemini, or fully-local Ollama / vLLM. Leave it off and nothing ever talks to a paid API.

### How it fits together

```mermaid
graph TB
    subgraph "Your Machine"
        CC["Claude Code, Cursor, Codex,<br/>Copilot, Cline, OpenCode, Grok"] -->|MCP tools| MCP["Istaryo MCP Server<br/>13 core / 28 full tools"]
        MCP -->|HTTP localhost:6333| QDB[(Qdrant Server<br/>auto-spawned daemon)]
        MCP -->|facts| KG[(SQLite<br/>Imprint Graph)]
        MCP -->|artifacts / artifact_edit| ART[("Artifacts<br/>every Version's files<br/>by SHA-256")]
        CLI[istaryo CLI] -->|HTTP| QDB
        CC -->|Stop hook| EXT[Auto-Extract<br/>Decisions]
        CC -->|PreCompact hook| SAVE[Save Before<br/>Compression]
        EXT -->|HTTP| QDB
        EMB["Qwen3 Embedding, GPU/CPU<br/>Windows, Linux: GGUF on llama.cpp<br/>Apple Silicon: Safetensors on MLX"] -->|1024-dim vectors| QDB
        TAG[Tagger<br/>lang/layer/kind/domain/topics] -->|payload| QDB
        CHK[Source character spans<br/>Paragraph / line boundaries] -->|chunks| EMB
        DASH["Dashboard<br/>127.0.0.1:8420"] -->|search, graph, Board| QDB
        DASH --> AORIG["Artifact origin<br/>127.0.0.1:8421, sandboxed"]
        AORIG -->|serves files only| ART
    end

    subgraph "Sync Relay"
        RELAY["istaryo relay<br/>WebSocket forwarder,<br/>sees only ciphertext"]
        SHARE["Public link viewer<br/>hosts of its own per link,<br/>keeps nothing"]
    end

    subgraph "Other Machine"
        CC2[Claude Code] -->|MCP| MCP2[Istaryo MCP]
        MCP2 --> QDB2[(Qdrant Server)]
        MCP2 --> ART2[(Artifacts)]
    end

    VISITOR(["Someone you share with"]) -->|Public link| SHARE
    SHARE -->|asks a paired device<br/>that holds the Version| DASH

    CLI -->|sync serve| RELAY
    RELAY -->|sync pull/push| QDB2
    RELAY -->|Artifacts sync| ART2

    style QDB fill:#1a1a3a,stroke:#60a5fa,color:#fff
    style KG fill:#1a1a3a,stroke:#4ecdc4,color:#fff
    style ART fill:#1a1a3a,stroke:#f59e0b,color:#fff
    style MCP fill:#0d1117,stroke:#a78bfa,color:#fff
    style RELAY fill:#0d1117,stroke:#ff6b6b,color:#fff
    style SHARE fill:#0d1117,stroke:#ff6b6b,color:#fff
    style AORIG fill:#0d1117,stroke:#f59e0b,color:#fff
    style EMB fill:#0d1117,stroke:#fbbf24,color:#fff
    style TAG fill:#0d1117,stroke:#34d399,color:#fff
    style CHK fill:#0d1117,stroke:#f472b6,color:#fff
```

## Quick Install

The command is `istaryo`; `imprint` stays as a permanent alias of the same binary.

**Linux / macOS:**
```bash
curl -fsSL https://raw.githubusercontent.com/alexandruleca/istaryo/main/install.sh | bash
```

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/alexandruleca/istaryo/main/install.ps1 | iex
```

Pin a specific version, pick the dev channel, or use prebuilt Docker images — see [docs/installation.md](docs/installation.md).

## Updating

Once installed, use the built-in updater — no curl, no sudo. `data/` (workspaces, Qdrant storage, SQLite graphs, config, `profile.json`) and `.venv/` are always preserved; only the code tree is replaced.

```bash
istaryo update              # latest on the update channel (stable unless update.channel is dev), asks for confirmation
istaryo update --dev        # latest dev build (a dev prerelease, or stable once it is newer)
istaryo update --version v0.3.1
istaryo update --check      # show current + latest release and exit
istaryo update -y           # skip confirmation (CI / scripts)
```

Re-running `install.sh` also works and now prompts before overwriting an existing install. For non-interactive upgrades pass `--yes` or set `IMPRINT_ASSUME_YES=1`.

**Embeddings and the local LLM use a GPU** when one is found (`model.device`, default `auto`); no CUDA is installed.
On Windows and Linux that is llama.cpp's Vulkan build, on a GPU of any vendor; on Apple Silicon it is MLX, on the Apple GPU through Metal.

An update that changes the embedding profile refuses the indexes built with the earlier one.
On Windows and Linux, reindex into a new workspace; see [rebuild for a different embedding profile](docs/embeddings.md#rebuild-for-a-different-embedding-profile).
On Apple Silicon, the dashboard reindexes each workspace built with the default Qwen GGUF in place, as a queue job, keeping the workspace, its memories and their IDs; see [Apple Silicon upgrades](docs/embeddings.md#apple-silicon-upgrades).
A custom embedding model, a custom or unversioned collection and a separately managed Qdrant server stay outside that reindex: keep the original collection and build a new workspace.

## Supported hosts

`istaryo setup <target>` auto-wires the MCP server into each supported AI coding tool. Run `istaryo setup all` to configure every host that's installed on your machine; missing tools are skipped with a warning, not an error.

| Target        | Wired into                                         | Config file                                                                           | Enforcement         |
|---------------|-----------------------------------------------------|----------------------------------------------------------------------------------------|---------------------|
| `claude-code` | Claude Code CLI (MCP + hooks + global `CLAUDE.md`) | `~/.claude/settings.json` + MCP registered via `claude mcp add`                        | Instructions + a once-per-session reminder (PreToolUse) + Board notices after each tool call and on each prompt |
| `cursor`      | Cursor IDE (MCP + always-on rule + hooks)          | `~/.cursor/mcp.json` + `~/.cursor/rules/imprint/imprint.mdc` + `~/.cursor/hooks.json`          | Rule + a once-per-session reminder (postToolUse) |
| `codex`       | OpenAI Codex CLI                                   | `~/.codex/config.toml` (`[mcp_servers.imprint]`)                                       | Text-only           |
| `copilot`     | GitHub Copilot — VS Code (1.143+), Copilot CLI, JetBrains | `~/.copilot/mcp-config.json` + `copilot-instructions.md` + `hooks/imprint.json` (honors `COPILOT_HOME`) | Instructions + SessionStart/Stop hooks |
| `cline`       | Cline 4 — VS Code extension and forks, CLI, JetBrains, desktop | `~/.cline/data/settings/cline_mcp_settings.json` + `~/.cline/rules/imprint.md` (honors `CLINE_DIR`, `CLINE_DATA_DIR`, `CLINE_MCP_SETTINGS_PATH`) | Text-only (rule) |
| `opencode`    | OpenCode 1.2+ and 2                                | `~/.config/opencode/opencode.json` + `imprint.md` + `plugins/imprint.js` (honors `OPENCODE_CONFIG_DIR`) | Text-only (rule) |
| `grok`        | Grok CLI (MCP + hooks + rule)                      | `~/.grok/config.toml` + `hooks/imprint.json` + `rules/imprint.md` where Claude Code's does not reach it (honors `GROK_HOME`) | Rule + a once-per-session reminder (PreToolUse) |

No hook refuses a tool: an agent that reads files before searching Istaryo is reminded once per session to prefer searching first, and carries on either way ([ADR 0142](docs/adr/0142-agents-are-reminded-to-search-imprint-never-refused.md)).

`istaryo disable` is symmetric — it tears down the MCP entry from every config file above that still exists (the venv and data are always preserved so re-enabling is fast).

To rehook or unhook clients without touching the runtime or its services, use `istaryo connect [client]` and `istaryo disconnect [client]` (default: all clients); `istaryo clients` shows which are connected. The dashboard's **Commands** page offers them as Connect clients and Disconnect clients.

## Commands

```bash
istaryo setup [target]     # install deps, register MCP, configure the chosen host tool
                           #   target: claude-code (default) | cursor | codex | copilot | cline | opencode | grok | all
istaryo update [--version v0.3.1] [--stable|--dev] [-y] [--check]
                           # install the latest release the way this install was set up; preserves data/ and .venv/
istaryo uninstall [-y] [--keep-data]
                           # disconnect clients, stop Istaryo, remove runtime + memories (--keep-data keeps them)
istaryo status             # is everything wired? show enabled/disabled, server pid, memory stats
istaryo enable [target]    # re-wire MCP + hooks + start server
                           #   target: claude-code | claude-desktop | chatgpt-desktop | cursor | codex | copilot | cline | opencode | grok | openclaw | all
istaryo disable            # disconnect managed clients, strip hooks/rules, stop services (data preserved)
istaryo clients [--json]   # clients Istaryo connects to, and whether each is connected
istaryo connect [client]   # register the installed runtime with clients (MCP + hooks + rules); installs and starts nothing
istaryo disconnect [client]  # unregister clients, incl. their recorded WSL profiles; stops nothing
istaryo ingest <path>      # index project source files (directory or single file)
istaryo learn              # index Claude Code, Codex, Cursor, Copilot, Cline, OpenCode + Grok conversations (incl. WSL profiles) + memory files
istaryo learn --desktop    # also ingest Claude Desktop / ChatGPT Desktop export zips from Downloads
istaryo ingest-url <url>   # fetch URL(s), extract content, and index (html/pdf/etc)
istaryo refresh <dir>      # re-index only changed files (SHA256-based)
istaryo refresh-urls       # re-check stored URLs via ETag/Last-Modified and re-index changed
istaryo retag [--project] [--all]
                           # re-run the tagger on existing memories (--all re-tags already-tagged chunks)
istaryo retag --pending    # tag now what learn/ingest left for background LLM tagging
istaryo scrub [--workspace <name>] [--apply]
                           # count secrets stored before redaction existed; --apply redacts and re-embeds them
istaryo restore <dir> [--to <out>] [--all] [--overwrite] [--apply]
istaryo restore --project <name> --to <out> [--apply]
                           # preview writing indexed files back from their snapshots, e.g. after a lost
                           # folder; --apply writes only what is missing (--all/--overwrite for the rest)
istaryo restore --notes [--apply]
                           # re-embed journaled notes the collection lacks
istaryo upkeep [--dry-run] # bring stored memories up to date now, as the idle queue does
istaryo tasks [list|show|create|move|comment|next|inbox|...]
                           # the workspace's Board of Tasks that agents and you track work with
istaryo skills [list|show|add|found|adopt|enable|disable|remove|fork|reset|apply]
                           # your skills and personas in every client; fork or reset a built-in one
istaryo artifacts [list|show|open|export|delete] [--workspace <name>]
                           # what agents made for you to look at: list (--project/--kind/--tag), show a Version
                           # and its history, open it in the dashboard, export a Version's files to a folder or
                           # .zip (never overwriting), delete (asks first, or --yes); agents publish through MCP
istaryo rc                 # sessions in this folder and whether remote control is on
istaryo rc on|off [session]
                           # turn remote control on or off: the only session here, or one named by id or unique prefix
istaryo rc start <client> [folder]
                           # start a hosted session with remote control on (cursor, grok or opencode)
istaryo rc pair [--relay <url>]
                           # show a QR code for a phone's browser, then type the code it shows: it becomes
                           # a controller of this device (the dashboard must be running)
istaryo rc controllers     # the browsers that control this device, their permissions and whether they are revoked
istaryo rc revoke <controller>
                           # end a controller at once
# Heavy jobs (ingest/refresh/retag/scrub/ingest-url/refresh-urls) serialize via a
# shared queue lock. If another job is already running, the CLI hands its job to
# the dashboard's queue (an identical waiting job absorbs it) or waits; with
# IMPRINT_QUEUE_NO_WAIT=1 it exits nonzero. Background LLM tagging steps aside.
istaryo migrate --from WS1 --to WS2 --project NAME | --topic TAG | --source KEY [--copy] [--dry-run]
                           # move memories between workspaces (preserves vectors);
                           # --copy keeps the source, e.g. to curate a workspace to share
istaryo move <project> <target> [--source KEY]... [--apply]
                           # preview moving a project (or some of its sources) to another project;
                           # --apply moves them and keeps later refresh/learn/sync writes there
istaryo config             # show all settings with current values
istaryo config set <k> <v> # persist a setting (e.g. model.name, qdrant.port)
istaryo config get <key>   # show one setting with source + default
istaryo config reset <key> # remove override, revert to default
istaryo server <cmd>       # manage the local Qdrant daemon: start | stop | status | log
istaryo workspace          # list workspaces and show active
istaryo workspace switch <name>  # switch to workspace (creates if new)
istaryo workspace delete <name>  # delete a workspace and its data
istaryo workspace use [name]     # make this project use a workspace (writes .imprint/workspace.json)
istaryo wipe [--force]     # wipe active workspace
istaryo wipe --all         # wipe everything (all workspaces)
istaryo sync serve [--relay <host>] [--workspace <name>] [--send-only | --receive-only]
                           # expose one workspace for encrypted peer sync; add --remember on BOTH sides to pair
istaryo sync <code> [--workspace <name>] [--two-way | --send-only] [--fresh]
                           # join with that code; receives only unless --two-way/--send-only (confirmed before sending)
istaryo sync watch          # auto-sync explicitly paired devices while this process runs
istaryo sync peers          # list pairings; enable/disable/forget <pair-id> controls them
istaryo sync end <pair-id>  # stop syncing one workspace; its device stays paired for the others
istaryo sync remove <pair-id>   # drop a pairing on this device only, now (its device is gone)
istaryo sync export | import <dir>       # snapshot bundle; import re-embeds only memories it scrubs
istaryo relay              # run the sync relay server
istaryo ui [start|stop|status|open|restart|log|runtime] [--port N]
                           # dashboard (FastAPI + Next.js); bare `istaryo ui` runs foreground;
                           # `runtime` prints the paths the desktop app serves, as JSON
istaryo version            # print version
```

## Documentation

| Topic | File |
|---|---|
| Install, versioning, channels, Docker | [docs/installation.md](docs/installation.md) |
| Components, data flow, Qdrant daemon, lifecycle | [docs/architecture.md](docs/architecture.md) |
| Embedding pipeline + GPU acceleration | [docs/embeddings.md](docs/embeddings.md) |
| Chunking strategy + tunables | [docs/chunking.md](docs/chunking.md) |
| Metadata tags, LLM providers, search filters | [docs/tagging.md](docs/tagging.md) |
| Workspaces + project detection | [docs/workspaces.md](docs/workspaces.md) |
| MCP tools + automatic updates | [docs/mcp.md](docs/mcp.md) |
| Peer sync, relay server, dashboard | [docs/sync.md](docs/sync.md) |
| Secret redaction, Privacy Filter, `istaryo scrub` | [docs/redaction.md](docs/redaction.md) |
| Command queue + cancellation | [docs/queue.md](docs/queue.md) |
| All settings (`istaryo config`) | [docs/configuration.md](docs/configuration.md) |
| Building from source + CI/release flow | [docs/building.md](docs/building.md) |
| Benchmark evidence & methodology | [BENCHMARK.md](BENCHMARK.md) |

## Glossary

Terms used across the docs.

| Term | Definition |
|---|---|
| **Chunk** | A sub-file unit of text (a function, class, markdown section, conversation turn) that gets its own embedding vector. Produced by the chunker. |
| **Embedding** | Dense numeric vector (default 1024-dim) representing the semantic meaning of a chunk. Similar meanings → nearby vectors. |
| **Qdrant** | The vector database that stores embeddings + payloads. Runs as an auto-spawned local daemon on `127.0.0.1:6333`. |
| **Collection** | Qdrant's term for a named set of vectors. Each workspace has its own collection (e.g. `memories`, `memories_research`). |
| **Workspace** | Separate memory environment — dedicated Qdrant collection + SQLite DB + change log. Lets you separate research/staging/prod memories; it is not an access boundary between agents. |
| **Istaryo Graph** | Temporal fact store (SQLite) for structured `subject → predicate → object` facts with `valid_from` / `ended` timestamps. |
| **MCP** | Model Context Protocol — the open protocol Claude Code uses to call external tools. Istaryo ships an MCP server with thirteen core tools by default (28 with `mcp.tools=full`) — see [docs/mcp.md](docs/mcp.md). |
| **Project** | A codebase identified by a canonical name from its manifest (`package.json`, `go.mod`, etc.). Projects get the same identity across machines even if paths differ. |
| **Layer** | Path-derived tag: `api`, `ui`, `tests`, `infra`, `config`, `migrations`, `docs`, `scripts`, `cli`. |
| **Kind** | Filename-derived tag: `source`, `test`, `migration`, `readme`, `types`, `module`, `qa`, `auto-extract`. |
| **Domain** | Content-derived tag from keyword regex: `auth`, `db`, `api`, `math`, `rendering`, `ui`, `testing`, `infra`, `ml`, `perf`, `security`, `build`, `payments`. |
| **Topics** | Free-form tags from zero-shot cosine similarity or (opt-in) LLM classification — more granular than `domain`. |
| **Ingestion** | Scanning a directory, detecting projects, chunking files, embedding chunks, tagging, and upserting into Qdrant. |
| **Refresh** | Incremental re-ingest — compares byte hashes, reuses unchanged sources and removes recorded deleted files inside selected roots. |
| **Queue** | Single-slot FIFO (`data/queue.sqlite3` + `data/queue.lock`) that serializes ingest/refresh/retag/ingest-url so parallel runs can't OOM the box. Identical waiting jobs merge, and background LLM tagging runs only when nothing else waits. UI at `/queue` lists active + queued + background tagging + history; cancel propagates SIGTERM→SIGKILL to the subprocess's process group, so in-flight LLM tagger calls die with it. See [docs/queue.md](docs/queue.md). |
| **Auto-extract** | Stop hook that parses conversation transcripts after each Claude response and stores readable messages, available analysis and tool evidence with role metadata. |
| **PreCompact hook** | Synchronous hook that fires before Claude's context window compresses — instructs Claude to save important context via MCP tools first. |
| **Relay server** | Stateless WebSocket forwarder (`istaryo relay`) that brokers peer sync between two machines. Sessions are end-to-end encrypted with the one-time share code (SPAKE2 + AES-256-GCM), so the relay sees only room IDs, IP addresses and the sizes and timing of ciphertext — never the code's PIN, devices or memories. Synced records carry content, metadata and precomputed vectors; the receiver keeps a vector made with its own embedding profile and embeds the others itself, on arrival or, between Apple Silicon's MLX and other devices' llama.cpp, later in upkeep — see [docs/sync.md](docs/sync.md#end-to-end-encryption) and [embedding profile compatibility](docs/sync.md#embedding-profile-compatibility). |
| **WAL** | Change log — append-only `wal.jsonl` per workspace, one line per memory write or deletion (time, operation, ids). The dashboard and upkeep read it to notice changes; nothing replays it, so it is not a recovery mechanism, and it grows until removed. |
| **Zero-shot tagging** | Classifying chunks by cosine similarity against pre-embedded label prototypes — no per-chunk LLM call. |
| **Dev / stable channel** | Two release tracks from one pipeline. Dev = prerelease of the next stable version, built on demand by running the Release workflow on `dev`: `gh workflow run release.yml --ref dev`, once CI has passed on that dev commit (`vX.Y.Z-dev.N`); `--dev` installs the highest version, prerelease or stable. Stable = conventional-commit release of `main`, started the same way with `--ref main` (`vX.Y.Z`). An installation opts in to dev builds with **Settings → Updates** (`update.channel`), which the dashboard and `istaryo update` follow. See [ADR 0066](docs/adr/0066-dev-prereleases-from-the-dev-branch.md), [ADR 0108](docs/adr/0108-installations-opt-in-to-dev-builds-in-settings.md) and [ADR 0293](docs/adr/0293-dev-prereleases-are-published-on-demand.md). |

## Benchmarks

Istaryo measures local retrieval separately from Claude Code task usage. Both ON and OFF receive the same frozen public source files and synthetic historical evidence; ON adds read-only memory tools and memory-first guidance with file fallback. Trials use fresh sessions, counterbalanced paired order and recorded model IDs.

The [current measured report](BENCHMARK.md) includes actual paired token/cost totals, per-task medians, latency, source recall/MRR/nDCG, failures and bootstrap intervals. [Versioned sanitized trials](benchmark/published/) support recalculation; [the run selector](benchmark/latest.json) drives the website directly from JSON. [Methodology and limitations](docs/benchmarks.md) explain why the old Istaryo 0.5.1 figures and biased quality judge are retired. No universal token saving or answer-quality uplift is claimed.

```bash
PYTHON=/path/to/venv/bin/python bash benchmark/run.sh --runs 5 --workers 2
```

## Roadmap

- [ ] Local Auto Back-up
- [ ] External Qdrant Instance instead of local db
- [ ] BackUp/Sync to another Qdrant Remote Instance Server
- [x] Document (pdf, doc, odt, ...etc) ingestion capability
- [ ] Video / Audio ingestion capability
- [x] URL ingestion capability

## License

Istaryo is licensed under the [Apache License 2.0](LICENSE).

Third-party dependencies retain their own licenses — see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md) for the full table.

**Default models:** [Qwen3-Embedding-0.6B](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) for retrieval and optional [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) for tags, summaries and dashboard tools declare Apache-2.0.
Istaryo downloads pinned artifacts on demand: GGUF files for llama.cpp on Windows and Linux, Safetensors checkpoints for MLX on Apple Silicon.
See [embeddings and rebuilding](docs/embeddings.md) and [local helper configuration](docs/local-models.md).
An embedding profile change needs a rebuild, in place on Apple Silicon for the workspaces above and into a new workspace otherwise; an upgrade does not erase memories.

## Contact

Questions, feedback, or bug reports? Reach out:

[![X / Twitter](https://img.shields.io/badge/X-@AlexandruLeca-000000?style=for-the-badge&logo=x&logoColor=white)](https://x.com/AlexandruLeca)
[![GitHub Issues](https://img.shields.io/badge/GitHub-Issues-181717?style=for-the-badge&logo=github&logoColor=white)](https://github.com/alexandruleca/istaryo/issues)

Engineering documentation: [documentation index](docs/README.md), [architecture](docs/architecture.md), [integration strategy](docs/integrations.md), [platform validation](docs/platform-validation.md), and [architecture decisions](docs/adr/README.md).
