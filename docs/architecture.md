---
title: Architecture
description: How Istaryo's pieces fit together — Go CLI, Python MCP server, local Qdrant daemon, local embeddings, SQLite knowledge graph, and data flow.
---
## Components

```mermaid
graph LR
    subgraph "Go CLI (imprint binary)"
        SETUP[setup]
        STATUS[status]
        ENABLE[enable / disable]
        INGEST[ingest]
        REFRESH[refresh]
        RETAG[retag]
        SCRUB[scrub]
        IURL[ingest-url]
        SERVER[server start/stop]
        SYNC[sync]
        RELAY[relay]
        UI[ui]
    end

    subgraph "Python (imprint/)"
        MCP[FastMCP Server<br/><small>13 core / 28 full</small>]
        VS[vectorstore.py<br/><small>Qdrant HTTP client</small>]
        RED[redaction.py<br/><small>secrets → placeholders</small>]
        QR[qdrant_runner.py<br/><small>auto-spawn daemon</small>]
        EMB[embeddings.py<br/><small>MLX or llama.cpp, GPU/CPU</small>]
        KG[imprint_graph.py<br/><small>SQLite facts</small>]
        CHK[chunker.py<br/><small>Contiguous source spans</small>]
        TAG[tagger.py<br/><small>4-source metadata</small>]
        CLS[classifier.py<br/><small>type detection</small>]
        PRJ[projects.py<br/><small>manifest detection</small>]
        QUEUE[queue.py<br/><small>single-slot FIFO<br/>+ dispatcher + cancel</small>]
        API[api.py<br/><small>FastAPI dashboard</small>]
        ART[artifacts/<br/><small>Versions as events,<br/>sync + Public links</small>]
        AORIG[Artifact origin<br/><small>127.0.0.1:8421, sandboxed</small>]
    end

    subgraph "Daemon"
        QSRV[(Qdrant server<br/>127.0.0.1:6333)]
    end

    subgraph "Storage (data/)"
        QSTORE[qdrant_storage/<br/><small>vectors + payload</small>]
        SQLITE[(SQLite<br/>facts per workspace)]
        WAL[wal.jsonl<br/><small>change log per workspace</small>]
        WSCFG[workspace.json<br/><small>active + known</small>]
        PROTO[label_prototypes.npy<br/><small>zero-shot cache</small>]
        QBIN[qdrant-bin/<br/><small>downloaded binary</small>]
        QDB[(queue.sqlite3<br/>+ queue.lock)]
        ASTORE[artifacts/<br/><small>files by SHA-256<br/>per workspace</small>]
    end

    MCP --> VS --> QSRV --> QSTORE
    MCP --> KG --> SQLITE
    MCP --> ART --> ASTORE
    API --> ART
    API --> AORIG --> ASTORE
    RELAY -.->|Public link requests| API
    VS --> RED
    KG --> RED
    RED -.->|opt-in| PF[privacy_filter.py<br/><small>ONNX, CPU or GPU</small>]
    VS --> QR
    QR --> QBIN
    QR --> QSRV
    VS --> EMB
    VS --> WAL
    INGEST --> QUEUE
    REFRESH --> QUEUE
    RETAG --> QUEUE
    SCRUB --> QUEUE
    IURL --> QUEUE
    UI --> API --> QUEUE
    QUEUE --> QDB
    QUEUE --> CHK --> EMB
    QUEUE --> TAG
    TAG --zero-shot--> EMB
    TAG --zero-shot--> PROTO
    TAG -.->|LLM opt-in| LLM_API[LLM API<br/><small>anthropic/openai/<br/>ollama/vllm/gemini</small>]
    MCP -.->|recall.llm, local only| LOCAL_LLM[Local model<br/><small>MLX, llama.cpp or loopback<br/>ollama/vllm</small>]
    INGEST --> PRJ
    SERVER --> QR

    style QSRV fill:#1a1a3a,stroke:#60a5fa,color:#fff
    style QSTORE fill:#1a1a3a,stroke:#60a5fa,color:#fff
    style SQLITE fill:#1a1a3a,stroke:#4ecdc4,color:#fff
    style MCP fill:#0d1117,stroke:#a78bfa,color:#fff
    style EMB fill:#0d1117,stroke:#fbbf24,color:#fff
    style CHK fill:#0d1117,stroke:#f472b6,color:#fff
    style TAG fill:#0d1117,stroke:#34d399,color:#fff
    style QR fill:#0d1117,stroke:#ff6b6b,color:#fff
    style LLM_API fill:#0d1117,stroke:#fbbf24,color:#fff,stroke-dasharray: 5 5
    style LOCAL_LLM fill:#0d1117,stroke:#fbbf24,color:#fff,stroke-dasharray: 5 5
```

