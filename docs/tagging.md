---
title: Metadata Tagging
description: How Imprint tags chunks — language/layer/kind/domain/topics from keyword dictionaries, zero-shot classification, and optional LLM refinement for structured search filters.
---
Every chunk gets a structured tag payload stored in Qdrant:

```python
{
    "lang":   "python",                 # from file extension
    "layer":  "api",                    # from path (api/ui/tests/infra/...)
    "kind":   "source",                 # source/test/migration/readme/types/...
    "domain": ["auth", "db"],           # keyword-matched topics
    "topics": ["jwt-validation", ...]   # zero-shot (default) or LLM-derived
}
```

```mermaid
graph LR
    CHUNK[chunk + rel_path] --> DET[1. Deterministic<br/>ext → lang<br/>path → layer/kind]
    CHUNK --> KW[2. Keyword dict<br/>regex match → domain]
    CHUNK --> ZS[3. Zero-shot — default<br/>cosine vs label prototypes]
    CHUNK -.opt-in.-> LLM[4. LLM tagging — replaces 3<br/>anthropic/openai/ollama/vllm/gemini]

    DET --> MERGE[merge into payload]
    KW --> MERGE
    ZS --> MERGE
    LLM --> MERGE
    MERGE --> QDR[(Qdrant payload)]

    style DET fill:#1a1a3a,stroke:#60a5fa,color:#fff
    style KW fill:#1a1a3a,stroke:#4ecdc4,color:#fff
    style ZS fill:#1a1a3a,stroke:#a78bfa,color:#fff
    style LLM fill:#1a1a3a,stroke:#fbbf24,color:#fff,stroke-dasharray: 5 5
```

Four tag sources, layered from cheap to rich:

| # | Source | What it produces | Cost | Default |
|---|--------|-----------------|------|---------|
| 1 | **Deterministic** | `lang` (from extension), `layer` (from path), `kind` (from filename) | Free | Always on |
| 2 | **Keyword dict** | `domain[]` — 13 categories via regex: auth, db, api, math, rendering, ui, testing, infra, ml, perf, security, build, payments | Free | Always on |
| 3 | **Zero-shot** | `topics[]` — cosine similarity against pre-embedded label prototypes (threshold > 0.35) | 1 vector compare per chunk per label | **On by default** (opt-out: `IMPRINT_ZERO_SHOT_TAGS=0`) |
| 4 | **LLM tagging** | `type`, `domain[]`, `topics[]` (and refined `lang`/`layer`/`kind`) from one LLM call per chunk | 1 API call per chunk, in the background | Opt-in (`IMPRINT_LLM_TAGS=1`), **replaces** zero-shot once it has run |

When LLM tagging is enabled its classification replaces the keyword domains and zero-shot topics a memory was stored with. See [tagger.py](../imprint/tagger.py) for implementation.

LLM topics are free-form, so one idea is often stored under several spellings (`unit-tests`, `unit-test`, `unittest`). A topic's key folds case, separators and plural endings, and the spelling most memories use names the key. The tagger stores a new topic under that name; the prompt does not change. The graph, the Topics page, the dashboard summary, topic filters and workspace migration count and match every spelling of a key under its name. Stored tags are not rewritten ([ADR 0198](adr/0198-every-spelling-of-a-topic-counts-under-one-name.md), [`topics.py`](../imprint/topics.py)).

## LLM tagging runs in the background

No command that stores memories runs the LLM itself: learn, ingest, refresh, ingest-url, refresh-urls, desktop learn, the Stop hook's import and extraction, and inline content (MCP `ingest_content`, browser capture) store memories with sources 1–3 and finish once they are embedded and searchable. While `tagger.llm` is on, each memory they store is also marked `tag_pending`. The dashboard's background tagging job classifies the marked memories when no other job runs or waits: every workspace, the active one first, newest memories first, `tagger.llm_concurrency` memories at a time and one memory per write. It steps aside between memories for any queued job, and any other process that needs the queue lock stops it; it resumes later from the memories still marked, so a crash or cancel loses at most one classification. The Queue page shows its state and how many memories wait ([queue](queue.md), [ADR 0067](adr/0067-background-llm-tagging-that-yields-to-every-job.md)).

- **Without the dashboard** nothing tags in the background. A storing command prints how many memories wait; `imprint retag --pending` tags them now, newest first. `imprint retag` still classifies every memory not yet LLM-tagged, which includes them.
- **Turning LLM tagging on** marks only memories stored from then on; earlier memories are classified with `imprint retag`. Turning it off stops the background job between memories; the marks stay for when it is turned on again. The dashboard's own setting decides whether the background job runs.
- **A configuration that cannot tag** (for `local`, a llama.cpp binding that does not load or a model that cannot be downloaded; a missing API key) makes the background job fail without touching a memory; it retries after 30 minutes, when a `tagger.*` setting changes, or from **Resume now** on the Queue page.
- **Sync** carries the mark to paired devices that offer it. A device that runs LLM tagging tags what waits on any paired device, and the classification reaches the others through its `tagged_at` stamp ([ADR 0051](adr/0051-synced-tags-follow-the-latest-retag.md)), clearing their marks. With LLM tagging off and `tagger.peer` on (the default), a device paired with one that tags marks its new memories for it and never loads a tagging model ([ADR 0138](adr/0138-memories-that-wait-for-llm-tagging-travel-to-a-paired-device-that-tags.md)).
- **Several devices that tag** share one backlog. While a paired device in the workspace also runs LLM tagging, each device takes the waiting memories in random order instead of newest first, so they rarely classify the same memory before sync brings the other's result ([ADR 0167](adr/0167-devices-that-tag-together-take-waiting-memories-in-random-order.md)).

