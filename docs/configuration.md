---
title: Configuration
description: Tune Istaryo — model, chunker, tagger, Qdrant, and queue settings via `istaryo config set`, with environment-variable overrides and precedence rules.
---
All settings can be persisted via `istaryo config` instead of setting environment variables. Settings are stored in `data/config.json` (gitignored).

**Precedence:** env var > config.json > hardcoded default. Environment variables always win, so you can override config.json for one-off runs.

`istaryo config set` refuses a value of the wrong type or outside a setting's range.
A value Istaryo can't use in config.json or an environment variable is skipped with a warning that names the file and key, or the variable, and the next source applies.
If config.json itself can't be read, every setting uses its environment variable or default, and `istaryo config set`, `istaryo config reset <key>` and the dashboard leave the file as it is until you fix it or run `istaryo config reset --all`.
A key in config.json that is no setting, such as a misspelled one, does nothing: `istaryo config` and `istaryo doctor` name it, with the setting it resembles, and `istaryo config reset <key>` removes it.

Project association settings (also in **Settings → Project associations**):

| Key | Default | Meaning |
| --- | --- | --- |
| `associations.enabled` | `true` | Suggest links after a full snapshot is published; existing manual links remain active when disabled. |
| `associations.auto_accept_paths` | `false` | Accept exact registered-project-path matches automatically. Name and local-model matches still need review. |
| `associations.unassigned_workspace` | empty / Off | Explicit known workspace for client conversations without cwd evidence. Never overrides conflicting directory ownership. |