| Component | Technology | Purpose |
|---|---|---|
| Vector store | Qdrant server (auto-spawned daemon) | HNSW + int8 scalar quantization, payload-indexed filters, multi-client safe ([ADR 0063](adr/0063-auto-spawned-local-qdrant-server.md)); replaced LanceDB ([ADR 0065](adr/0065-qdrant-over-lancedb-as-the-vector-store.md)) |
| Server runner | `qdrant_runner.py` | Downloads + spawns + supervises the local Qdrant daemon |
| Embeddings | Qwen3-Embedding-0.6B | 1024 dimensions and 2048 tokens by default. Apple Silicon uses pinned Safetensors through MLX. Windows and Linux use pinned Q8_0 GGUF through llama.cpp. [Embeddings and reindexing](embeddings.md) |
| Chunking | Source character spans | Paragraph/line cuts, bounded overlap and exact redacted-source reconstruction; [source memory](source-memory.md) |
| Metadata tagger | Python | Deterministic + keyword dict + zero-shot (default) + opt-in multi-provider LLM |
| Source memory | SQLite + zlib | Complete redacted readable sources and versioned span manifests, published after vector replacement. [Read and verify](source-memory.md). |
| Imprint graph | SQLite | Temporal facts with valid_from/ended |
| Redaction | `redaction.py` + opt-in `privacy_filter.py` | Every memory and fact write, and every tagger or summarizer prompt, replaces credentials with `[REDACTED:<kind>:<length>]` before IDs and embeddings are computed or a model sees the text: deterministic rules always, OpenAI Privacy Filter's secret and account-number spans when `redact.privacy_filter` is on. Sync imports are redacted on arrival, and each write keeps the most redacted version of a memory, so one `istaryo scrub` reaches every synced device. See [secret redaction](redaction.md) and [ADR 0060](adr/0060-redact-secrets-before-memories-are-stored.md). |
| MCP server | FastMCP (Python) | Thirteen core tools by default (`search`/`recall`/`get_memory`/`read_source`/`store`/`tasks`/`task_edit`/`device_context`/`skills`/`skill_edit`/`artifacts`/`artifact_edit`/`remote_control`); `mcp.tools=full` adds `neighbors`/`graph_scope`/`list_sources`/`file_summary`/`file_chunks`/`delete`/`ingest_url`/`ingest_content`/`purge_sources`/`kg_query`/`kg_edit`/`status`/`use_workspace`/`mend_repair` and `mend_decide`. Connects to Qdrant via HTTP. See [MCP tools](mcp.md). |
| CLI | Go | `setup`, `status`, `enable`, `disable`, `update`, `uninstall`, `ingest`, `learn`, `ingest-url`, `refresh`, `refresh-urls`, `retag`, `scrub`, `restore`, `migrate`, `server`, `workspace`, `wipe`, `sync`, `relay`, `ui`, `config` |
| Relay | Go (nhooyr/websocket) | Stateless WebSocket forwarder for P2P sync; sees only ciphertext |
| Peer sync | `imprint/sync_ws.py` + `imprint/sync_crypto.py` | The one sync implementation, used by `istaryo sync` (`imprint/cli_sync.py`) and the dashboard. End-to-end encrypted: SPAKE2 from the PIN in the one-time share code, then AES-256-GCM per direction. Joining receives only unless the user opts in and confirms the receiving device. See [sync](sync.md). |
| Live link | `imprint/live_link.py` | One encrypted relay room per paired device that sends both ways, kept by the dashboard server: a versioned hello, bounded frames, requests with timeouts and the device's Live report every 3 s while the other device watches, only for the workspaces of pairs both devices have on. Nothing stored. See [sync](sync.md#live-link-between-paired-devices) and [ADR 0251](adr/0251-paired-devices-show-each-others-agents-over-a-live-link.md). |
| Command queue | `imprint/queue.py` + `imprint/queue_lock.py` + `internal/queuelock` | Single-slot FIFO (SQLite at `data/queue.sqlite3`, advisory flock at `data/queue.lock`). Serializes heavy jobs across the Go CLI and the FastAPI dispatcher; cancel sends SIGTERM → SIGKILL (3s) to the subprocess process group. See [queue.md](queue.md) and [ADR 0064](adr/0064-single-slot-command-queue-and-shared-lock.md). |