Every provider, local or remote, receives the classification prompt with its secrets redacted, so tags and types are derived from redacted text ([secret redaction](redaction.md#text-sent-to-models)).

## LLM Tagger Providers

The default local tagger shares its model with the summarizer through the [local helper runtime](local-models.md).

Set `IMPRINT_LLM_TAGS=1` and pick a provider:

| Provider | `IMPRINT_LLM_TAGGER_PROVIDER` | Default model | API key env var | Notes |
|---|---|---|---|---|
| Anthropic | `anthropic` | `claude-haiku-4-5` | `ANTHROPIC_API_KEY` | Uses native Anthropic SDK |
| OpenAI | `openai` | `gpt-4o-mini` | `OPENAI_API_KEY` | OpenAI SDK |
| Gemini | `gemini` | `gemini-2.0-flash` | `GOOGLE_API_KEY` | Via OpenAI-compatible endpoint |
| Ollama | `ollama` | `llama3.2` | — | Local server, no API key needed |
| vLLM | `vllm` | `default` | — | Local server, no API key needed |
| Local (llama-cpp) | `local` (default) | `Qwen3.5-4B Q4_K_M` (auto GGUF download) | — | In-process via `llama-cpp-python`, no server required. Tune via `tagger.local.model_repo`, `tagger.local.model_file`, `tagger.local.model_path`, `tagger.local.n_ctx`, `tagger.local.n_gpu_layers` |

With the earlier, indented reply the local default took about 3 s per memory on an RTX 4080 Laptop GPU and on a Radeon 8060S with the Vulkan build, and about 18 s on CPU. Asking for the reply on one line brought the 8060S to about 2 s ([ADR 0163](adr/0163-tagging-asks-for-its-classification-as-one-line-of-json.md)). Qwen3.5-2B is about twice as fast but tags language and topics less accurately, so it is not the default. Choose it with `tagger.local.model_repo` and `tagger.local.model_file` ([ADR 0078](adr/0078-keep-qwen3-5-4b-as-the-local-tagger.md)).

### Prompt, batches and thinking

- **A one-line reply.** The model is asked to write its JSON on one line. Indented JSON took about twice the tokens, and generating the reply was most of a memory's time on a GPU. Replies carry about a third fewer domains and topics than indented ones did ([ADR 0163](adr/0163-tagging-asks-for-its-classification-as-one-line-of-json.md)).
- **The layout stays.** The memory's project and file come first, then the fixed instructions with the registry's most used types and domains, then the memory's text. With the fixed part first, the local model could keep it evaluated between memories, but it then classified by the file path more than by the text ([ADR 0164](adr/0164-the-tagging-prompt-keeps-its-layout-despite-checkpoints.md)).
- **Several at once.** `tagger.llm_concurrency` (1–8, default 1) sets how many memories are classified at once. A server provider gets that many parallel requests. The local model decodes them as one batch on a second context of the loaded model, each memory with its own 4,096-token context: reading the prompts takes as long as before, and generating the replies is shared. On a Radeon 8060S a batch of 4 took about a fifth less time per memory, with the same tags. A memory too long for its context is tagged alone, and a GPU that cannot hold the batch makes the process tag one at a time ([ADR 0165](adr/0165-the-local-model-tags-several-memories-as-one-batch.md)).
- **No thinking.** No provider is asked to think before it answers. The local model's template has thinking off. vLLM, and the `openai` provider pointed at another address (for example llama.cpp's server), get `chat_template_kwargs: {"enable_thinking": false}`; Ollama gets `reasoning_effort: "none"`. A server that refuses the field is asked again without it, and not sent it again by that process. Anthropic's models think only when asked, and the default OpenAI and Gemini models do not think ([ADR 0166](adr/0166-tagging-never-asks-a-model-to-think.md)).

**Overrides:**

| Env var | Purpose | Example |
|---|---|---|
| `IMPRINT_LLM_TAGGER_MODEL` | Use a different model | `IMPRINT_LLM_TAGGER_MODEL=llama3.1:70b` |
| `IMPRINT_LLM_TAGGER_BASE_URL` | Custom API endpoint | `IMPRINT_LLM_TAGGER_BASE_URL=http://gpu-box:8000/v1` |
| `IMPRINT_LLM_TAGGER_API_KEY` | Fallback API key (for providers without a standard env var) | — |

Ollama and vLLM use OpenAI-compatible APIs internally. Point `IMPRINT_LLM_TAGGER_BASE_URL` at any OpenAI-compatible server to use unlisted providers.

**MCP `store` uses deterministic tags.** It preserves explicit domain tags and completes persistence before acknowledging the write. It does not invoke an LLM or zero-shot classification, and its memories are never marked for background tagging, so the type the agent chose stays. Bulk ingest/refresh honors `tagger.zero_shot`, including the batch fallback, and marks memories for background LLM tagging while `tagger.llm` is on. Selecting a provider does not enable LLM tagging. Run an explicit retag pass when richer classification is wanted.

## Search Filters

MCP search supports payload filters — the model can narrow:

```python
mcp__imprint__search(
    query="JWT validation",
    lang="python",                  # tags.lang
    layer="api",                    # tags.layer
    domain="auth,security",         # any-match against tags.domain
    project="my-web-app",
    type="pattern",
    limit=10,
)
```

See [mcp.md](./mcp.md) for the full MCP tool surface.