Environment overrides are `IMPRINT_ASSOCIATIONS_ENABLED`,
`IMPRINT_ASSOCIATIONS_AUTO_PATHS` and `IMPRINT_CONVERSATION_INBOX_WORKSPACE`.
See [project organization](workspaces.md#associate-one-source-with-several-projects).

```bash
# Select the supported Qwen default (then rebuild; see embeddings.md)
istaryo config set model.name Qwen/Qwen3-Embedding-0.6B-GGUF
istaryo config set model.dim 1024
istaryo config set model.seq_length 2048

# Use local Ollama for LLM tagging
istaryo config set tagger.llm true
istaryo config set tagger.llm_provider ollama
istaryo config set tagger.llm_model llama3.2

# Or fully in-process through the local model runtime
istaryo config set tagger.llm true
istaryo config set tagger.llm_provider local

# Custom Qdrant server
istaryo config set qdrant.host 192.168.1.50
istaryo config set qdrant.no_spawn true

# See what's changed
istaryo config

# Show one setting + where the current value came from
istaryo config get model.device

# One-off env override (doesn't persist)
IMPRINT_DEVICE=cpu istaryo ingest ~/code

# Remove one override
istaryo config reset model.device

# Wipe all overrides
istaryo config reset --all

# A temporary workaround: restore the earlier value once the installed release carries these Tasks
istaryo config set dispatch.unlanded_limit 0 --until-tasks T-99bj7,T-28cja
```

**Stopgaps.** `--until-tasks T-…,T-…`, `--until-commits <sha>,…` or `--until-date YYYY-MM-DD` on `istaryo config set` marks the change temporary, and so does a row's "temporary stopgap" box in Settings, which then shows the condition beside the setting.
Settings requires a restore condition before saving a temporary change.
Secret settings are excluded from stopgaps and the Mend settings digest.
Each device records one active stopgap per setting across all workspaces.
The stopgap keeps the original value and routes the Question to the workspace that recorded the latest temporary change.
When the installed release carries the named commits (each Task's landed commit), or the date has passed, the `stopgap_due` symptom appears and Mend asks whether to restore it or keep it; only your answer changes the setting.
Setting or resetting the value yourself ends the stopgap.
Dispatched sessions cannot set or reset settings.
See [ADR 0331](adr/0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md).

`istaryo config` groups settings visually by prefix (`model.*`, `huggingface.*`, `qdrant.*`, `chunker.*`, `tagger.*`, `tagger.local.*`, `ingest.*`, `chat.*`, `summarizer.*`, `recall.*`). Non-default values are highlighted by source (`config.json` cyan, `env` yellow).

The dashboard's **Settings** page edits the same values. Sections follow the key's group, except **GPU**, which gathers `model.gpu_device` (the GPUs llama.cpp finds on this device), `model.device` and the local models' `n_gpu_layers`. A setting with known values, such as `model.device`, a provider or `model.gpu_device`, is a dropdown. **Custom value…** accepts anything else the setting allows. A value set by an environment variable is shown read-only. The reset button (remove, for a secret) deletes the `config.json` override, like `istaryo config reset <key>`. Both the CLI and the dashboard refuse a value outside a fixed set.

Settings also holds **Workspaces** and, for a Windows installation, **WSL profiles**: enroll or remove the client profiles (whichever clients the CLI supports there) of each WSL distribution's default user. See [installation](installation.md#clients-inside-wsl).

## Hugging Face token

Istaryo downloads the embedding model and the optional local helper GGUF from the Hugging Face Hub. Without a token those downloads are anonymous: they work for the default public models but are rate-limited, and huggingface_hub warns about unauthenticated requests. Gated or private repositories need a token. Create a read token at <https://huggingface.co/settings/tokens>, then store it in one of these ways:

- Dashboard: **Settings → Hugging Face → Token**. Click **Not set** (or the masked value), paste the token and save. The field is a password input and starts empty.
- CLI: `istaryo config set huggingface.token hf_...`. The token appears on the command line and in shell history, so prefer the dashboard or the environment variable on shared machines.
- Environment: export the standard `HF_TOKEN` variable. It takes precedence over the stored token.

Every Istaryo process reads the token when it downloads, so a token saved in the dashboard applies to the running dashboard server and to the ingest, refresh and learn processes it starts. It is also used by MCP and hook processes, with no restart needed. Embedding downloads pass it to `huggingface_hub`, and GGUF downloads send it as an `Authorization` header to `huggingface.co`. httpx drops that header if a redirect leaves the host. With neither `HF_TOKEN` nor a stored token set, downloads use huggingface_hub's own login (`hf auth login`).

`huggingface.token` is a **secret** setting. `istaryo config`, `istaryo config get`/`set`, `istaryo status` and `GET /api/config` show only `****` plus its last four characters, and only for tokens of 12 characters or more. The raw value is stored only in `data/config.json`. Istaryo writes that file through a temporary file created with owner-only permissions (`0600` on macOS/Linux). On Windows it inherits the per-user install directory's ACL. Uninstalling without keeping data deletes it. See [ADR 0033](adr/0033-stored-secret-settings.md).
`share.token`, the share token a relay's operator gives you for [Public links](artifacts.md#public-links), is a secret setting in the same way.

## Model connections

Chat, Echo and session recaps can use a model that runs somewhere else: your own server, OpenRouter, Anthropic, OpenAI or Google Gemini.
Add it in **Settings → Model connections**, in either dashboard.

1. Choose where the model runs and give the connection a name.
2. For a server, enter its address. It must speak the OpenAI-style API, as vLLM, Ollama, LM Studio, llama.cpp and most others do, and usually ends in `/v1`.
3. Enter the key, if it asks for one.
4. Press **Test**. It checks the address and key and lists the models to pick from.
5. Press **Add connection**. Unless you untick it, Chat and Echo answer with it from then on.

**Where the assistant runs** and **What writes the recaps** then offer it beside this computer.

- **Context** is how much of a conversation fits. Test fills it in from the server when it says, up to 131,072 tokens; raise it if you like, at the cost of slower answers in long chats.
- **Longest reply** counts the thinking of models that think first. If answers stop midway, raise it.
- **Keys** are kept in Windows Credential Manager or the macOS Keychain, and on Linux in `connection-keys.json` in the data directory, which only your user can read. If the keychain refuses a new key, it goes in that file too, with the data directory's own permissions on Windows. They are never shown again. If you change the server's address, enter the key again.
- **A company's connection without a key** uses `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or `GOOGLE_API_KEY` from the environment, when set.

### When a connection is away

If the connection cannot be reached, is asleep, is overloaded or stays silent, the model on this computer answers instead, as long as it is already downloaded.
The reply says so underneath.

- It never goes to another service, and never from this computer to a connection.
- A wrong key, an unknown model or a reached limit is shown as an error, so you can fix it.
- While a server is silent, the reply says how long it has waited.
- A server that says it is asleep starts loading at once, also when you open Echo, and answers a later question.
- Session recaps wait up to five minutes for a sleeping server, then fall back.

To turn it off, use **Answer here when the connection is away** in the simple Settings, or `chat.fallback` and `summarizer.fallback`.
If your server loads its model on demand and needs longer than 30 seconds, raise `chat.fallback_after_sec`.
[ADR 0503](adr/0503-the-model-on-this-computer-stands-in-for-a-connection-that-is-away.md) records the rules.

### Where connections are kept

The connections themselves are in `connections.json` in the data directory, without their keys.
[ADR 0502](adr/0502-the-person-adds-model-connections-with-their-own-address-and-key.md) records the reasons.

## All Settings

| Key | Default | Description |
|-----|---------|-------------|
| **Embedding model** | | |
| `model.name` | `Qwen/Qwen3-Embedding-0.6B-GGUF` | HuggingFace embedding model repo (GGUF) |
| `model.revision` | `auto` | Pinned default export revision; custom repos use main unless pinned |
| `model.file` | `auto` | GGUF file in the model repo (auto = the default model's file; a custom repo must name its file) |
| `model.device` | `auto` | Compute device: auto / cpu / gpu. `auto` embeds on a GPU when llama.cpp finds one, else on the CPU; `cpu` forces the CPU; `gpu` asks for the GPU and warns, then uses the CPU, when there is none. Any GPU llama.cpp's build supports: Vulkan on Windows and Linux x64. Apple Silicon uses the integrated GPU through MLX. Changing it installs nothing; running processes use it once they restart. Settings marks `gpu` unavailable where llama.cpp finds no GPU ([ADR 0086](adr/0086-embeddings-run-on-llama-cpp-without-cuda.md)) |
| `model.dim` | `1024` | Embedding vector dimension (1 to 65536) |
| `model.seq_length` | `2048` | Token cap per embed call |
| `model.threads` | `0` | CPU threads for CPU embedding and the privacy filter (0 = half the logical CPUs) |
| `model.gpu_device` | `auto` | GPU that runs embeddings and the local LLM, each model whole on it: `auto` = the discrete GPU with the most memory (an integrated GPU only when there is no discrete one), else an index into the GPUs Settings lists, integrated ones after the discrete ([ADR 0087](adr/0087-llama-cpp-runs-each-model-on-one-gpu.md), [ADR 0125](adr/0125-integrated-gpus-can-be-chosen-beside-a-discrete-one.md)) |
| `model.batch_size` | `0` | Embedding batch size (0 = auto: 8 on a GPU, 1 on the CPU) |
| `model.idle_seconds` | `120` | Seconds without embedding after which a process frees the embedding model, 0 to 86400 (0 = never); the next search or store loads it again in one to three seconds ([ADR 0466](adr/0466-a-process-frees-the-embedding-model-when-it-stops-embedding.md)) |
| `model.pooling` | `auto` | Pooling strategy: auto / cls / mean / last. `auto` follows the model family (Qwen3 last token, BGE-M3 CLS), else the GGUF's own metadata |
| `model.query_instruction` | `auto` | Model-specific query task; Qwen wraps Instruct/Query |
| **Hugging Face Hub** | | |
| `huggingface.token` | — | Access token for model downloads. Secret: displayed masked. Its env var is the standard `HF_TOKEN`, not an `IMPRINT_*` name |
| **Qdrant** | | |
| `qdrant.host` | `127.0.0.1` | Qdrant host; auto-spawn requires a literal loopback IP or `localhost` |
| `qdrant.port` | `6333` | Qdrant HTTP port (1 to 65535) |
| `qdrant.grpc_port` | `6334` | Qdrant gRPC port (1 to 65535) |
| `qdrant.version` | `v1.17.1` | Pinned Qdrant release for auto-download |
| `qdrant.no_spawn` | `false` | Skip auto-spawn (BYO server) |
| **Artifacts** ([guide](artifacts.md)) | | |
| `artifacts.port` | `8421` | Loopback port of the Artifact origin, which serves Artifacts' files sandboxed; a port another program holds is reported on the Artifacts page and by `istaryo doctor` ([ADR 0407](adr/0407-artifacts-run-on-a-second-loopback-origin-in-a-sandbox.md)) |
| `artifacts.thumbnail_browser` | `auto` | Browser that renders Artifact thumbnails headless, in the background: `auto` finds Google Chrome or Microsoft Edge (Chromium too on Linux, never a Windows browser from WSL), `off` leaves them to the desktop app while it runs, or the path of a Chromium browser; images are scaled without one ([ADR 0409](adr/0409-each-artifact-version-gets-a-thumbnail-one-device-renders.md)) |
| **Public links** ([guide](artifacts.md#public-links)) | | |
| `share.viewer_mode` | external | Use the [independent viewer](public-link-viewer.md) or explicitly trust the relay with `istaryo config set share.viewer_mode embedded` |
| `share.viewer_host` | quentistaryo.com | Trusted DNS suffix with optional port, set locally with `istaryo config set share.viewer_host viewer.example.com`. This operator can read link keys |
| `share.token` | — | The share token from your relay's operator, as `<relay host>/<token>`, sent when this device connects to answer for your Public links; a relay that lists tokens serves no device without one ([ADR 0413](adr/0413-only-devices-holding-the-relay-operators-share-token-may-share-through-it.md)). The host is the relay's as your devices pair with it, with its port if it has one; the token goes to that relay alone, only over TLS (or to `localhost`) and only when it asks for one. The token is 32 to 512 base64url characters. Secret: displayed masked, never synced |
| `share.presenter_name` | — | Your name as visitors of a Public link see it while you present it, beside your pointer and on your Comments shown to them; the dashboard asks for it the first time you press **Present** ([Presentations](artifacts.md#presentations), [ADR 0418](adr/0418-presentations-let-a-public-links-visitors-follow-the-person-live.md)). One line, at most 60 characters |
| **Chunker** | | |
| `chunker.overlap` | `400` | Sliding overlap chars between chunks (0 to 1,000,000) |
| `chunker.size_code` | `4000` | Soft target chunk size for code (200 to 1,000,000) |
| `chunker.size_prose` | `6000` | Soft target chunk size for prose (200 to 1,000,000) |
| `chunker.hard_max` | `8000` | Absolute max chunk size (1,000 to 1,000,000) |
| **Tagger** | | |
| `tagger.zero_shot` | `true` | Enable zero-shot topic tagging |
| `tagger.llm` | `false` | Enable LLM tagging: memories stored by learn/ingest/refresh are classified by the dashboard's background tagging job ([tagging](tagging.md#llm-tagging-runs-in-the-background)) |
| `tagger.peer` | `true` | With `tagger.llm` off here, leave LLM tagging to a paired device that runs it: new memories wait for its tags, which sync brings back ([ADR 0138](adr/0138-memories-that-wait-for-llm-tagging-travel-to-a-paired-device-that-tags.md)) |
| `tagger.llm_provider` | `local` | LLM provider: anthropic / openai / ollama / vllm / gemini / local |
| `tagger.llm_model` | — | Server model override (default per provider); local uses GGUF settings |
| `tagger.llm_base_url` | — | LLM tagger API base URL override |
| **Tagger — local model (llama-cpp, provider=`local`)** | | |
| `tagger.local.model_repo` | `unsloth/Qwen3.5-4B-GGUF` | HF repo for GGUF auto-download |
| `tagger.local.model_file` | `Qwen3.5-4B-Q4_K_M.gguf` | GGUF filename within the repo |
| `tagger.local.model_path` | — | Absolute path to a local GGUF (overrides repo/file) |
| `tagger.local.n_ctx` | `8192` | Tagger context window in tokens |
| `tagger.local.n_gpu_layers` | `-1` | GPU layers to offload (-1 = all) |
| **Redaction** | | |
| `redact.privacy_filter` | `false` | Also redact the secrets and account numbers OpenAI Privacy Filter finds, after the always-on rules. ~945 MB download on first use; seconds per chunk on a CPU, on a GPU where setup installed ONNX Runtime's GPU build and the model's first-use check passes ([ADR 0122](adr/0122-the-sending-device-filters-on-its-gpu.md)); a write fails rather than store less redacted text when the model cannot run. See [secret redaction](redaction.md) |
| **Ingest (docs + URLs)** | | |
| `ingest.doc_formats` | `pdf,docx,pptx,xlsx,csv,epub,rtf,html,eml,json` | Comma-separated doc formats enabled for the file walker |
| `ingest.data_files` | `whole` | `whole`: JSON/CSV/TSV/XLSX files above `ingest.data_file_min_kb`, or above 16 KiB in fixture, snapshot, output, training, dataset or locale folders, are a few chunks found by a digest, and `read_source` restores the file; `records`: a chunk per record, as before. Stored files change form at their next ingest/refresh on the device that holds them, or in the idle slot by upkeep ([ADR 0195](adr/0195-data-files-are-kept-whole-and-found-by-a-digest.md), [ADR 0201](adr/0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md)) |
| `ingest.data_file_min_kb` | `64` | Size in KiB above which any data file is kept whole |
| `ingest.keep_missing_days` | `365` | Days (0–36500) the snapshot of a file gone from disk is kept after ingest/refresh drops its chunks from search; `read_source` reads it and `istaryo restore <dir>` writes it back. Older ones are removed at a later ingest/refresh unless the file came back; `0` removes the snapshot with the chunks, as before ([ADR 0196](adr/0196-a-file-gone-from-disk-keeps-its-snapshot.md)) |
| `ingest.ocr_enabled` | `true` | Local OCR for scanned PDFs and images. Setup installs RapidOCR (including its small Chinese/English models), Pillow and the PDFium renderer; no system tools are required. Explicit saved `false` stays off. See [ADR 0076](adr/0076-default-ocr-with-wheel-installed-models-and-renderer.md). |
| `ingest.ocr_lang` | `eng` | `eng` or `auto` uses the bundled Chinese/English recognizer. Other Tesseract codes (e.g. `eng+fra`) use the compatibility backend and require system Tesseract plus the selected language data. |
| `ingest.max_doc_size_mb` | `25` | Largest document in MiB (1–4096) read for extraction: PDFs, Office files, EPUB, RTF, HTML, email, JSON and images on disk (checked by file size before opening), and every URL download (Content-Length, then a streamed byte cap). A refused document is an error, keeps its prior chunks and marks the run incomplete. Text files use `ingest.max_file_bytes`; audio uses `audio.max_file_size_mb`. |
| **Audio ingestion** | | |
| `audio.enabled` | `true` | Include audio files in ingestion/refresh; the selected model downloads only on first uncached use |
| `audio.model` | `large-v3` | Local CPU transcription with `large-v3` (~2.88 GiB), `large-v3-turbo` (~1.51 GiB), `small` (~464 MiB) or [`whisper-turbo-ro-en` for Romanian and English](audio-ingestion.md#models-and-languages) (~787 MiB, gated trial). |
| `audio.diarize` | `true` | Tell voices apart in meeting recordings: who said what within the microphone and within the computer's audio. The two models (about 32 MB) download on the first transcription; adds about 0.07–0.11× each channel's duration ([ADR 0180](adr/0180-a-recordings-transcript-tells-voices-apart-within-each-channel.md)) |
| `recordings.transcribe_here` | `true` | Transcribe this device's own meeting recordings. Off, stopping a recording queues nothing here and names a paired device that will transcribe it; both devices need `sync.recordings` on, and off takes effect only while it is. A satellite treats an unset value as off. Env `IMPRINT_RECORDINGS_TRANSCRIBE_HERE` ([ADR 0512](adr/0512-a-paired-device-transcribes-the-recordings-a-satellite-makes.md)) |
| `audio.language` | `auto` | Detect each window's language, or pin `ro` / `en`; output is transcribed, not translated |
| `audio.max_file_size_mb` | `1024` | Positive per-audio-file size limit in MiB, independent of document limits |
| `audio.max_duration_minutes` | `120` | Positive decoded-audio duration limit in minutes |
| **URL ingestion** | | |
| `ingest.url_timeout_sec` | `30` | HTTP connect timeout for URL fetch |
| `ingest.url_read_timeout_sec` | `300` | Per-chunk read timeout for URL fetch (raise for very large files) |
| `ingest.url_user_agent` | `imprint/1.0` | HTTP User-Agent header |
| `ingest.url_respect_robots` | `true` | Check the site's `robots.txt` against `ingest.url_user_agent` before ingesting, following links (disallowed links are not queued) or refreshing a URL; read once per site per hour (retried after five minutes when it could not be read). 4xx (e.g. 404) = no rules, allowed; 5xx or unreachable = site refused for now ([RFC 9309](https://www.rfc-editor.org/rfc/rfc9309)). Refused URLs are reported and keep prior content. `false` never fetches `robots.txt`. |
| `ingest.use_kreuzberg` | `false` | Use kreuzberg (ELv2) for doc extraction — replaces PDF/DOCX/image extractors, adds archives (.zip, .7z, .tar, Apple iWork, ODF, .eml, images via OCR). Turning it on installs kreuzberg and accepts its license ([ADR 0121](adr/0121-optional-tools-install-when-turned-on.md)); the built-in extractor handles a file kreuzberg cannot. **ELv2 — not permitted for SaaS/hosted use.** |
| `ingest.use_obscura` | `false` | Use obscura headless browser for HTML URL fetch (JS rendering). Turning it on downloads the pinned obscura release into `data/obscura-bin/` (an `obscura` on PATH also works). Enables full-fidelity ingestion of JS-heavy SPAs and docs sites. |
| `ingest.url_follow` | `false` | Follow same-domain links found on ingested pages (BFS crawl) |
| `ingest.url_follow_depth` | `1` | Max link-follow depth (`1` = links on seed pages only) |
| `ingest.url_follow_max` | `20` | Max discovered URLs to queue per ingest run |
| **Chat (dashboard panel)** | | |
| `voice.avatar` | `echo` | Echo's look and voice: `echo` (a synaptic core whose neurons fire as it thinks, around an eye that follows the pointer; a robotic voice), `iris` (indigo straight cut, pale lavender eyes; a female voice) or `kai` (spiky orange hair, a determined frown; a male voice). Also chosen on the Voice page and in Companion settings. See [Echo voice](live-voice.md). |
| `voice.runtime_dir` | — | Explicit external cache containing the built native live speech worker for Windows x64, Apple silicon macOS or Linux x64; `IMPRINT_VOICE_RUNTIME_DIR` overrides it. See [Echo voice](live-voice.md). |
| `voice.stt_backend` | `lfm` | Recognize microphone questions with LFM or [try `whisper-turbo-ro-en`](live-voice.md#try-romanian-and-english-speech-recognition) for Romanian and English. Choosing it downloads it. |
| `voice.tts_backend` | `lfm` | Select `supertonic` for optional local CPU speech on Echo’s Chat route. See [Supertonic setup](live-voice.md#use-supertonic-3-for-speech-output). |
| `voice.tts_language` | `auto` | Supertonic pronunciation hint. Use `en` for English, `ro` for Romanian, or `auto` for language-agnostic generation. |
| `voice.wake.idle_seconds` | `15` | Seconds a conversation that "Hey Echo" started waits for you after Echo's reply before it ends and Echo goes back where it was (5–120). Turning "Hey Echo" on or off is a choice in Echo's settings in the desktop app, kept on that device, not a setting. See [Echo voice](live-voice.md#hey-echo). |
| `voice.save_conversations` | `true` | Save Echo's conversations in Chat history, as text on this device: your questions as Echo heard them and its answers. Audio is never saved. Turning it off stops saving the conversation in progress at once; turning it on saves the next one. Also in Companion settings. See [Echo voice](live-voice.md#saved-conversations). |
| `chat.provider` | `local` | Chat provider: local / connection / vllm / openai / ollama / gemini / anthropic. Echo's **Same model as Chat** route follows it |
| `chat.connection` | — | The [model connection](#model-connections) Chat and Echo use while `chat.provider` is `connection`. Its model, context and longest reply replace `chat.model`, `chat.base_url`, `chat.n_ctx` and `chat.max_tokens` |
| `chat.fallback` | `true` | Answer with the model on this computer while that connection [is away](#when-a-connection-is-away) |
| `chat.fallback_after_sec` | `30` | Seconds your own server may stay silent before this computer answers (5–600), plus one for every 1,000 tokens it must read first |
| `chat.model` | — | Model name for remote providers (default per provider) |
| `chat.base_url` | — | Base URL override for OpenAI-compat providers |
| `chat.local_model` | `default` | Local chat model: `default` (Qwen3.5 4B through `chat.model_repo`/`chat.model_file`/`chat.model_path`), `qwen3.5-35b-a3b` (pinned 22 GB MoE, offered with 32 GB of memory), or a custom GGUF: a path, `<owner>/<repo>/<file>.gguf` or a Hugging Face file URL ([ADR 0153](adr/0153-chat-offers-a-larger-qwen-moe-and-custom-models.md)) |
| `chat.model_repo` | `unsloth/Qwen3.5-4B-GGUF` | HF repo for GGUF auto-download (local provider) |
| `chat.model_file` | `Qwen3.5-4B-Q4_K_M.gguf` | GGUF filename within the repo |
| `chat.model_path` | — | Absolute path to a local GGUF (overrides repo/file) |
| `chat.n_ctx` | `8192` | Chat context window tokens |
| `chat.n_gpu_layers` | `-1` | GPU layers to offload (-1 = all) |
| `chat.max_tokens` | `1024` | Max tokens per chat response |
| `chat.temperature` | `0.3` | Chat sampling temperature |
| `chat.research_timeout_sec` | `300` | Research time budget in seconds (10–3600), excluding setup, the reserved final answer and time spent waiting for your answer to a question ([ADR 0159](adr/0159-a-reply-can-ask-the-user-and-wait-for-the-answer.md)). Env: `IMPRINT_CHAT_RESEARCH_TIMEOUT`. |
| `chat.research_token_budget` | `65536` | Tokens research may use across its coordinator and worker requests (1024–2000000): each request is charged for its prompt past the prefix the previous request already processed plus the output it generates; its whole output allowance must fit before it starts (ADR 0157). Env: `IMPRINT_CHAT_RESEARCH_TOKENS`. |
| `chat.research_no_progress_rounds` | `4` | Consecutive read rounds without new evidence before synthesis (2–20). Env: `IMPRINT_CHAT_RESEARCH_PATIENCE`. |
| `chat.analysis_workers` | `2` | Logical workers for oversized chat questions/evidence, executed sequentially. `1`–`8` keep separate rolling notes; `0` disables section analysis. Settings → Chat → Sequential analysis workers. Env: `IMPRINT_CHAT_ANALYSIS_WORKERS`. See [local helper models](local-models.md#large-chat-questions-and-evidence). |
| `chat.tool_format` | `auto` | Tool-call format of the local model: `auto` (detected from the GGUF's chat template), `qwen-xml`, `hermes`, `llama3`, `mistral`, or `none` (chat without tools). Remote providers ignore it. See [local helper models](local-models.md). |
| **Session summarizer (opt-in, Stop hook)** | | |
| `summarizer.enabled` | `false` | Summarize session messages using the same transcript reader as learning. Codex replies come from message payloads, excluding duplicate events, reasoning and tool results. |
| `summarizer.provider` | `local` | Provider: local / connection / ollama / vllm / anthropic / openai / gemini |
| `summarizer.fallback` | `true` | Write the recap on this computer when that connection [cannot be reached](#when-a-connection-is-away) |
| `summarizer.connection` | — | The [model connection](#model-connections) recaps use while `summarizer.provider` is `connection` |
| `summarizer.model` | `qwen3.5:4b` | Model name for the chosen provider |
| `summarizer.base_url` | — | API base URL override |
| `summarizer.min_messages` | `5` | Skip sessions with fewer messages |
| `summarizer.max_input_tokens` | `5000` | Truncate transcript before summarizing |
| **MCP tools** | | |
| `mcp.tools` | `core` | Core (default) or full tool profile for a new coding-client MCP process; `core` lists twelve tools with shorter schemas. Claude Desktop and OpenClaw registrations pin `full`; Dispatched sessions keep the full list. Env `IMPRINT_MCP_TOOLS`. Reconnect after changing it. [MCP tools](mcp.md) |
| **Recall (MCP tool)** | | |
| `recall.llm` | `false` | Let the local model plan recall reads and answer from the evidence |
| `recall.llm_timeout_sec` | `30` | Seconds one recall waits for the local model (planning and answering together) |
| **Forge** (Settings in both dashboard modes) | | |
| `tasks.lease_minutes` | `15` | Minutes an agent's claim on a Task lasts without its Istaryo renewing it; then the Task is Stale and can be taken over. Env `IMPRINT_TASKS_LEASE_MINUTES` ([ADR 0210](adr/0210-claims-are-leases-held-by-the-agent-session.md)) |
| `tasks.stalling_minutes` | `60` | Minutes without progress from its holder before a claimed Task is marked Stalling. Env `IMPRINT_TASKS_STALLING_MINUTES` ([ADR 0210](adr/0210-claims-are-leases-held-by-the-agent-session.md)) |
| `tasks.stale_minutes` | `120` | Minutes without progress from its holder before a claimed Task is Stale and its claim released. Env `IMPRINT_TASKS_STALE_MINUTES` ([ADR 0210](adr/0210-claims-are-leases-held-by-the-agent-session.md)) |
| `tasks.enabled` | `true` | Board work on this device across workspaces, including WSL. Off stops the Dispatcher and hides Board tools and notices while Tasks keep syncing. Env `IMPRINT_TASKS_ENABLED`. [Switching off and on](tasks.md#board-work-on-this-device). |
| `tasks.autonomy` | `ready` | What agents take unasked: `off`, `stale` (Stale Tasks only) or `ready` (Ready and Stale), in their own project; `istaryo tasks autonomy` sets a workspace's own. Env `IMPRINT_TASKS_AUTONOMY` ([ADR 0211](adr/0211-agents-take-ready-and-stale-tasks-unasked-within-their-project.md)) |
| `organize.background` | `false` | Organize new and changed memories when the queue is idle, after background tagging ([ADR 0132](adr/0132-organize-runs-in-the-idle-slot-after-background-tagging.md)) |
| `organize.auto_move` | `true` | Move catch-all sources, and your [Notes](notes.md#where-a-note-is-filed), with strong evidence without review; weaker proposals still wait ([ADR 0133](adr/0133-strong-placements-apply-by-themselves.md)) |
| **The Dispatcher** (advanced Settings under Dispatcher, simple Settings under Forge) | | |
| `dispatch.concurrency` | `1` | Dispatched sessions that may run at once on this device, across workspaces, `0` to `8`; `0` starts none. Env `IMPRINT_DISPATCH_CONCURRENCY` ([ADR 0220](adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)) |
| `dispatch.session_minutes` | `60` | Minutes a Dispatched session may run before the Dispatcher stops it and counts it failed, `5` to `1440`, from its client's start (the claim's wait for paired devices does not count). Env `IMPRINT_DISPATCH_SESSION_MINUTES` ([ADR 0220](adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)) |
| `dispatch.daily_limit` | `10` | Dispatched sessions the Dispatcher starts a day on this device, `0` to `500`, counted from midnight; a run whose client never started does not count. Env `IMPRINT_DISPATCH_DAILY_LIMIT` ([ADR 0220](adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)) |
| `dispatch.min_free_percent` | `10` | Percent of the temp filesystem that must be free for a Dispatched session to start, `0` to `50`; `0` never holds. Both the disk holding the runs' own temp folders (`~/.imprint/tmp`, inside WSL for projects there) and `/tmp` (on WSL, a tmpfs in memory) count; below it the Dispatcher starts nothing and the Board's strip and `istaryo tasks dispatch status` name the disk. Env `IMPRINT_DISPATCH_MIN_FREE_PERCENT` ([ADR 0325](adr/0325-the-dispatcher-starts-no-session-while-the-temp-disk-is-nearly-full.md)) |
| `dispatch.setup_projects` | `true` | Clone a project this device's Dispatcher has work for but no folder for into `~/.imprint/projects/<project>` (on Windows, inside the WSL distribution all your other projects live in, if they share one), from the remote and branch another device recorded, and use it. Env `IMPRINT_DISPATCH_SETUP_PROJECTS` ([ADR 0253](adr/0253-a-devices-dispatcher-sets-up-the-projects-it-has-work-for.md)) |
| `dispatch.review_rounds` | `4` | Returned Dispatched reviews, counted on every paired device, after which a Task goes to you, from `1` to `20`; a reviewer that finds an earlier finding still unfixed hands it over sooner. Env `IMPRINT_DISPATCH_REVIEW_ROUNDS` ([ADR 0255](adr/0255-four-review-rounds-before-the-person-and-failures-that-are-not-the-tasks-do-not-count.md)) |
| `dispatch.decision_wait_hours` | `12` | Hours a `decision` Question waits for your answer before a device whose Dispatcher has Work on takes its recommendation as an Assumption and offers the Task again, and hours to object before a ready-to-go Refinement moves to Ready ([ADR 0257](adr/0257-a-refinement-that-finds-a-task-complete-moves-it-to-ready-unless-the-person-objects.md)), from `0` (disables both automatic actions) to `720`; `security`, `data-loss`, `spending` and `access` Questions always wait. Env `IMPRINT_DISPATCH_DECISION_WAIT_HOURS` ([ADR 0256](adr/0256-a-question-to-the-person-carries-a-recommendation-that-is-assumed-once-its-wait-is-over.md)) |
| `dispatch.failure_limit` | `3` | Failed Dispatched sessions in a row after which the Dispatcher switches its other roles off and comments to you, keeping Mend on if enabled, up to `100`; `0` never. A changed limit applies on the Dispatcher's next pass; a value out of these bounds is refused, and one stored by an earlier release is read as the default. Env `IMPRINT_DISPATCH_FAILURE_LIMIT` ([ADR 0220](adr/0220-a-dispatcher-starts-agent-sessions-for-board-tasks-when-the-person-switches-it-on.md)) |
| `dispatch.unlanded_limit` | `5` | Done Tasks of one project that may wait to land before Work starts no new Ready Task there, `0` to `100`; `0` never pauses. Review, Land, landing rework (a Task sent back after Done) and other projects keep running; the Board's strip, `istaryo tasks dispatch status` and Needs you say `Work paused in <project>: N reviewed Tasks wait to land` while the gate holds. Env `IMPRINT_DISPATCH_UNLANDED_LIMIT` ([ADR 0289](adr/0289-work-starts-no-new-task-in-a-project-while-its-reviewed-tasks-wait-to-land.md)) |
| `dispatch.mend.pass_over_minutes` | `30` | Minutes the same pass-over reason must last to become a symptom. Leaving Review ends a review pass-over. Closing a Task ends all its pass-overs. Set `0` to disable (up to a day). Env `IMPRINT_DISPATCH_MEND_PASS_OVER_MINUTES` ([ADR 0299](adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)) |
| `dispatch.mend.waiting_minutes` | `30` | Minutes something waits in Needs you before Mend looks at it, with Mend and **Decides for you** on, up to a day; `0` never. Env `IMPRINT_DISPATCH_MEND_WAITING_MINUTES` ([ADR 0494](adr/0494-what-waits-for-the-person-wakes-mend-in-batches.md)) |
| `dispatch.mend.failures_in_a_row` | `2` | Failed Dispatched sessions in a row on this device that make a symptom; `0` off. Env `IMPRINT_DISPATCH_MEND_FAILURES_IN_A_ROW` ([ADR 0299](adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)) |
| `dispatch.mend.switch_off` | `true` | Whether a failure-limit switch-off is shown as a symptom, until a role other than Mend is switched on again; roles switched off by hand are not one. Off also hides it from Needs you, where it is the only row for it; Istaryo's comment on the last failed Task stays. Env `IMPRINT_DISPATCH_MEND_SWITCH_OFF` ([ADR 0299](adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md), [ADR 0309](adr/0309-needs-you-shows-a-dispatcher-switch-off-once.md)) |
| `dispatch.mend.not_landed_hours` | `2` | Hours before a Done Task waiting to land becomes a symptom. Excludes waits for your merge. Set `0` to turn this check off. Env `IMPRINT_DISPATCH_MEND_NOT_LANDED_HOURS` ([ADR 0299](adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)) |
| `dispatch.mend.deploy_conflicts` | `2` | Landing sessions Land started on one Done Task that began with conflicts, on this device or a paired one, within `deploy_conflict_hours`, that make a symptom; `0` off. Env `IMPRINT_DISPATCH_MEND_DEPLOY_CONFLICTS` ([ADR 0299](adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)) |
| `dispatch.mend.deploy_conflict_hours` | `24` | Hours over which deploy conflicts are counted for a symptom; `0` off. Env `IMPRINT_DISPATCH_MEND_DEPLOY_CONFLICT_HOURS` ([ADR 0299](adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)) |
| `dispatch.mend.ci_failed` | `true` | Whether failing push workflows on the current remote base commit appear as one symptom when `gh` is available (cached a few minutes). Env `IMPRINT_DISPATCH_MEND_CI_FAILED` ([ADR 0299](adr/0299-mend-symptoms-are-detected-and-shown-whether-or-not-mend-is-on.md)) |
| `dispatch.mend.stopgap_due` | `true` | Whether a recorded stopgap whose restore condition holds on this device is a symptom. Env `IMPRINT_DISPATCH_MEND_STOPGAP_DUE` ([ADR 0331](adr/0331-stopgap-settings-carry-a-restore-condition-and-mend-asks-the-person.md)) |
| `dispatch.mend.pr_ci_failed` | `true` | Whether failing checks on an open pull request of a Task's branch, or of the one Land keeps for it, are a symptom when `gh` is available; read from the repository's open pull requests the GitHub gate lists, and each failed run's log once for its failing tests and steps. Env `IMPRINT_DISPATCH_MEND_PR_CI_FAILED` ([ADR 0327](adr/0327-failing-checks-on-task-pull-requests-are-symptoms-and-the-same-failure-on-several-is-one-on-the-base.md)) |
| `dispatch.mend.base_flake_hours` | `24` | Hours within which the same check failing on the same test or step on two or more pull requests into one base is one `base_flake` symptom on the base; `0` keeps them apart (up to 720). Env `IMPRINT_DISPATCH_MEND_BASE_FLAKE_HOURS` ([ADR 0327](adr/0327-failing-checks-on-task-pull-requests-are-symptoms-and-the-same-failure-on-several-is-one-on-the-base.md)) |
| `dispatch.mend.release_due` | `true` | Whether landed work that waits for a release is a symptom when `gh` is available: Tasks a stopgap on this device waits for, or Done Tasks tagged `needs-release`, when the base's CI passed on a commit that carries them all and no release carries it. With Mend on, its mending asks you once per commit whether to build a prerelease; only your yes runs the project's release workflow (`istaryo tasks dispatch release-workflow <project> [file]`, default `release.yml`), once. Env `IMPRINT_DISPATCH_MEND_RELEASE_DUE` ([ADR 0332](adr/0332-mend-offers-the-person-a-prerelease-when-landed-work-waits-for-a-release.md)) |
| `dispatch.github.floor` | `20` | Percent of an hour's GitHub API budget below which optional polling (base CI and pull-request checks, Mend's symptoms) waits for GitHub's reset, `0` (never waits) to `90`. Every `gh` call Istaryo makes goes through one gate that counts it and reads the budget left, at most once a minute, with `gh api rate_limit`; what you ask for and merges in progress still go through, and a call GitHub refuses for a rate limit stops that kind of call (REST or GraphQL) until the time GitHub gives. Env `IMPRINT_DISPATCH_GITHUB_FLOOR` ([ADR 0326](adr/0326-every-gh-call-goes-through-one-gate-inside-the-accounts-github-budget.md)) |
| `dispatch.claude_code.command` | — | Claude Code's binary for Dispatched sessions when `claude` is not on PATH. On Windows, a Linux path (one starting with `/`) names it inside WSL, checked there so a symbolic link counts, and is not used for Windows itself. Env `IMPRINT_DISPATCH_CLAUDE_CODE_COMMAND` ([ADR 0222](adr/0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)) |
| `dispatch.codex.command` | — | Codex's binary for Dispatched sessions when `codex` is not on PATH or bundled with its VS Code extension. On Windows, a Linux path (one starting with `/`) names it inside WSL, checked there so a symbolic link counts, and is not used for Windows itself. Env `IMPRINT_DISPATCH_CODEX_COMMAND` ([ADR 0222](adr/0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)) |
| `dispatch.cursor.command` | — | Cursor CLI's binary for Dispatched and hosted sessions. Unset, Istaryo takes `cursor-agent`, else `agent`, on PATH when it is Cursor CLI (another program with that name, such as Grok, is passed over), else the newest version in `~/.local/share/cursor-agent/versions` ([ADR 0440](adr/0440-cursor-cli-is-told-from-other-programs-that-take-its-name.md)). On Windows, a Linux path (one starting with `/`) names it inside WSL, checked there so a symbolic link counts, and is not used for Windows itself. Env `IMPRINT_DISPATCH_CURSOR_COMMAND` ([ADR 0247](adr/0247-the-dispatcher-starts-cursor-cli-with-its-own-settings-in-its-sandbox.md)) |
| `dispatch.opencode.command` | — | OpenCode's binary for Dispatched sessions when `opencode` is neither on PATH nor in a folder its installers use, such as `~/.opencode/bin`. OpenCode runs only inside Istaryo's sandbox on Linux, in WSL or on Apple Silicon Macs, with the model your `opencode.json` sets. On Windows, a Linux path (one starting with `/`) names it inside WSL. Env `IMPRINT_DISPATCH_OPENCODE_COMMAND` ([ADR 0455](adr/0455-dispatched-opencode-works-on-copies-with-a-model-the-person-set.md)) |
| `dispatch.grok.command` | — | Grok's binary for Dispatched sessions when `grok` is neither on PATH nor in `~/.grok/bin`. Grok runs only inside Istaryo's sandbox on Linux, in WSL or on Apple Silicon Macs, with your sign-in and the model your Grok uses. On Windows, a Linux path (one starting with `/`) names it inside WSL. Env `IMPRINT_DISPATCH_GROK_COMMAND` ([ADR 0463](adr/0463-dispatched-grok-has-a-home-of-its-own-and-borrows-the-sign-in.md)) |
| `dispatch.default_client` | — (the clients in turn) | Empty: when a role has no pin of its own, Tasks assigned to none go to the allowed clients one after another, and each review to the next client that did not do the work. Set to `claude-code`, `codex`, `cursor`, `opencode` or `grok` to send every unassigned Task to that client unless a role pin or Task assignee says otherwise. Per-role pins are not a config key: set them on the Board's strip or with `istaryo tasks dispatch client <role> <client or any>` (per device and workspace). Env `IMPRINT_DISPATCH_DEFAULT_CLIENT` ([ADR 0222](adr/0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md), [ADR 0261](adr/0261-the-dispatcher-hands-new-work-to-its-clients-in-turn.md), [ADR 0298](adr/0298-each-dispatcher-role-may-pin-its-own-client.md)) |
| `dispatch.deploy_branches` | empty | Comma-separated branches the Land role may push to although they are the remote's default branch (usually `main`); other branches are eligible for direct landing. Migrated Shepherd-only workspaces land through approved pull requests into non-default branches. Env `IMPRINT_DISPATCH_DEPLOY_BRANCHES` ([ADR 0239](adr/0239-the-dispatcher-deploys-tasks-a-dispatched-review-passed.md)) |
| `dispatch.per_task_pr_projects` | empty | Comma-separated project names that keep the ordinary per-Task workflow, including one pull request per Task where needed. Set before the first Task starts. Env `IMPRINT_DISPATCH_PER_TASK_PR_PROJECTS` |
| `dispatch.feature_branches` | true | Start a new Feature's Tasks from a [shared remote branch](dispatcher/worktrees.md#feature-branches) and [merge reviewed work there](dispatcher/landing.md#tasks-on-a-feature-branch). Existing work keeps landing per Task. Env `IMPRINT_DISPATCH_FEATURE_BRANCHES` ([ADR 0453](adr/0453-a-features-tasks-land-on-its-own-branch-before-the-feature-lands-whole.md)) |
| `dispatch.ci_wait_minutes` | 60 | Minutes Land waits for an unknown base CI verdict, from 1 to 1440. A known failure holds until the current base passes. Env `IMPRINT_DISPATCH_CI_WAIT_MINUTES` ([ADR 0308](adr/0308-land-waits-for-the-remote-bases-ci.md)) |
| `dispatch.excluded_clients` | empty | Comma-separated clients the Dispatcher never starts here though available; the Board's strip unticks them. Env `IMPRINT_DISPATCH_EXCLUDED_CLIENTS` ([ADR 0222](adr/0222-only-clients-with-a-sandbox-or-a-check-of-each-action-are-dispatched.md)) |
| **Hosted sessions** (dashboard: Settings, Hosted sessions) | | |
| `agents.hosted_max` | `4` | Hosted sessions that may run at once on this device, in Cursor, Grok and OpenCode together: **New session** on Live and **Work on this** on the Board, `0` to `16`; `0` starts none. The start form says when the limit is reached; the Dispatcher's limits do not count these sessions, nor these sessions the Dispatcher's. They find each client's binary as the Dispatcher does, so `dispatch.cursor.command`, `dispatch.grok.command` and `dispatch.opencode.command` name it for them too. Env `IMPRINT_AGENTS_HOSTED_MAX` ([ADR 0278](adr/0278-imprint-hosts-cursor-sessions-over-acp-that-only-the-person-starts.md)) |
| **Upkeep** | | |
| `instructions.full_rules` | empty | Comma-separated clients that get the full Istaryo rules block instead of the short one. Claude Code, Codex, Cursor, Copilot, OpenCode and Grok load skills, so setup writes them five lines pointing to the built-in `imprint` skill and making Istaryo Artifacts the first pick ([ADR 0411](adr/0411-imprint-artifacts-are-agents-first-pick-for-work-meant-to-be-looked-at.md)); Cline and the desktop apps always get the full guidance. Takes effect when setup or `istaryo connect` next runs for the client. Env `IMPRINT_INSTRUCTIONS_FULL_RULES` ([ADR 0214](adr/0214-the-rules-block-shrinks-to-a-stub-once-agents-keep-searching-first.md)) |
| `upkeep.background` | `true` | Bring what is stored up to date when the queue is idle, after tagging and Organize: synced memories dated back to when they were first stored, this device's data files kept whole without a refresh. A piece at a time at background priority, at most 10 minutes a run; `istaryo upkeep` does it in the foreground. Env `IMPRINT_UPKEEP_BACKGROUND` ([ADR 0201](adr/0201-upkeep-brings-what-is-stored-up-to-date-in-the-idle-slot.md)) |
| **Workspace selection** | | |
| `workspace.unassigned` | — (the active workspace) | Workspace for agent sessions outside an assigned project, such as desktop app chats. Choices are this device's workspaces; deleting the chosen one resets it. Env `IMPRINT_UNASSIGNED_WORKSPACE`. See [workspace per project](workspaces.md#workspace-per-project) |
| **Device sync** | | |
| `sync.push` | `true` | Send and request [encrypted Board notifications](sync.md#encrypted-board-notifications) on paired devices (env `IMPRINT_SYNC_PUSH`). |
| `sync.push_hosts` | `"push.quentistaryo.com"` | Allow paired notifications only to these comma-separated HTTPS hosts, including any nonstandard port (env `IMPRINT_SYNC_PUSH_HOSTS`). |
| `sync.recordings` | `false` | Exchange meeting recordings, audio included, with paired devices that also turned it on; finished recordings travel by themselves in resumable 1 MiB pieces, and deleting a recording or its audio does the same on the other device. Env `IMPRINT_SYNC_RECORDINGS` ([ADR 0177](adr/0177-recordings-travel-between-devices-that-both-turned-it-on.md)) |
| `sync.notes` | `true` | Exchange your [Notes](notes.md#on-your-other-devices), their exact words, versions and Trash included, with paired devices that also have it on. Off, the device keeps the Notes it has and neither sends nor receives any; their searchable copies, with secrets hidden, still sync as memories. Env `IMPRINT_SYNC_NOTES` ([ADR 0444](adr/0444-notes-sync-by-which-edits-each-device-has-seen.md)) |
| `sync.satellite` | `false` | This device is a satellite, as the Android app is: paired devices send it no memories, facts or source snapshots, and their Dispatchers neither wait for it nor send it claims; search, chat and transcription go to a linked device. Env `IMPRINT_SYNC_SATELLITE` ([ADR 0509](adr/0509-a-satellite-device-pairs-without-memories-and-the-dispatcher-does-not-wait-for-it.md)) |
| `sync.home_device` | `""` | A satellite prefers this device fingerprint for [live requests](sync.md#live-link-between-paired-devices). Empty or unavailable picks the most recently seen linked device that can answer. Env `IMPRINT_SYNC_HOME_DEVICE` |
| `sync.reembed_received` | `true` | Replace provisional vectors from the other shipped embedding runtime during upkeep. Turn this off to keep using the received vectors until you turn it back on. Env `IMPRINT_SYNC_REEMBED_RECEIVED` ([ADR 0437](adr/0437-synced-memories-of-the-other-embedding-runtime-keep-their-vector-until-upkeep-re-embeds-them.md)) |
| `artifacts.sync` | `true` | Exchange each paired workspace's Artifacts with paired devices that also have it on: their events merge by union, and every file a kept Version needs follows in resumable, checksummed 1 MiB pieces. A delete reaches the other device and never expires; one sync deletes at most half of a workspace's Artifacts once that is 200 or more. Off, the device keeps what it has and neither sends nor receives Artifacts; the text memory search holds of each one (`artifact/<id>`) syncs either way, like any memories. Env `IMPRINT_ARTIFACTS_SYNC` ([ADR 0408](adr/0408-artifacts-sync-to-paired-devices-as-an-eager-dataset.md)) |
| **Desktop app** | | |
| `desktop.floating_orb` | `false` | Show the floating Istaryo button while the dashboard is hidden; minimizing then hides to the tray. Off, minimizing keeps the dashboard in the taskbar, closing hides it to the tray, and the button appears only during a recording. Read each time the dashboard is hidden. Env `IMPRINT_DESKTOP_FLOATING_ORB` ([ADR 0174](adr/0174-the-floating-orb-is-off-unless-the-user-turns-it-on.md)) |
| `desktop.notify_waiting` | `false` | Notify on this desktop each time an agent starts waiting for you, once per wait, never for agents already waiting when the app starts. The floating button, its Agents action and the tray show the count either way, read every 30 seconds. Env `IMPRINT_DESKTOP_NOTIFY_WAITING` ([ADR 0232](adr/0232-agents-get-their-own-desktop-window-and-a-fourth-orb-action.md)) |
| **Dashboard** | | |
| `ui.mode` | `simple` | The dashboard this device shows: `simple` (the everyday pages, a short list of settings, plain words) or `advanced` (every page and setting). Presentation only: both use the same memory and settings. The dashboard API writes it once at its first start with this setting: `advanced` for an installation that had run a job or served an agent session, `simple` otherwise. Env `IMPRINT_UI_MODE` ([ADR 0182](adr/0182-the-dashboard-has-a-simple-and-an-advanced-form.md)) |
| `ui.tutorials` | `true` | Start a page's short tutorial the first time it opens; off, the top bar's help menu still shows it. Written `false` at that first start for an installation already in use. Which tutorials were seen is kept per browser. Env `IMPRINT_UI_TUTORIALS` ([ADR 0183](adr/0183-each-page-has-a-short-tutorial-that-can-be-skipped.md)) |
| **Updates** | | |
| `update.channel` | `stable` | Releases this installation updates to: `stable`, or `dev` for dev builds as well. The dashboard's update notice and `istaryo update` follow it; `--stable` or `--dev` overrides it for one run. Env `IMPRINT_UPDATE_CHANNEL`. See [updating an existing install](installation.md#updating-an-existing-install) |
| `update.auto` | `true` | Install new releases by itself, while the dashboard runs, when nothing would be interrupted: no job, recording, chat reply, Echo conversation or Dispatched session, no agent call for 15 minutes, no keyboard or mouse input for 10 minutes (Windows, macOS). macOS package installs still ask. Env `IMPRINT_UPDATE_AUTO` ([ADR 0175](adr/0175-releases-install-by-themselves-when-nothing-would-be-interrupted.md)) |
| **Other** | | |
| `collection` | `memories` | Default Qdrant collection name (workspace suffix is appended automatically) |

Research has no fixed tool-round cutoff. It continues while new evidence appears
within the time and token budgets, then reserves a tools-free final answer.
Repeated evidence across different queries, alternating cycles, empty reads and
recurring errors can stop research earlier. Writes are excluded from the
stagnation heuristic. Settings → Chat exposes **Research time budget (seconds)**,
**Research token budget** and **Rounds without new evidence**.

Token accounting conservatively reserves each formatted prompt plus its maximum
output, including section workers and repeated prompt processing. Local prompt
counts use the model tokenizer; remote prompts use an estimate. Unused output
reservations are not refunded; this is not a provider billing or monetary cap.
Time checks are cooperative: an already-running blocking tool or native prompt
prefill may finish after the deadline. Pending calls are then skipped explicitly.
The final answer has separate `chat.max_tokens` space and a 120-second deadline.
It is written from a deduplicated digest of what research found, not from the
raw research turns, and lists the sources it cites. An answer that cannot finish
ends with a short list of the strongest findings
([ADR 0127](adr/0127-the-final-answer-is-written-from-research-notes.md)).

The old `chat.max_tool_iters` key and `IMPRINT_CHAT_MAX_TOOL_ITERS` are ignored;
old config entries stay on disk but do not appear in Settings or cut research
off at six or twelve rounds. See [ADR 0102](adr/0102-chat-research-follows-progress-and-resource-budgets.md).

Each setting also has an env var, `IMPRINT_*` except `HF_TOKEN` (shown via `istaryo config get <key>`). Env vars still work and take priority over config.json.

## Hosted Cursor access on paired devices

For a shared workspace, the host's **Let `<device>` answer my agents** switch controls whether that paired device can answer hosted Cursor prompts. It defaults to off and is available on Live and on Sync under **Paired devices**. [ADR 0252](adr/0252-a-device-lets-a-paired-device-answer-its-agents-only-when-the-person-allows-it.md)

## Recall

The `recall` MCP tool ([MCP tools](mcp.md#recall-several-reads-in-one-call)) works without any model. `recall.llm` lets a model plan its reads and condense the evidence into a cited answer, but only a model on this computer:

- `tagger.llm_provider=local`: the model configured under `tagger.local.*`, loaded by MLX on Apple Silicon or llama.cpp on Windows and Linux inside each MCP server process on its first recall. Recall does not download it; until the file exists (LLM tagging or the dashboard chat downloads the default one), recall notes that the model is missing and runs without it.
- `tagger.llm_provider=ollama` or `vllm`, when `tagger.llm_base_url` (or the provider's default `localhost` URL) points to a loopback address. A server elsewhere on the network does not count.
- Any other provider (`anthropic`, `openai`, `gemini`) leaves recall without a model, with a one-line note. Recall questions and evidence are never sent to a remote API.

`recall.llm` is independent of `tagger.llm`: recall can use the model while ingest tagging stays off. Both use the same provider settings.

`recall.llm_timeout_sec` bounds the time one recall waits for the model, planning and answering together. At the limit recall returns what it returns without the model (the search, or the evidence of the steps that ran) and notes why. llama.cpp stops generating at its next token, but a prompt it is already reading finishes in the background first. On a CPU the default usually lets the model plan but not answer (measured: 1 of 16 answers within 30 s, about 25–45 s per answer with more time); see [benchmarks](benchmarks.md#recall-lookups). Some clients (Codex, for one) default to a 60 s MCP tool timeout, so keep the limit below the client's. Each Claude Code or Codex session runs its own MCP server, so with the `local` provider every session that recalls holds its own copy of the model in memory (about 3 GB for the default Qwen3.5-4B); ollama or vllm share one.

```bash
istaryo config set recall.llm true
istaryo config set recall.llm_timeout_sec 60   # e.g. CPU-only machines
```

## Local service boundaries

Managed Qdrant binds both HTTP and gRPC to loopback, disables cluster mode and browser CORS, and refuses nonlocal `qdrant.host` values before connecting or spawning. `localhost` is bound as `127.0.0.1`. It also requires the API key in `data/qdrant.key`, made on first use and readable by your user alone, which every Istaryo client sends ([ADR 0345](adr/0345-imprints-qdrant-requires-a-key-every-imprint-client-sends.md)); a daemon an earlier release started requires none until `istaryo server stop`. Using an external Qdrant requires explicitly setting `qdrant.no_spawn=true`; its network isolation, authentication and TLS are then the operator's responsibility, and Istaryo sends a key only when `data/qdrant.key` or `IMPRINT_QDRANT_API_KEY` holds one. Istaryo cannot establish the bind policy of an already-running or independently managed server.

The dashboard and its API share a loopback listener on port 8420. Requests must have a loopback connection address and a local Host header, and a request that carries an Origin must carry the dashboard's own origin, not a page's on another port ([ADR 0355](adr/0355-the-dashboard-api-accepts-browser-requests-only-from-its-own-origin.md)). A request a browser marks as from another site by `Sec-Fetch-Site` is refused with or without an Origin, but for a link that opens a dashboard page, the browser extension on its own capture routes and a development origin the launcher names ([ADR 0367](adr/0367-the-dashboard-api-refuses-other-sites-requests-and-acts-on-no-get.md)). The supported launcher ignores forwarded client headers. Container mode is an explicit exception to the connection-address check because Docker NAT changes the peer address: publish only `127.0.0.1:8420:8420`, and `127.0.0.1:8421:8421` for the Artifact origin, which follows the dashboard there, and use a trusted container network. Host/Origin checks do not authenticate a remote client that forges those headers. See [Docker](docker.md) and [ADR 0024](adr/0024-enforce-local-service-boundaries.md).

Ollama is independently managed. Istaryo's Ollama endpoints default to `http://localhost:11434/v1`; configure the Ollama process itself with `OLLAMA_HOST=127.0.0.1:11434`, then restart it. A local client URL does not constrain the server's listening interfaces. See [Ollama's server configuration](https://docs.ollama.com/faq#how-do-i-configure-ollama-server).

## Env-only settings

These don't live in `config.json` because they're path-shaped infra knobs the config system is not designed to manage. Set them at process start:

| Env var | Default | Purpose |
|---|---|---|
| `IMPRINT_DATA_DIR` | `<repo>/data` or `~/.local/share/imprint/data` | Root for workspaces, Qdrant storage, SQLite graphs, config.json. Override for multi-install setups or when running out of a read-only tree. |
| `IMPRINT_QDRANT_BIN` | auto (downloaded into `data/qdrant-bin/`) | Path to a system-installed `qdrant` binary, bypassing the pinned auto-download. |
| `IMPRINT_MCP_IDLE_S` | Retired | Ignored compatibility setting. HTTP Qdrant clients retain their connection pool until explicit cleanup or process exit; there is no embedded lock to release. See ADR 0022. |

## Source limits and operation workspace

`ingest.max_file_bytes` (`IMPRINT_INGEST_MAX_FILE_BYTES`) defaults to 2,000,000 for source-text indexing. Oversize/undecodable sources retain their old chunks and report an incomplete run; there is no silent 50,000-character cutoff. Documents (local and downloaded) are capped separately by `ingest.max_doc_size_mb` (MiB) and fail the same way. LLM tagging remains opt-in even with a local provider; `tagger.zero_shot=false` also disables batch backfill.

`IMPRINT_DATA_DIR` selects persistent storage consistently in Go and Python. `IMPRINT_WORKSPACE` is an operation override used by queued subprocesses; it must name an existing valid workspace. It outranks a directory's own workspace, so set in a client's MCP server environment it pins every session of that client. New jobs capture it at submission so a later dashboard switch cannot redirect them. `istaryo sync --workspace NAME` selects the workspace for one session the same way, without changing the active workspace. MCP calls resolve their workspace at entry. Per-project binding is a project file this device approved ([workspace per project](workspaces.md#workspace-per-project), [ADR 0072](adr/0072-projects-name-their-workspace-and-each-device-approves-it.md)).

See [embedding rebuild instructions](embeddings.md) and [local helper setup](local-models.md). Explicit persisted values override new defaults. Model configuration changes require restarting long-running processes. Local summaries share `tagger.local.*`; local non-thinking and grammar controls do not configure external servers.