`imprint/read_api.py` provides evidence reads and formatting for the MCP server, recall, chat and Echo.
`imprint/server.py` registers MCP tools and owns its session preamble.
Recall, chat and Echo can use the shared reads without loading FastMCP.

## Data Flow

```mermaid
sequenceDiagram
    participant U as You
    participant C as Claude Code
    participant K as Istaryo MCP
    participant E as Embedding model
    participant Q as Qdrant

    Note over C,K: Session Start
    C->>K: wake_up()
    K->>Q: scroll recent points + KG facts
    K-->>C: project list + essential context (~800 tokens)

    Note over U,C: Working on a task
    U->>C: "Why is CORS set to wildcard?"
    C->>K: search("CORS wildcard", lang="python", domain="auth")
    K->>E: embed query → dense vector
    K->>Q: HNSW search + payload filter
    Q-->>K: top-K matching chunks + structured tags
    K-->>C: ranked results with metadata
    C-->>U: answers from memory (no file reads needed)

    Note over C,K: A question needing several reads
    C->>K: recall(question, plan=[search, search, kg_query])
    K->>Q: steps run concurrently (same reads as the tools)
    K-->>C: one budgeted evidence list, merged by memory id
    Note over K: optional: recall.llm local model plans steps<br/>and answers with cited evidence numbers

    Note over C,K: Claude learns something
    C->>K: store("CORS wildcard is by design because...")
    K->>K: redact secrets → [REDACTED:kind:length]
    K->>E: embed redacted content → vector
    K->>Q: upsert point (vector + payload)

    Note over C,K: After each turn
    C->>K: Stop hook (async) starts a detached learner and returns
    K->>Q: learner, after the turns settle and under the queue lock:<br/>readable messages, available analysis and tool evidence, batch upsert
```

## Concurrency: Auto-Spawned Local Server

[`vectorstore.py`](../imprint/vectorstore.py) configures int8 scalar quantization, on-disk payloads and payload indexes for fields including `project`, `type`, `source` and the structured tags.

Every Istaryo process — MCP servers, hooks, CLI commands and the dashboard — uses one **auto-spawned local Qdrant server** on `127.0.0.1:6333`, started by the first process that needs it. Embedded mode would admit one process at a time; the reasoning, rejected alternatives and the conditions for revisiting it are in [ADR 0063](adr/0063-auto-spawned-local-qdrant-server.md).

```mermaid
sequenceDiagram
    participant MCP as MCP server (Claude Code)
    participant H as Stop hook's learner
    participant CLI as istaryo ingest
    participant R as qdrant_runner
    participant Q as qdrant daemon

    MCP->>R: ensure_running()
    alt server not reachable
        R->>R: download binary (first time)<br/>spawn detached daemon
        R->>Q: start
        R->>Q: poll /readyz until 200
    end
    R-->>MCP: 127.0.0.1:6333

    CLI->>R: ensure_running()  (server already up)
    R-->>CLI: 127.0.0.1:6333
    H->>R: ensure_running()
    R-->>H: 127.0.0.1:6333

    par
        MCP->>Q: search (HTTP)
    and
        CLI->>Q: upsert points (HTTP)
    end
    Q-->>MCP: results
    Q-->>CLI: ack
    Note over H,CLI: the learner waits for the queue lock ingest holds
    H->>Q: upsert exchanges and decisions (HTTP)
    Q-->>H: ack
```

[`qdrant_runner.py`](../imprint/qdrant_runner.py) handles the lifecycle:

- **First call**: downloads the pinned Qdrant binary (v1.17.1: a 28–35 MB download that unpacks to 96 MB on Linux x64 and 83 MB on Windows x64; [ADR 0063](adr/0063-auto-spawned-local-qdrant-server.md) records its measured memory) from GitHub releases into `data/qdrant-bin/`, then `subprocess.Popen([..., start_new_session=True])` so the daemon survives the parent process. Logs to `data/qdrant.log` at `info,actix_web=warn` (Qdrant's own events, not each request); past 10 MB the log keeps its last megabyte in `qdrant.log.1` and starts again, at start everywhere and on connect on Linux and macOS ([ADR 0204](adr/0204-qdrant-logs-its-own-events-and-its-log-stays-bounded.md)). PID written to `data/qdrant.pid` and the process's start time to `data/qdrant.started`, so `istaryo server stop` signals only the daemon this data folder started, never a process that got the PID later. A daemon that exits while starting (its port taken, a bad setting) is reported at once with the last lines of its log, and the binary download fails after 15 minutes in all, or after 30 s without an answer. After a failed download, calls fail at once for five minutes, naming its cause; `istaryo server start` and `istaryo enable` try again at once. A process's client starts the daemon again when it finds it gone (killed or crashed) and makes the call once more; a daemon stopped on purpose (`istaryo server stop`, `istaryo wipe`, `istaryo disable`) stays down, marked by `data/qdrant.stopped`, until a command starts it.
- **Subsequent calls**: cheap HTTP probe to `/readyz` — returns immediately if alive.
- **Storage**: `data/qdrant_storage/` (collection data) + `data/qdrant_snapshots/`. Both gitignored.
- **Network**: managed HTTP/gRPC bind only to loopback; nonlocal auto-spawn settings fail before probing/downloading. Cluster mode and browser CORS are explicitly disabled, including when inherited Qdrant environment settings enable them. See [ADR 0024](adr/0024-enforce-local-service-boundaries.md).
- **Key**: the managed daemon requires the API key in `data/qdrant.key` (readable by the user alone, made on first use) on every request but its health probes, and every Istaryo client sends it through `qdrant_runner.client()`. A daemon an earlier release started requires none until `istaryo server stop`; `istaryo status` says so. See [ADR 0345](adr/0345-imprints-qdrant-requires-a-key-every-imprint-client-sends.md).
- **Shutdown**: `istaryo server stop` (or `istaryo disable`) sends SIGTERM via the PID file.

| Env var | Default | Purpose |
|---|---|---|
| `IMPRINT_QDRANT_HOST` | `127.0.0.1` | Bind / connect host |
| `IMPRINT_QDRANT_PORT` | `6333` | HTTP port |
| `IMPRINT_QDRANT_GRPC_PORT` | `6334` | gRPC port |
| `IMPRINT_QDRANT_VERSION` | `v1.17.1` | Pinned release tag |
| `IMPRINT_QDRANT_BIN` | (auto) | Override binary path (e.g. system-installed qdrant) |
| `IMPRINT_QDRANT_NO_SPAWN` | `0` | Set `1` to disable auto-spawn — connect to your own managed server |
| `IMPRINT_QDRANT_API_KEY` | (from `data/qdrant.key`) | The key Istaryo sends and its managed daemon requires; env-only |

**Bring your own server**: set `IMPRINT_QDRANT_NO_SPAWN=1` and point `IMPRINT_QDRANT_HOST` at a separately managed Qdrant. For local Docker, publish `docker run -p 127.0.0.1:6333:6333 qdrant/qdrant`. Remote server isolation, authentication and TLS are the operator's responsibility; changing the client host does not secure that server. If it requires an API key, put the key in `data/qdrant.key` or `IMPRINT_QDRANT_API_KEY`.

## Pages that answer while the server is busy

The dashboard server computes while it serves pages: it learns, syncs and runs Dispatcher passes in threads that share Python's one lock.
`sqlite3` waits for that lock again for every row it fetches, up to 95 ms a row on Windows.
A report that a page asks for again and again therefore follows three rules ([ADR 0445](adr/0445-dashboard-pages-read-their-stores-in-one-go-and-once.md)):

- Fetch a result with `sqlite_rows.fetch`, not row by row.
- Read inside `page_reading()`, where a store keeps its connection and the Board, a Task's history and the settings are read once.
- Answer through `shared_reads.shared`, so requests for the same report that arrive together are computed once.

A paired sync runs in the same server and follows the first rule: each list it compares (sources, kept deletions, facts and the datasets outside the vector store) is one fetch, and packing and comparing the lists runs in a thread, off the event loop.

Measure such a page on Windows beside a thread that never waits.
Alone, or on Linux, a slow one looks fast.

## Concurrency: Command Queue

Heavy commands — those that index or rewrite memories, such as ingest, refresh, learn, retag, scrub, ingest-url, refresh-urls, move, purge and sync import — run one at a time per data directory, whichever side starts them, because two of them can exhaust RAM or VRAM ([ADR 0064](adr/0064-single-slot-command-queue-and-shared-lock.md)).

- **Lock file**: `data/queue.lock`, an exclusive advisory lock that the Go CLI (`internal/queuelock`) and Python (`imprint/queue_lock.py`) take the same way: `flock` on Unix, `LockFileEx` and `msvcrt.locking` on Windows. The holder writes `{pid, job_id, command, started_at}` into it, so the other side can name it, and clears it on release. A holder marked `preemptible` (background tagging) is stopped by any other taker, which then takes the lock ([ADR 0067](adr/0067-background-llm-tagging-that-yields-to-every-job.md)).
- **CLI semantics**: A command that finds the lock held prints the holder. `ingest`, `refresh`, `learn`, `retag`, `scrub`, `ingest-url` and `refresh-urls` then enqueue themselves through the dashboard's API when the dashboard runs and exit 0; otherwise the command waits for the lock. `IMPRINT_QUEUE_NO_WAIT=1` makes it exit nonzero instead.
- **UI semantics**: `POST /api/commands/{cmd}` enqueues into `data/queue.sqlite3`, or returns an identical waiting job ([ADR 0068](adr/0068-merge-identical-waiting-jobs.md)); the FastAPI startup task (`queue.dispatcher_loop`) starts the oldest queued row when no job runs and no other process holds the lock, and `Popen`s the CLI with `start_new_session=True`, so the child owns its own process group, and `IMPRINT_QUEUE_FOREGROUND=1`, so it takes the lock instead of queueing itself again.
- **Background tagging**: when nothing runs or waits, the dispatcher runs `python -m imprint.tag_backlog`, which LLM-tags the memories learn and ingest marked `tag_pending`, newest first, and exits between memories when a job is queued ([ADR 0067](adr/0067-background-llm-tagging-that-yields-to-every-job.md)). While a paired device also tags, it takes them in random order instead ([ADR 0167](adr/0167-devices-that-tag-together-take-waiting-memories-in-random-order.md)); the local model classifies `tagger.llm_concurrency` of them as one batch ([ADR 0165](adr/0165-the-local-model-tags-several-memories-as-one-batch.md)). With `organize.background` on, the same job then organizes what changed since its last pass ([ADR 0132](adr/0132-organize-runs-in-the-idle-slot-after-background-tagging.md)). It ends with upkeep (`upkeep.background`, on by default), which brings memories stored by earlier releases up to date a piece at a time at background priority: synced memories dated back, data files kept whole without a refresh ([ADR 0201](adr/0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md)).
- **Cancel**: `POST /api/jobs/{id}/cancel` either marks a queued row `cancelled` (dispatcher skips it) or, for a running job, fires `killpg(pgid, SIGTERM)` followed 3 s later by `SIGKILL` if the group is still alive. Because the child runs in its own session, the escalation reaps the Python subprocess, its httpx worker threads (so the in-flight LLM tagger call drops), any `llama-cpp` inference thread, and any descendant `git ls-files` helpers — all together.
- **Restart recovery**: `queue.recover_on_startup()` marks rows in `status='running'` whose PID is dead as `failed` (`error='api_restart'`) and clears stale lock files, so the dispatcher resumes cleanly after an API crash.
- **Progress integration**: the job holding the queue lock reports in `data/progress.json` (`imprint/progress.py`, Go `internal/queuelock`); `/api/queue` joins it with the active DB row, the top bar shows it on every page, the desktop app reads the file while the dashboard server is down, and waiting commands print it ([ADR 0089](adr/0089-one-progress-record-for-the-running-job.md)).

See [queue.md](queue.md) for endpoint reference, SQLite schema, and verification steps.

## Persistent storage

The gitignored `data/` directory holds `qdrant_storage/`, the downloaded daemon in `qdrant-bin/`, the `imprint_graph*.sqlite3` and `tasks*.sqlite3` databases, and the active workspace in `workspace.json`.
See [workspace storage](workspaces.md#workspaces) for workspace-specific names.

## Lifecycle Commands

The shared client command table is in [`cmd/dispatch.go`](../cmd/dispatch.go).

```bash
istaryo status            # is the system enabled? server pid? memory count?
istaryo enable            # idempotent re-wire of MCP + hooks + server
istaryo disable           # stops daemon, removes MCP registration, strips hooks
istaryo connect [client]  # register clients only: installs and starts nothing
istaryo disconnect [client]  # unregister clients only: stops nothing
istaryo server start      # explicit server boot (auto on first MCP/CLI call)
istaryo server stop       # SIGTERM the daemon
istaryo server status     # JSON: pid, host, port, log path
istaryo server log        # path to qdrant.log for tailing
```

**`disable` / `enable` are kill switches.** Disable stops the Qdrant daemon, removes the MCP server registration from Claude Code, and strips the Istaryo hooks from `~/.claude/settings.json`. Your venv and data directory are kept intact, so re-enabling is instant — no re-ingest needed. `istaryo status` shows the current state. `connect` and `disconnect` are the client half alone: they register or unregister one client or all of them, without provisioning, starting or stopping anything, so the dashboard can run them from its Commands page while it runs from that runtime; `istaryo clients` lists which are connected ([ADR 0053](adr/0053-connect-clients-without-touching-the-runtime.md)).

Example status output:

```
═══ Istaryo Status ═══

[+] ENABLED

  ✓ MCP server registered (Claude Code)
  ✓ Hooks installed (5 entries)
  ✓ Qdrant server  http://127.0.0.1:6333  (pid 19803)
  ✓ Python venv    /home/you/code/imprint/.venv/bin/python
  ✓ Data dir       /home/you/code/imprint/data

  Memories: 14293  across 32 projects
    my-web-app (1551)
    backend-api (1053)
    ...
```
