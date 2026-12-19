"""What each setting is for, for people who do not remember: the longer
explanation and a worked example the dashboard shows under a setting's
one-line description (config_schema.SETTINGS). tests/test_config_help.py
keeps an entry for every setting.

Each explanation says what the setting controls, what changes when it does
(speed, quality, memory, what leaves the machine, what has to be redone) and
when to change it; the example is a valid value with the situation it fits.
Settings no code reads say so.
"""

HELP: dict[str, dict[str, str]] = {
    # ── Embeddings ───────────────────────────────────────────────────────
    "model.name": {
        "help": "The Hugging Face repository that holds the embedding model, the model that turns text into the vectors used for search. The default is Qwen's own GGUF (a quantized model file) of Qwen3-Embedding-0.6B. Changing it changes the embedding profile: an existing workspace then refuses to load with an \"Embedding profile mismatch\" error, so you need a new workspace and must reindex your sources. Other repositories usually also need model.file, and may need model.dim and model.pooling.",
        "example": "\"Qwen/Qwen3-Embedding-0.6B-GGUF\", the default: reset to it after trying another model, then switch to a fresh workspace and reindex.",
    },
    "model.revision": {
        "help": "The Git revision (commit or branch) of the model repository to download. \"auto\" uses the pinned, checksum-verified commit for the default model, and \"main\" for any other repository. The revision is part of the embedding profile, so changing it means a new workspace and a reindex. Set it only to pin a custom model to an exact commit.",
        "example": "\"370f27d7550e0def9b39c1f16d3fbaa13aa67728\": pins a custom model repository to a known commit, so a new upload to main cannot change your vectors.",
    },
    "model.file": {
        "help": "Which GGUF file inside the model repository to load. \"auto\" picks the Q8_0 file of the default model; a custom repository has no automatic choice, so name a file there. The file is part of the embedding profile, so changing it, even to another quantization of the same model, means a new workspace and a reindex.",
        "example": "\"Qwen3-Embedding-0.6B-Q8_0.gguf\": the file to name when model.name points at a repository with several quantizations.",
    },
    "model.device": {
        "help": "Where embeddings are computed. \"auto\" uses a GPU when llama.cpp finds one (Vulkan on Windows and Linux, Metal on macOS) and the CPU otherwise; \"cpu\" always uses the CPU; \"gpu\" asks for the GPU and falls back to the CPU with a warning. A GPU makes indexing much faster. Changing it does not invalidate your index, but running processes pick it up after a restart. GPU and CPU vectors are close but not identical: reindex with --force if you need perfectly consistent ranking.",
        "example": "\"cpu\": on a laptop without a supported GPU, or to keep the GPU free for games or other work.",
    },
    "model.dim": {
        "help": "The length of each embedding vector. Qwen3 models can be cut to any size from 32 up to their full width (1024 by default): smaller vectors take less disk and memory but rank slightly worse. Other models must use exactly their own width. The dimension is fixed when a collection is created, so changing it means a new workspace and a reindex.",
        "example": "512: on a machine with very little disk or RAM, set before you build a new workspace.",
    },
    "model.seq_length": {
        "help": "The most tokens (word pieces) the embedding model reads from one chunk or query; anything longer is cut off at the end before embedding. A larger value covers longer chunks but uses more memory and time per call; the default 2048 fits the default chunk sizes. It is part of the embedding profile, so changing it means a new workspace and a reindex.",
        "example": "1024: on a low-memory machine, together with smaller chunker sizes, in a new workspace.",
    },
    "model.threads": {
        "help": "How many CPU threads local models use when they run on the CPU: CPU embedding and the privacy filter. 0 uses half the logical CPUs. More threads speed up CPU embedding; fewer leave more of the machine for other work. It does not affect stored memories.",
        "example": "4: on an 8-core laptop, to keep indexing from slowing down your editor and builds.",
    },
    "model.gpu_device": {
        "help": "Which GPU runs the local models (embeddings and the local LLM) when there are several. \"auto\" takes the discrete GPU with the most memory, and an integrated GPU only when there is no discrete one; a number picks any GPU from the list Settings shows, integrated ones included. Each model runs whole on one GPU, so a slow card never holds back a fast one.",
        "example": "\"1\": on a desktop with two GPUs, to run Istaryo on the second card and leave the first free for games or training.",
    },
    "model.batch_size": {
        "help": "How many texts go into one embedding call. 0 means automatic: 8 on a GPU, which processes them together, and 1 on the CPU, so progress updates after every text. Larger batches can speed up GPU indexing but use more GPU memory. The vectors do not change, so no reindex is needed.",
        "example": "16: on a GPU with plenty of free memory, to index a large codebase faster.",
    },
    "model.idle_seconds": {
        "help": "How long a running Istaryo process (an agent's MCP server, the dashboard) keeps the embedding model in memory after it last searched or stored something. Every open agent chat has a process of its own, and the model takes 1 to 2 GB in each. The next search after that loads it again, which takes one to three seconds. 0 keeps it loaded for as long as the process runs. Running processes use a new value once they restart.",
        "example": "0: on a machine with plenty of memory, when every search should answer at once.",
    },
    "model.pooling": {
        "help": "How the model's per-token outputs are combined into one vector. \"auto\" uses the last token for Qwen3, the CLS (first, summary) token for BGE-M3, and the model file's own setting for other models; \"cls\", \"mean\" and \"last\" force a method. The wrong choice gives poor search results. It is part of the embedding profile, so changing it means a new workspace and a reindex. Leave it on auto unless a custom model's documentation says otherwise.",
        "example": "\"mean\": for a custom embedding model whose model card says to use mean pooling and whose GGUF lacks that metadata.",
    },
    "model.query_instruction": {
        "help": "The task description placed before search queries (as \"Instruct: ... Query: ...\") so the model knows what kind of match to look for; documents never get it. \"auto\" uses Istaryo Imprint's built-in instruction for Qwen3 models (find relevant code, documentation and engineering decisions) and none for other models. It is part of the embedding profile, so changing it means a new workspace and a reindex.",
        "example": "\"Retrieve meeting notes and decisions relevant to the query\": for a workspace of mostly notes and transcripts rather than code, set before you build that workspace.",
    },
    # ── Hugging Face ─────────────────────────────────────────────────────
    "huggingface.token": {
        "help": "A Hugging Face access token for model downloads: the embedding model, the local LLM, the privacy filter and the audio models. The default models are public and need none; you need one for gated or private repositories, or to avoid anonymous rate limits. When it is empty, Istaryo uses your `hf auth login` credentials, and an HF_TOKEN environment variable overrides the stored value.",
        "example": "\"hf_xxxxxxxxxxxxxxxxxxxx\": a read-only token from huggingface.co/settings/tokens, when a model download fails with a 401 or 403 error.",
    },
    # ── Vector store ─────────────────────────────────────────────────────
    "qdrant.host": {
        "help": "The address of the Qdrant server, the vector database that holds your memories. By default Istaryo starts and manages its own Qdrant on 127.0.0.1, and that managed server only runs on a loopback address (127.0.0.1, ::1 or localhost). To use a remote or self-managed server, set its address here and turn on qdrant.no_spawn.",
        "example": "\"qdrant.internal.example.com\" with qdrant.no_spawn on: to use a Qdrant server your team already runs and secures.",
    },
    "qdrant.port": {
        "help": "The HTTP port Istaryo uses to reach Qdrant, and the port its managed Qdrant listens on. Change it only when another program already uses 6333 or your own server listens elsewhere, then restart Istaryo's processes.",
        "example": "6433: when another project's Qdrant container already uses 6333 on this machine.",
    },
    "qdrant.grpc_port": {
        "help": "The gRPC port (a second network interface) that Istaryo's managed Qdrant listens on. Istaryo itself connects over HTTP, so this only matters to avoid a port conflict when Istaryo starts its own Qdrant.",
        "example": "6434: when another Qdrant on this machine already uses 6334.",
    },
    "qdrant.version": {
        "help": "The Qdrant release Istaryo downloads when it starts its own server and none is installed yet. Downloads are checked against checksums that ship with Istaryo, so a version not pinned there fails to download; an already downloaded binary is reused whatever this says. Leave it at the default and let Istaryo updates change it.",
        "example": "\"v1.17.1\", the default: reset to it if a changed value causes \"No pinned checksum\" errors.",
    },
    "qdrant.no_spawn": {
        "help": "When on, Istaryo never starts its own Qdrant: it connects to qdrant.host and qdrant.port and reports an error if nothing answers. Turn it on when you run Qdrant yourself, for example in Docker or on another machine; leave it off for the normal setup, where Istaryo downloads and runs Qdrant for you.",
        "example": "true: when you run Qdrant in Docker (`docker run -p 6333:6333 qdrant/qdrant`) and want Istaryo to use that container.",
    },
    # ── Artifacts ────────────────────────────────────────────────────────
    "artifacts.port": {
        "help": "The loopback port of the Artifact origin, a second address of the dashboard server that serves only Artifacts' files, each sandboxed so a page cannot reach the dashboard or your data. Change it when another program already uses 8421; the dashboard then reports the conflict on the Artifacts page and in `istaryo doctor` instead of showing Artifacts. Takes effect when the dashboard server restarts.",
        "example": "8521: when another local development server already listens on 8421.",
    },
    "artifacts.thumbnail_browser": {
        "help": "Which browser draws the thumbnails of Artifacts on this device. Each Version without a thumbnail is loaded from the Artifact origin in a headless browser, one at a time in the background, and its top 1280x800 becomes the picture on its card. `auto` uses an installed Google Chrome or Microsoft Edge (Chromium too on Linux); `off` uses none, so only the desktop app draws them, while it runs; a path names the browser to use, such as a Chromium you installed for this. Images need no browser, and thumbnails another device drew arrive with sync. Takes effect within a minute, without a restart.",
        "example": "\"/opt/chromium/chrome\": on a server without Chrome or Edge, a Chromium kept outside the PATH.",
    },
    # ── Public links ─────────────────────────────────────────────────────
    "share.viewer_mode": {
        "help": "External opens new Public links directly at the independent viewer. A relay without API v2 needs an upgrade. Embedded trusts the relay operator to supply code that can read the key and Artifact. Switching changes new links only.",
        "example": "external uses the independent viewer with your paired HTTPS relay.",
    },
    "share.viewer_host": {
        "help": "The DNS suffix for external viewing. Its operator can read the key and decrypted Artifact. Change this only to a trusted independent deployment. The relay cannot set this value. Set it on each device that copies these links.",
        "example": "viewer.example.com for your own separately secured viewer.",
    },
    "share.token": {
        "help": "The share token the operator of a relay your devices sync through gave you, as <relay host>/<token>: the relay's host as your devices pair with it (with its port, if it has one), a slash, then the token. A relay that serves Public links may let only the people it gave a token to share through it; this device then sends the token when it connects to answer for your links, but only to that relay, only over TLS (or to a relay on this computer, under localhost), and only when the relay asks for a token, so another relay you sync through never sees it. Share in the dashboard says when a token is missing or the relay refused it. Set it on each device that should answer for your links. It stays on this device: it is never synced and is shown only as its last four characters. Leave it empty for a relay open to every device.",
        "example": "\"sync.example.com/q5Yv3Jx2…\": the value your relay's operator sent you, when Share says the relay shares links only for holders of its tokens.",
    },
    "share.presenter_name": {
        "help": "The name visitors of a Public link see while you present it: on the label beside your pointer, and as the author of your Comments shown to them. The dashboard asks for it the first time you press Present and keeps it here. It is one line of at most 60 characters, and it is sent to everyone who follows the Presentation, so use the name you would give them in the meeting.",
        "example": "\"Alex\": visitors then see \"Alex\" beside the pointer they follow.",
    },
    # ── Chunking ─────────────────────────────────────────────────────────
    "chunker.overlap": {
        "help": "How many characters each chunk repeats from the end of the previous one, so text near a split is still found by search; it is limited to a third of the chunk size. More overlap helps recall at chunk edges but stores and embeds more duplicated text. The next index or refresh re-chunks and re-embeds affected sources; the workspace stays compatible.",
        "example": "200: to reduce index size and indexing time on a very large repository.",
    },
    "chunker.size_code": {
        "help": "The target chunk size, in characters, for recognized code files; chunks split at blank lines or line ends near this size. Smaller chunks give more precise search hits but more chunks to embed and store; larger ones keep more of a function together. The next index or refresh re-chunks and re-embeds code sources; the workspace stays compatible.",
        "example": "2500: for a codebase of many small functions, so results point at narrower snippets.",
    },
    "chunker.size_prose": {
        "help": "The target chunk size, in characters, for everything that is not code: documents, notes and conversations. Smaller chunks make matches more specific; larger ones keep more context in each result. The next index or refresh re-chunks and re-embeds those sources; the workspace stays compatible. Keep chunks well within model.seq_length tokens, or their ends are cut off before embedding.",
        "example": "4000: if conversation results feel too long and mix several topics.",
    },
    "chunker.hard_max": {
        "help": "The largest a chunk may be, in characters, including the file-name prefix Istaryo Imprint adds for context; it caps the code and prose sizes. The next index or refresh re-chunks affected sources. Keep it above both target sizes and small enough that a chunk fits model.seq_length tokens.",
        "example": "6000: after lowering model.seq_length to 1024, so no chunk is longer than the model reads.",
    },
    # ── Tagging ──────────────────────────────────────────────────────────
    "tagger.zero_shot": {
        "help": "Zero-shot topic tagging labels each new chunk with up to three topics by comparing its embedding with built-in topic descriptions. It needs no LLM, download or network, and costs little time. Turned off, newly ingested chunks get no topics unless LLM tagging adds them; tags already stored stay as they are.",
        "example": "false: on a large code-only index where you never filter or browse by topic.",
    },
    "tagger.llm": {
        "help": "LLM tagging has a language model give each memory a type, domains and topics, replacing the keyword domains and zero-shot topics. Ingestion does not wait for it: new memories are stored with the fast tags, marked pending, and a background job then tags them, newest first. Existing memories are only re-tagged by `istaryo retag`. Which model runs, and whether text leaves the machine, is set by tagger.llm_provider.",
        "example": "true with tagger.llm_provider \"local\": richer topic labels without sending anything off the machine.",
    },
    "tagger.peer": {
        "help": "With tagger.llm off on this device, a paired device that runs LLM tagging tags this device's new memories instead: they are stored with the fast tags and marked waiting, sync takes them to that device, it tags them, and the tags come back. It applies once a paired device has said at a sync that it runs LLM tagging; until then, and with no paired device, nothing waits. Memories that already wait here also go to that device. Turn it off to keep this device's memories with the fast tags.",
        "example": "true on a laptop paired with a desktop whose GPU runs LLM tagging: the laptop never loads a tagging model, and its memories still get LLM tags.",
    },
    "tagger.llm_provider": {
        "help": "Which model does LLM tagging. \"local\" runs the bundled helper model on this computer through llama.cpp: no API key, and no network after its one-time download. \"ollama\" and \"vllm\" call a server you run, on localhost by default. \"anthropic\", \"openai\" and \"gemini\" send each chunk's text, with secrets redacted first, to that company and need ANTHROPIC_API_KEY, OPENAI_API_KEY or GOOGLE_API_KEY. Nothing happens until tagger.llm is on. recall.llm uses this provider too, but only when it is local or a loopback ollama/vllm server.",
        "example": "\"ollama\": to tag with a model you already serve through Ollama on http://localhost:11434.",
    },
    "tagger.llm_model": {
        "help": "The model name to request from a server provider. Empty uses each provider's default: claude-haiku-4-5 (anthropic), gpt-4o-mini (openai), gemini-2.0-flash (gemini), llama3.2 (ollama) and \"default\" (vllm). The local provider ignores it and uses the tagger.local settings. A change affects memories tagged from then on.",
        "example": "\"qwen2.5:7b\" with tagger.llm_provider \"ollama\", after `ollama pull qwen2.5:7b`.",
    },
    "tagger.llm_base_url": {
        "help": "The API address for the OpenAI-compatible providers (openai, ollama, vllm and gemini). Empty uses the provider's standard address: http://localhost:11434/v1 for ollama, http://localhost:8000/v1 for vllm, and the official endpoints for openai and gemini; anthropic ignores it. Set it when your server runs on another port or host. A non-loopback address sends tagged text (secrets redacted) to that host, and recall then does not use it as a local model.",
        "example": "\"http://192.168.1.20:8000/v1\": to tag with a vLLM server on another machine in your network.",
    },
    "tagger.llm_concurrency": {
        "help": "How many memories LLM tagging and `istaryo retag` send to the model at the same time. The local provider decodes them as one batch: generating each word reads the whole model once however many memories share the step, so the time spent writing replies is shared, while reading each memory's prompt takes as long as before. Each memory in the batch holds a 4,096-token context, about 180 MB of GPU memory with the default model; if the GPU cannot hold the batch, tagging goes on one at a time. A server that runs requests in parallel also tags faster with more: vLLM batches them, Ollama does with OLLAMA_NUM_PARALLEL set, and remote APIs answer them side by side within your rate limit. Results are written in order either way.",
        "example": "4 with the local provider on a GPU: four memories share the time spent generating their replies. 4 with tagger.llm_provider \"vllm\": about four times faster on a vLLM server.",
    },
    "tagger.local.model_repo": {
        "help": "The Hugging Face repository the local helper model (a GGUF file) downloads from on first use; the default is the bundled helper, unsloth/Qwen3.5-4B-GGUF. The helper serves LLM tagging, local recall, summaries and model-based project analysis, so a change affects all of them. Set tagger.local.model_file to a file that exists in the new repository.",
        "example": "\"unsloth/Qwen3-8B-GGUF\" with a matching model file: a larger helper on a machine with plenty of RAM or VRAM.",
    },
    "tagger.local.model_file": {
        "help": "The GGUF file to download from tagger.local.model_repo into Istaryo's models folder; the default is Qwen3.5-4B-Q4_K_M.gguf. The file picks the quantization (how much the model is compressed): smaller files use less memory and run faster but answer somewhat worse. Only the default file is checked against a pinned checksum.",
        "example": "\"Qwen3.5-4B-Q8_0.gguf\": a less compressed variant from the same repository, if you have the memory for it.",
    },
    "tagger.local.model_path": {
        "help": "The full path to a GGUF file already on disk. When set, it replaces model_repo and model_file and nothing is downloaded; if the file is missing, loading fails with an error. Leave it empty to use the managed download.",
        "example": "\"/models/Qwen3.5-4B-Q4_K_M.gguf\": to reuse a model file you downloaded for another tool, or on an offline machine.",
    },
    "tagger.local.n_ctx": {
        "help": "The local helper's context window: how many tokens of prompt and reply it handles at once (8192 by default). A larger window fits bigger passages but uses more RAM or VRAM; a smaller one saves memory, but long inputs are then split or rejected. It applies wherever the helper runs: tagging, recall, summaries and project analysis.",
        "example": "4096: on a laptop with little RAM where the helper fails to load at 8192.",
    },
    "tagger.local.n_gpu_layers": {
        "help": "How many of the local helper model's layers run on the GPU. -1 (the default) puts them all there, the fastest choice when a supported GPU is present; 0 runs on the CPU only; a number in between splits the model when it does not fit in VRAM. Lower it when loading fails with out-of-memory errors or the GPU is needed elsewhere.",
        "example": "0: to keep the helper on the CPU on a machine whose GPU is busy with games or other models.",
    },
    # ── Redaction ────────────────────────────────────────────────────────
    "redact.privacy_filter": {
        "help": "Rules that remove known credential formats always run before anything is stored. This adds OpenAI's Privacy Filter model, which also catches secrets and account numbers the rules miss; names, emails and addresses are deliberately kept. It runs locally, downloads about 945 MB on first use and adds a fraction of a second to seconds per chunk on the CPU. Where setup installed a GPU build of ONNX Runtime (NVIDIA CUDA, AMD ROCm, Windows DirectML; Core ML on Apple silicon), it runs on the GPU if a first-use check finds it labels exactly like the CPU and clearly faster; then this device also filters the memories it sends to paired devices, which skip the model for them. If it cannot run, nothing is stored and ingestion reports an error. Changing it makes the next refresh or index re-process indexed sources; memories stored directly are not redacted again.",
        "example": "true: when indexing exported chats or notes that may contain pasted passwords or bank details in free text.",
    },
    # ── Ingestion ────────────────────────────────────────────────────────
    "ingest.max_file_bytes": {
        "help": "The largest plain-text or code file, in bytes, that indexing reads (about 2 MB by default); documents such as PDFs do not use this limit. A larger file is reported as an error rather than cut short, and chunks it already had stay. Raise it to index large logs, dumps or generated files, at the cost of more chunks and slower indexing.",
        "example": "4000000: to index a 3 MB generated API reference that keeps failing the default limit.",
    },
    "ingest.doc_formats": {
        "help": "The document types the file scanner picks up: pdf, docx, pptx, xlsx, csv (also .tsv), epub, rtf, html (.html/.htm), eml (.eml/.mbox) and json (.json/.jsonc); all of them by default. Removing a type makes new scans skip those files but does not delete documents already indexed; an empty value turns document ingestion off. Images and audio follow ingest.ocr_enabled and audio.enabled.",
        "example": "\"pdf,docx,html\": to keep spreadsheets, mailboxes and JSON data files from flooding a project's memory.",
    },
    "ingest.data_files": {
        "help": "How data files are indexed: JSON, CSV, TSV and XLSX files larger than ingest.data_file_min_kb, and those above 16 KiB in folders of fixtures, snapshots, generated output, training data, datasets or translations. \"whole\" (the default) keeps each one as a few chunks that start with a digest of the file (path, size, structure, a first record): search finds the file by the digest, exact identifiers and quoted phrases, and read_source gives back the whole file, JSON and CSV exactly as they were apart from redacted secrets. \"records\" stores a chunk per record, as before. Files already indexed in the other form change over at the next ingest or refresh on the device that holds them; chat exports (conversations.json) always keep a document per conversation.",
        "example": "records: to search inside a dataset's individual rows by meaning, at the cost of thousands of chunks per file.",
    },
    "ingest.data_file_min_kb": {
        "help": "The size, in KiB, above which any JSON, CSV, TSV or XLSX file is kept whole when ingest.data_files is \"whole\" (64 by default). Data files in fixture, snapshot, output, training, dataset or locale folders are kept whole from 16 KiB whatever this says. Smaller data files, such as most configuration, keep one chunk per record so each setting can be found on its own.",
        "example": "256: to keep mid-sized API specs and form definitions searchable record by record.",
    },
    "ingest.keep_missing_days": {
        "help": "How many days the full text of a file that is gone from disk is kept. When ingest or refresh finds an indexed file missing inside the folder it scans, search stops finding the file at once; its snapshot (the whole redacted text) stays, marked missing, so read_source can still read it and `istaryo restore <dir>` can write it back. Snapshots missing longer than this are removed at a later ingest or refresh, unless the file came back. A file that reappears is indexed again as usual. 0 removes the snapshot together with the chunks, as before. Paired devices keep their copies either way.",
        "example": "0: on a machine short of disk space where deleted files should leave no trace in Istaryo Imprint; 3650 to keep deleted plans for ten years.",
    },
    "ingest.ocr_enabled": {
        "help": "Local OCR (reading text out of images) for image files and for PDFs without a text layer, such as scans. Everything runs on this machine with models installed alongside Istaryo. Off, image files are not picked up and scanned PDFs yield no text. Documents that yielded no text before are read again on the next index after a change.",
        "example": "false: on a slow machine where photos and screenshots in your folders make indexing crawl and you don't need their text.",
    },
    "ingest.ocr_lang": {
        "help": "The language OCR reads. \"eng\" (the default) and \"auto\" use the bundled OCR models, which read English and Chinese and need nothing else. Any other code goes to Tesseract, which must be installed with its language data and the pytesseract package, or OCR fails for those files. A change applies to documents read from then on; scans that yielded no text before are retried on the next index.",
        "example": "\"deu\": to OCR German scans, with Tesseract and its German language data installed.",
    },
    "ingest.max_doc_size_mb": {
        "help": "The largest document, in MiB (1 to 4096; 25 by default), that Istaryo Imprint reads for extraction: PDFs, Office files, EPUB, RTF, HTML, email, JSON and images on disk, and every download when ingesting a URL. A local file's size is checked before it is opened; a download is refused when its Content-Length is too large or once it has streamed past the limit. A refused document is reported as an error, the run counts as incomplete, and chunks it already had stay. Plain-text files use ingest.max_file_bytes and audio uses audio.max_file_size_mb.",
        "example": "100: to index 60 MB scanned manuals or a large PDF linked from a docs site.",
    },
    "ingest.url_timeout_sec": {
        "help": "How many seconds to wait while connecting to a site when ingesting a URL (30 by default). The same limit bounds the quick change check on refresh and each page load with the obscura browser. Raise it for slow or distant servers that time out; lower it to give up on dead links sooner.",
        "example": "60: when ingesting docs from a slow intranet server that often times out on connect.",
    },
    "ingest.url_read_timeout_sec": {
        "help": "How many seconds a URL download may wait for its next piece of data before giving up (300 by default). It limits stalls, not the total download time. Raise it for very large files on slow or bursty connections; lower it to give up sooner on servers that hang.",
        "example": "900: when ingesting a several-hundred-MB PDF from a server that pauses mid-download.",
    },
    "ingest.url_user_agent": {
        "help": "The User-Agent header Istaryo Imprint sends with every URL request, including link discovery and change checks (\"imprint/1.0\" by default). Change it when a site blocks or serves different content to unknown clients, or asks crawlers to identify themselves with contact details.",
        "example": "\"imprint/1.0 (+mailto:you@example.com)\": so a docs site's admins can contact you about your crawling.",
    },
    "ingest.url_respect_robots": {
        "help": "Checks a site's robots.txt (its rules for automated crawlers) before fetching any page from it, matching the rules against ingest.url_user_agent. This covers URLs you ingest, links found with ingest.url_follow (disallowed links are not queued) and URL refreshes. robots.txt is read once per site and remembered for an hour (five minutes when it could not be read). A site without one (any 4xx answer, such as 404) is allowed. If robots.txt cannot be read because the server fails (5xx) or cannot be reached, the site is refused for now, as RFC 9309 asks; try again later. A refused URL is reported with the reason and keeps any content stored earlier. Off, robots.txt is never fetched. Local files are never checked.",
        "example": "false: to ingest your own intranet wiki whose robots.txt blocks all crawlers.",
    },
    "ingest.use_kreuzberg": {
        "help": "Extracts documents with the kreuzberg library instead of the built-in PDF, DOCX and image extractors, and adds archives (.zip, .tar, .7z) and other document types. Turning it on installs kreuzberg into Istaryo's environment (in the background from the dashboard, where this setting shows the progress or why it failed) and accepts its license, the Elastic License 2.0, which forbids offering it as a hosted service. Where it cannot be installed, or fails on a file, the built-in extractors are used. A change applies to documents read from then on; those that yielded no text before are retried on the next index.",
        "example": "true: to index zipped document bundles and get better table extraction.",
    },
    "ingest.use_obscura": {
        "help": "Fetches HTML pages with the obscura headless browser, which runs a page's JavaScript before extracting its text and links. That helps with single-page apps and JavaScript-heavy docs sites that otherwise come back nearly empty, but it is slower. Turning it on downloads obscura (about 70 MB) into Istaryo's data folder; an obscura already on your PATH also works. If it cannot be installed or fails, Istaryo falls back to a normal fetch.",
        "example": "true: to ingest a React-rendered documentation site whose pages come back empty with a plain fetch.",
    },
    "ingest.url_follow": {
        "help": "When on, ingesting a URL also follows links to other pages on the same domain, as far as ingest.url_follow_depth and as many as ingest.url_follow_max allow. Off by default, so only the URLs you give are fetched. The --follow and --no-follow options override it for one run. On means more requests and more memories per ingest.",
        "example": "true: to pull in a whole small docs section by ingesting only its index page.",
    },
    "ingest.url_follow_depth": {
        "help": "How many link hops to follow from the URLs you gave, when link following is on. 1 (the default) fetches the pages those pages link to directly; 2 also fetches the pages they link to, and so on. The page count grows fast with each hop and is capped by ingest.url_follow_max. --follow-depth overrides it for one run.",
        "example": "2: to reach individual articles from a docs index that only links to section pages.",
    },
    "ingest.url_follow_max": {
        "help": "The most linked pages one ingest run adds to its queue while following links (20 by default); the URLs you give do not count. It is the main safeguard against an accidental site-wide crawl. Raise it for larger doc sets: each extra page costs a fetch and adds memories.",
        "example": "200: to ingest a complete mid-sized library reference with url_follow on and depth 2.",
    },
    # ── Project associations ─────────────────────────────────────────────
    "associations.enabled": {
        "help": "After a source is ingested or imported, Istaryo Imprint looks in its text for the names and folder paths of your other registered projects and suggests linking the source to them; accepted links make its memories show up in searches for those projects too. The scan only matches names and paths, without a model. Off, no new suggestions appear, but accepted links keep working.",
        "example": "false: if you keep many projects with generic names and the suggestions fill with noise.",
    },
    "associations.auto_accept_paths": {
        "help": "When on, a suggested link is accepted automatically if the source contains the exact registered folder path of another project, and takes effect in search at once. Matches on a project's name alone, or found by the optional local model, always wait for your review; links you already accepted or rejected stay as they are. Off by default, so every link waits for review.",
        "example": "true: when your notes routinely cite full repository paths like /home/you/code/billing-api and you trust those as links.",
    },
    "associations.unassigned_workspace": {
        "help": "Istaryo Imprint uses the working directory recorded in each AI conversation to choose the workspace that learns it, and skips conversations without one (for example from a desktop chat app). A workspace chosen here receives those conversations, like an inbox. It never overrides a recorded directory that belongs to another workspace, and it is cleared if that workspace is deleted.",
        "example": "\"personal\": so desktop-app chats not tied to a project folder are still remembered, in your personal workspace.",
    },
    # ── Audio ingestion ──────────────────────────────────────────────────
    "audio.enabled": {
        "help": "Transcribes audio files (.wav, .mp3, .m4a, .flac, .ogg, .opus and others) during ingestion into timestamped text, with a speech model that runs locally on the CPU; the model chosen in audio.model downloads on first use, and audio never leaves the machine. Off, the file scanner ignores audio. Transcription is CPU-heavy and takes a while for long recordings.",
        "example": "false: if your project folders hold music or sound assets you don't want transcribed.",
    },
    "audio.diarize": {
        "help": "Whether a meeting recording's transcript tells voices apart. On the microphone the main voice is \"You\" and anyone else near it is \"In the room 1\"; in the computer's audio each person on the call is \"Speaker 1\", \"Speaker 2\"..., or \"Others\" when only one spoke. You can rename them on the Recordings page without transcribing again. It runs on this computer with two small models (about 32 MB, downloaded on first use), adding roughly a tenth of the recording's length to transcription. Off, each channel is one speaker, as before.",
        "example": "false: on a slow laptop where every minute of transcription counts and the calls are always one-to-one.",
    },
    "recordings.transcribe_here": {
        "help": "Whether this device transcribes the meeting recordings it makes. On by default; a satellite, as the Android app is, treats it as off unless you set it. Off, stopping a recording queues nothing here: the recording stays stopped and names a paired device that will transcribe it, the most recently seen active pair that syncs recordings. Both devices need sync.recordings on, and off takes effect only while it is. The named device transcribes and tells voices apart when the recording arrives, and the transcript, speakers' names and memories come back by sync. You can name another paired device while the recording still waits.",
        "example": "false on a phone paired with a desktop: the phone records the meeting, the desktop transcribes it.",
    },
    "audio.model": {
        "help": "The local CPU model for audio files and recordings. Large v3 (default, 2.9 GiB) takes about as long as the audio lasts. Large v3 Turbo (1.5 GiB) is about twice as fast. Small (464 MiB) is the lightest. Eek Whisper Turbo (787 MiB) is a Romanian and English trial requiring access to eek/whisper-turbo-ro-en and a Hugging Face login or token. A change transcribes audio files again on the next index. Recordings keep their transcripts until you choose Transcribe again.",
        "example": "\"large-v3-turbo\": on a laptop where transcribing an hour-long meeting with the default model takes too long.",
    },
    "audio.language": {
        "help": "The spoken language. \"auto\" (the default) detects it for each stretch of about 30 seconds and keeps the text in that language, so mixed-language recordings work; a language code forces it and skips detection, which helps when detection guesses wrong on short or accented clips. A change re-transcribes audio the next time it is indexed.",
        "example": "\"ro\": for Romanian meeting recordings that detection sometimes mistakes for another language.",
    },
    "audio.max_file_size_mb": {
        "help": "The largest audio file, in MiB, that is transcribed (1024, 1 GiB, by default); bigger files fail with an error. It keeps huge files from tying up the CPU. A change also re-transcribes existing audio the next time it is indexed.",
        "example": "2048: to transcribe long uncompressed WAV recordings of workshops.",
    },
    "audio.max_duration_minutes": {
        "help": "The longest recording, in minutes, that is transcribed (120 by default), checked against the file's stated length and again while decoding; longer audio fails with an error. CPU transcription time grows with length. A change also re-transcribes existing audio the next time it is indexed.",
        "example": "240: to transcribe a four-hour conference session.",
    },
    # ── Voice ────────────────────────────────────────────────────────────
    "voice.runtime_dir": {
        "help": "The folder for Istaryo Echo's live voice runtime, which voice setup unpacks or builds. Empty uses the voice folder in Istaryo's data directory. Setup needs a few gigabytes free there: about 2 GB with the prebuilt bundle, 4 GB when building. Set it to put the runtime on a larger disk or reuse one you already built.",
        "example": "\"/mnt/data/imprint-voice\": when your home drive is short on space.",
    },
    "voice.stt_backend": {
        "help": "How Echo hears microphone questions. LFM is the default. Eek Whisper Turbo is a trial for Romanian and English. Choosing it downloads it (787 MiB), which needs a Hugging Face account with access to eek/whisper-turbo-ro-en and its token in huggingface.token; Echo hears with LFM until it is there. This leaves Hey Echo detection and speech output unchanged. Choose LFM to switch back.",
        "example": "whisper-turbo-ro-en: to ask Echo questions in Romanian.",
    },
    "voice.tts_backend": {
        "help": "Speech synthesis for Istaryo Echo’s Same model as Chat route. Supertonic 3 runs on CPU and requires separate setup. LFM powers the Small voice model route.",
        "example": "supertonic, after completing the optional Supertonic setup in the Echo voice guide.",
    },
    "voice.tts_language": {
        "help": "Supertonic’s language hint. Auto uses the model’s language-agnostic mode. Choose English or Romanian to give it an explicit pronunciation hint.",
        "example": "ro for Romanian replies.",
    },
    "voice.avatar": {
        "help": "How Istaryo Echo, the voice companion, looks and sounds: \"echo\" (the default) is a synaptic core with a robotic voice, \"iris\" has a female voice and \"kai\" a male one. It changes appearance and voice only, not the answers, from the next voice session.",
        "example": "\"iris\": if you prefer a natural female voice to the robotic one.",
    },
    "voice.wake.idle_seconds": {
        "help": "How long, in seconds, a conversation that \"Hey Echo\" started waits for you to speak again after Echo's reply, before it ends and Echo goes back where it was (15 by default, 5 to 120). Only wake-started conversations end this way; saying \"stop\" or \"that's all\" ends one at once. Turning \"Hey Echo\" on or off is a choice in Echo's settings in the desktop app, not a setting here.",
        "example": "30: if you often pause to think before a follow-up question.",
    },
    "voice.save_conversations": {
        "help": "Whether Istaryo Echo saves its conversations in Chat history (on by default). Each answered exchange is saved as text on this device: your question as Echo heard it, the memory searches of the reply and its answer. Audio, \"Hey Echo\" checks and noise never are. Chat history is not synced and Istaryo Imprint does not learn memories from it; delete a conversation on the Chat page. Turning this off stops saving the conversation in progress from its next answer; turning it on saves your next conversation. Also a switch in Echo's Companion settings.",
        "example": "false: if you want Echo to forget each conversation once you end it or leave it for 30 minutes.",
    },
    # ── Chat ─────────────────────────────────────────────────────────────
    "chat.provider": {
        "help": "Which model answers in chat. \"local\" (the default) runs a bundled llama.cpp model on this computer, and nothing leaves the machine. \"ollama\" and \"vllm\" use a model server you run, on localhost by default. \"anthropic\", \"openai\" and \"gemini\" send your messages, the system prompt (which includes this device's name and working directory) and the memory excerpts chat looks up to that company, and need ANTHROPIC_API_KEY, OPENAI_API_KEY or GOOGLE_API_KEY in the environment. \"connection\" uses the one chat.connection names, which you add in Settings with its address and key. Echo's Same model as Chat route follows this setting; hearing and speech stay on this computer.",
        "example": "\"ollama\" with chat.model \"qwen3:8b\": to use a model you already run in Ollama.",
    },
    "chat.connection": {
        "help": "Which of your model connections answers in Chat, and in Echo's Same model as Chat route, while chat.provider is \"connection\". Add connections in Settings under Model connections: any server that speaks the OpenAI-style API, or Anthropic, OpenAI or Google Gemini. Each has its own model, key, context and longest reply, which replace chat.model, chat.base_url, chat.n_ctx and chat.max_tokens.",
        "example": "a connection named \"Home server\": to have the large model on your own server answer, with its key saved once.",
    },
    "chat.fallback": {
        "help": "When the model connection of Chat and Echo is unreachable, asleep, overloaded or silent, the model on this computer answers that question instead, if it is already downloaded, and the reply says so. It only ever goes from a connection to this computer, never to another service, and never after the reply has started. A wrong key or an unknown model is shown as an error. A server that says it is asleep is woken meanwhile, so a later question gets it.",
        "example": "your home server sleeps when idle and takes two minutes to load: the small local model answers the first question at once, and the server the next ones.",
    },
    "chat.fallback_after_sec": {
        "help": "How long your own server may stay silent after a question before chat.fallback has this computer answer, 5 to 600 seconds. Long conversations add a second for every 1,000 tokens the server must read first. A company's service has no such limit, because some think silently for longer.",
        "example": "90: for a server that loads its model on demand and needs about a minute.",
    },
    "chat.model": {
        "help": "The model name sent to a server provider. Empty uses each provider's default: claude-haiku-4-5 (anthropic), gpt-4o-mini (openai), gemini-2.0-flash (gemini), llama3.2 (ollama) or \"default\" (vllm). The local provider ignores it and uses chat.model_repo, chat.model_file or chat.model_path.",
        "example": "\"gpt-4.1-mini\" with chat.provider \"openai\": a newer OpenAI model than the default.",
    },
    "chat.base_url": {
        "help": "The address chat uses to reach a server provider that speaks the OpenAI-style API. Empty uses the provider's standard address: http://localhost:11434/v1 for ollama, http://localhost:8000/v1 for vllm, the vendor's own API for anthropic, openai and gemini. Set it when Ollama or vLLM runs on another port or machine, or to use an OpenAI-compatible gateway; messages and memory excerpts then go to that machine. For ollama and vllm, IMPRINT_CHAT_API_KEY supplies a key. The local provider ignores it.",
        "example": "\"http://192.168.1.20:11434/v1\" with chat.provider \"ollama\": when Ollama runs on another computer on your network.",
    },
    "chat.local_model": {
        "help": "Which model the local chat provider runs. Qwen3.5 4B (default) is fast on any machine and uses chat.model_repo, chat.model_file and chat.model_path as before. Qwen3.5 35B-A3B is a mixture-of-experts model: about 3B of its 35B parameters work on each token, so it answers about as fast per token but noticeably better; it is a 22 GB download checked against a known checksum, needs about 32 GB of memory, and is offered only on computers that have it. On a GPU with less memory than the model, lower chat.n_gpu_layers so the rest runs on the CPU. Custom takes any GGUF: a file path on this computer, <owner>/<repo>/<file>.gguf on Hugging Face, or a Hugging Face file link. Changing it loads the new model at the next chat; the tagger keeps its own model. Local provider only.",
        "example": "\"qwen3.5-35b-a3b\": better chat answers on a MacBook with 36 GB or more of memory.",
    },
    "chat.model_repo": {
        "help": "The Hugging Face repository the local chat model downloads from the first time you chat; the default is Istaryo's tested Qwen3.5 4B model, checked against a known checksum. Change it, together with chat.model_file, to try another GGUF model (a single-file model format for llama.cpp); gated repositories need huggingface.token. Local provider only; chat.model_path replaces it.",
        "example": "\"unsloth/Qwen3-8B-GGUF\" with chat.model_file \"Qwen3-8B-Q4_K_M.gguf\": a larger local model on a machine with a big GPU.",
    },
    "chat.model_file": {
        "help": "The GGUF file to fetch from chat.model_repo into Istaryo's models folder. A repository often offers several sizes of one model: smaller quantizations (lower-precision copies, such as Q4) load faster and use less memory, at some cost in quality. Local provider only; chat.model_path replaces it.",
        "example": "\"Qwen3.5-4B-Q8_0.gguf\": a higher-precision copy of the default model, if you have memory to spare.",
    },
    "chat.model_path": {
        "help": "The full path to a GGUF model already on disk. When set, it replaces chat.model_repo and chat.model_file and nothing is downloaded; if the file is missing, chat reports an error. Leave it empty to let Istaryo download and manage the model. Local provider only.",
        "example": "\"/home/me/models/Mistral-Nemo-Instruct-Q4_K_M.gguf\": to reuse a model you downloaded for another tool.",
    },
    "chat.n_ctx": {
        "help": "Chat's context window: how many tokens (word pieces of about 4 characters) the model considers at once, conversation and memory lookups together (8192 by default). With the local provider, more lets chat read more before it condenses, but uses more GPU or system memory and loads more slowly. With a remote provider, Istaryo only uses it to decide when to condense long evidence. Raise it if you see \"Chat context exceeded\" and have memory to spare.",
        "example": "16384: on a GPU with enough memory, so long source files fit without section analysis.",
    },
    "chat.n_gpu_layers": {
        "help": "How many layers of the local chat model run on the GPU. -1 (the default) puts them all there, the fastest choice; 0 runs on the CPU only, slower but using no GPU memory; a number in between splits the model when it does not fit in GPU memory. Local provider only.",
        "example": "0: on a laptop whose GPU is needed for other work, or runs out of memory.",
    },
    "chat.max_tokens": {
        "help": "The longest reply, in tokens, the model may write in one turn. That space is held back in the context window, so a higher value leaves less room for memory evidence. Raise it if answers are cut off; lower it for shorter, faster replies, or to spend less with a paid provider.",
        "example": "2048: when you ask for long explanations or code and replies stop mid-sentence.",
    },
    "chat.temperature": {
        "help": "How random the chat model's wording is. Low values, like the default 0.3, keep answers focused and repeatable; higher ones, up to about 1, make them more varied but likelier to drift from the evidence. The section workers that read long text always use 0.1.",
        "example": "0.1: for the most consistent, literal answers about your code and decisions.",
    },
    "chat.research_timeout_sec": {
        "help": "How many seconds chat may spend looking things up before it answers with what it has (300 by default, 10 to 3600); loading the model and writing the final answer are not counted. Raise it for deep questions on a slow machine; lower it for quicker, possibly less thorough answers.",
        "example": "120: for quicker answers on a fast GPU, where five minutes of research is more than you need.",
    },
    "chat.research_token_budget": {
        "help": "A cap on the model tokens one chat answer may use while researching: each request's prompt plus its maximum reply, section workers included; prompts to remote providers are estimated (65536 by default, 1024 to 2,000,000). At the cap, chat answers with the evidence it has. With a paid provider, this roughly limits what one question can cost.",
        "example": "32768 with chat.provider \"anthropic\": to keep the API cost of each question down.",
    },
    "chat.research_no_progress_rounds": {
        "help": "How many lookup rounds in a row may find nothing new before chat stops researching and answers (4 by default, 2 to 20); repeated results, loops and recurring errors count as no progress. Lower values answer sooner; higher ones let the model keep digging when early searches miss.",
        "example": "6: if chat often gives up before finding something you know is in memory.",
    },
    "chat.analysis_workers": {
        "help": "When a question or a looked-up document is too big for the context window, chat splits it into sections that these workers read one after another, taking notes. Each worker keeps its own notes, so more workers keep more separate detail, but each gets less room for notes. 0 turns this off, and oversized input then fails with \"Chat context exceeded\". With a remote provider, every section is sent to it. 2 by default, up to 8.",
        "example": "4: when you often ask about very long files or transcripts and want more detail kept.",
    },
    "chat.tool_format": {
        "help": "How the local chat model writes tool calls, which is how it searches your memory. \"auto\" (the default) reads it from the model's chat template; if it finds no known format, chat runs without memory tools and says so. Set it only for a custom model that can call tools but is not detected (qwen-xml, hermes, llama3 or mistral); \"none\" chats without tools. Local provider only.",
        "example": "\"hermes\": for a Qwen2.5 or Hermes GGUF in chat.model_path whose tool calls are not detected.",
    },
    # ── Session summaries ────────────────────────────────────────────────
    "summarizer.enabled": {
        "help": "After an agent session ends (on its Stop hook), a language model reads the transcript and saves short memories of its decisions, bug causes, reusable patterns, durable facts and a 2–4 sentence recap. Off by default; on, it adds model work after every session and, with a remote provider, API cost.",
        "example": "true with summarizer.provider \"local\": session recaps without anything leaving your machine.",
    },
    "summarizer.provider": {
        "help": "Which model writes session summaries. \"local\" (the default) reuses the tagger's local model (the tagger.local settings), so nothing leaves the machine. \"ollama\" and \"vllm\" use your own model server, on localhost by default. \"anthropic\", \"openai\" and \"gemini\" send the transcript, with the secrets Istaryo recognizes redacted, to that company, spend API tokens, and need ANTHROPIC_API_KEY, OPENAI_API_KEY or GOOGLE_API_KEY; without the key, the summary is skipped.",
        "example": "\"ollama\" with summarizer.model \"qwen3.5:4b\": summaries from a model Ollama serves on this computer.",
    },
    "summarizer.connection": {
        "help": "Which of your model connections writes session recaps while summarizer.provider is \"connection\". Add connections in Settings under Model connections. The transcript goes to that connection with the secrets Istaryo recognizes redacted.",
        "example": "the connection to your own server: better recaps than the small local model, without a company's API.",
    },
    "summarizer.fallback": {
        "help": "When the model connection of session recaps cannot be reached, the model on this computer writes that recap, if it is already downloaded, so the session is not left without one. A server that is only asleep is waited for. Needs summarizer.provider set to \"connection\".",
        "example": "a laptop away from home: its sessions still get recaps while the home server is out of reach.",
    },
    "summarizer.model": {
        "help": "The model name requested from ollama, vllm, anthropic, openai or gemini. The default, qwen3.5:4b, is an Ollama-style name, so change it for another provider. The local provider ignores it and uses the tagger's local model.",
        "example": "\"claude-haiku-4-5\" with summarizer.provider \"anthropic\": summaries from Anthropic's small model.",
    },
    "summarizer.base_url": {
        "help": "The server address the summarizer sends transcripts to. Empty uses http://localhost:11434/v1 for ollama, http://localhost:8000/v1 for vllm, and the vendor's standard API for openai and gemini; local and anthropic ignore it. Set it when your model server runs on another port or machine.",
        "example": "\"http://localhost:8001/v1\" with summarizer.provider \"vllm\": when vLLM listens on a non-default port.",
    },
    "summarizer.min_messages": {
        "help": "Sessions with fewer user messages than this are not summarized, so short exchanges create no noise or cost (5 by default). Raise it to summarize only substantial sessions; lower it if short but important ones are skipped.",
        "example": "10: to summarize only longer working sessions.",
    },
    "summarizer.max_input_tokens": {
        "help": "How much of a transcript, in estimated tokens of about 4 characters, the summarizer reads (5000 by default). Longer transcripts lose their oldest messages and keep the newest; the local provider also trims to what fits its model. More covers more of long sessions but is slower, and costs more with paid providers.",
        "example": "20000 with summarizer.provider \"openai\": to summarize whole long sessions with a large-context remote model.",
    },
    # ── Recall ───────────────────────────────────────────────────────────
    "mcp.tools": {
        "help": "Which tools every new coding-client Istaryo MCP session on this device lists. \"core\" (the default) lists ten: search, recall, get_memory, read_source, store, tasks, task_edit, device_context, skills and skill_edit, with shorter schemas, so every request carries fewer tokens; the other tools are refused there. \"full\" lists every Istaryo tool. Claude Desktop and OpenClaw registrations pin full so those apps keep ingestion and graph tools; Dispatched sessions always get the full list. Clients read it when they connect, so reconnect after changing it.",
        "example": "full: when agents need file_chunks, neighbors, graph_scope, ingest_content or use_workspace as MCP tools.",
    },
    "recall.llm": {
        "help": "Lets the recall tool, which agents use to gather several memory lookups in one call, ask a model on this computer to plan extra lookups and write a short answer with numbered citations. It only works when tagger.llm_provider is \"local\", or ollama/vllm at a localhost address, and never uses a remote provider, so questions and evidence stay on the machine. Recall does not download the model; if it is missing, slow or fails, recall returns the plain results with a note. Off by default.",
        "example": "true: when the tagger already runs a local model and you want recall to return cited answers, not only raw results.",
    },
    "recall.llm_timeout_sec": {
        "help": "How many seconds one recall waits for the local model, planning and answering together, before it returns the evidence without the model (30 by default). Only matters with recall.llm on. Raise it on a slow CPU-only machine; lower it if agents wait too long.",
        "example": "60: on a CPU-only machine where the local model needs more time to plan.",
    },
    # ── Organize ─────────────────────────────────────────────────────────
    "organize.background": {
        "help": "Runs Organize by itself whenever the dashboard's queue is idle, after background tagging: it writes project profiles, finds a project for memories sitting in catch-alls such as Desktop or Code, and proposes core memories. Each pass looks only at what changed since the last one and steps aside whenever another job waits. Settings stay on each device, so turn it on where the local helper model runs best; its moves and proposals reach paired devices. Off by default.",
        "example": "true: on the computer with the strongest GPU, so new memories are sorted into projects as they arrive.",
    },
    "upkeep.background": {
        "help": "Brings what is already stored up to date by itself whenever the dashboard's queue is idle, after background tagging and Organize: memories synced from paired devices get back the date they were first stored, and large data files this computer indexed are kept whole, as ingest now stores them, without a refresh. It works a piece at a time at low priority, rests between pieces, steps aside whenever another job waits, and takes at most ten minutes of each idle run. A file in a WSL distribution waits until that distribution runs. istaryo upkeep does the same in the foreground. On by default.",
        "example": "false: on a laptop running on battery, to leave the work to the next istaryo upkeep or refresh.",
    },
    # ── The Board ────────────────────────────────────────────────────────
    "tasks.lease_minutes": {
        "help": "How long an agent's claim on a Task lasts without its Istaryo renewing it. The holder's Istaryo renews its claims every minute while the agent's session runs, so a claim runs out only when that session or its computer is gone; the Task is then Stale and another agent can take it over. A session that ends on this computer releases its claims at once. 15 minutes by default.",
        "example": "30: when paired devices often sleep for a while and you would rather their agents keep their Tasks.",
    },
    "tasks.stalling_minutes": {
        "help": "How long a claimed Task can go without progress from its holder (a checkpoint, another change to the Task, or any Istaryo call) before the Board marks it Stalling and tells its holder. Nothing is released yet. 60 minutes by default.",
        "example": "30: to hear sooner when an agent stops making progress.",
    },
    "tasks.stale_minutes": {
        "help": "How long a claimed Task can go without progress from its holder before its claim is released and the Task is Stale, even while the holder's session still runs, so another agent can take it over from its last checkpoint. A session left waiting for your input loses its claim after this long, but while it still runs on this computer and its work is pushed nowhere, agents and the Dispatcher leave the Task to you rather than take it over unasked. 120 minutes by default.",
        "example": "240: when agents work on long tasks between checkpoints and you do not want them taken over.",
    },
    "tasks.enabled": {
        "help": "Allow Board work in every workspace on this device, including WSL. Off hides the Board and its tools, stops Dispatched work and leaves the Board in sync. Other devices keep their own settings.",
        "example": "false: keep this device for interactive sessions while other devices work the Board.",
    },
    "tasks.autonomy": {
        "help": "What agents take from the Board without being asked, once they have finished what you asked: ready lets them take a Ready Task, or a Stale one to finish, in the project they work in; stale lets them take only Stale ones; off leaves every Task until you point an agent at it. They never take one assigned to you, one assigned to another client or device, or one that waits on another Task. A workspace can choose its own with istaryo tasks autonomy. ready by default.",
        "example": "stale: to let agents finish abandoned work but start nothing new by themselves.",
    },
    # ── The Dispatcher ───────────────────────────────────────────────────
    "agents.hosted_max": {
        "help": "How many sessions you started from Live (New session) may run at once on this device, in Cursor, Grok and OpenCode together. Istaryo runs each one and you talk to it in its panel, which says what confines it. The Dispatcher's limits do not count them. 4 by default; 0 starts none.",
        "example": "2: to keep at most two hosted sessions open at a time.",
    },
    "dispatch.concurrency": {
        "help": "How many Dispatched sessions may run at once on this device, across every workspace whose Dispatcher you switched on, counting ones started with istaryo tasks dispatch run. Each one works in its own worktree and uses your client's usage. 1 by default; 0 starts none.",
        "example": "2: to let two Tasks be worked at the same time.",
    },
    "dispatch.session_minutes": {
        "help": "How long one Dispatched session, an agent session Istaryo's Dispatcher started for a Task without you, may run. A session still running then is stopped, its claim released with the end of its log, and the run counts as failed. 60 minutes by default.",
        "example": "120: when your Tasks are large and sessions need longer to reach Review.",
    },
    "dispatch.daily_limit": {
        "help": "How many Dispatched sessions the Dispatcher starts on this device in one day, counted from midnight, including ones started with istaryo tasks dispatch run (which this limit never refuses). Once reached, the Board's strip says so and more start the next day. 10 by default.",
        "example": "4: to keep the Dispatcher's use of your clients' plans small.",
    },
    "dispatch.failure_limit": {
        "help": "How many Dispatched sessions may fail in a row (end without reaching Review, crash, or run past their time limit) before the Dispatcher switches its other roles off on this device and tells you in a comment. Mend stays on if you enabled it. Stopped sessions and mendings leave the streak unchanged. 3 by default; 0 never switches it off.",
        "example": "1: to look at the very first failure before anything else runs.",
    },
    "dispatch.min_free_percent": {
        "help": "How much of the temp filesystem must be free, in percent, for the Dispatcher to start a session: the disk that holds each run's own temp folder (~/.imprint/tmp, inside WSL for projects there) and /tmp, which WSL keeps in memory. Below it the Dispatcher starts nothing and its status says which disk is short, instead of letting builds and tests fail with \"no space left on device\". Running sessions go on. 10 by default; 0 never holds.",
        "example": "5: on a large disk that stays above 5% free but under 10%.",
    },
    "dispatch.unlanded_limit": {
        "help": "How many Done Tasks of one project may wait to land on its base before Work starts no new Ready Task in that project. Review, Land, landing rework (a Task sent back after Done) and other projects keep running. The Board's strip and Needs you say when Work is paused. 5 by default; 0 never pauses Work.",
        "example": "3: to pause new work in a project sooner when reviewed Tasks pile up off its base.",
    },
    "dispatch.mend.pass_over_minutes": {
        "help": "How long the Dispatcher may pass over one Task for the same reason before that is a symptom on the Board's strip, in istaryo tasks dispatch status, and in Needs you's Symptoms group, whether or not Mend is on. 30 minutes by default; 0 turns the check off.",
        "example": "15: to hear sooner when a Task is stuck behind the same pass-over reason.",
    },
    "dispatch.mend.waiting_minutes": {
        "help": "How long something waits in Needs you before Mend looks at it, once you let Mend decide for you. One mending takes up to ten things of one project, settles what does not need you and says of the rest why it does. 30 minutes by default; 0 keeps everything with you.",
        "example": "120: to have two hours to answer yourself first.",
    },
    "dispatch.mend.failures_in_a_row": {
        "help": "How many Dispatched sessions may fail in a row on this device before that streak is a symptom, short of the failure limit that switches roles off. 2 by default; 0 turns the check off.",
        "example": "1: to see the first failure as a symptom at once.",
    },
    "dispatch.mend.switch_off": {
        "help": "Whether a Dispatcher that switched itself off after dispatch.failure_limit failures shows as a symptom, until a role other than Mend is switched on again. Only a switch-off the Dispatcher recorded counts, never roles you switched off yourself. Turning this setting off also hides the switch-off from Needs you. On by default.",
        "example": "false: hide the switch-off symptom. The comment on the last failed Task still appears.",
    },
    "dispatch.mend.not_landed_hours": {
        "help": "How many hours a Done Task may wait to land on its base before that wait is a symptom. Tasks waiting for your merge stay in Waiting to land without triggering this symptom. The default is 2 hours. Set 0 to turn the check off.",
        "example": "6: to treat a shorter wait as ordinary Landing work.",
    },
    "dispatch.mend.deploy_conflicts": {
        "help": "How many times Land may meet conflicts on one Done Task within dispatch.mend.deploy_conflict_hours before that is a symptom: each landing session Land starts that begins with Git stopped on conflicts counts once, on this device or a paired one. 2 by default; 0 turns the check off.",
        "example": "3: to wait for a third conflict before calling it a symptom.",
    },
    "dispatch.mend.deploy_conflict_hours": {
        "help": "The window, in hours, over which deploy conflicts on one Task are counted for a symptom. 24 by default; 0 turns the check off.",
        "example": "12: to count only conflicts from the last half day.",
    },
    "dispatch.mend.ci_failed": {
        "help": "Show failing base CI as a symptom when gh is available. Mend combines failing, timed-out, startup-failure and action-required push workflows on the current remote base commit into one symptom. It uses Land's verdict when available. The result is cached for a few minutes. On by default.",
        "example": "false: when this device has no GitHub access or you do not want CI red as a symptom.",
    },
    "dispatch.mend.stopgap_due": {
        "help": "Whether a stopgap recorded on this device (a setting or role changed with --until-tasks, --until-commits or --until-date, or marked temporary in Settings or on the Board's strip) is a symptom once its restore condition holds: the installed release carries the named Tasks or commits, or the date has passed. Its mending asks you to restore or keep the value; only your answer changes it. On by default.",
        "example": "false: to stop being asked about stopgaps on this device; they stay recorded and shown beside the setting.",
    },
    "dispatch.mend.pr_ci_failed": {
        "help": "Whether failing checks on an open pull request of a Task's branch, or of the one Land keeps for it, are a symptom when gh is available (ADR 0327). Istaryo reads them from the list of the repository's open pull requests the GitHub gate keeps, and reads each failed run's log once for the names of its failing tests and steps. On by default.",
        "example": "false: when pull requests' checks are watched elsewhere.",
    },
    "dispatch.mend.base_flake_hours": {
        "help": "Hours within which the same check failing on the same test (or step) on two or more pull requests into one base is one symptom on the base instead of one per pull request (ADR 0327). Its mending diagnoses once and files one Task; once that lands, Istaryo reruns the waiting runs once. 24 by default; 0 keeps every pull request's failure apart.",
        "example": "72: to gather failures that recur over a few days.",
    },
    "dispatch.mend.release_due": {
        "help": "Whether landed work that waits for a release is a symptom when gh is available (ADR 0332): Tasks a stopgap on this device waits for, or Done Tasks tagged needs-release, when the base's CI passed on a commit that carries them all and no release carries it. With Mend on, its mending asks you once per commit whether to build a prerelease; only your yes runs the project's release workflow (istaryo tasks dispatch release-workflow), once. On by default.",
        "example": "false: when releases are built on a schedule elsewhere.",
    },
    "dispatch.mend.daily_limit": {
        "help": "How many mending sessions this device may start in a day when Mend is on. Mendings also count toward dispatch.concurrency and dispatch.daily_limit. 6 by default; 0 starts none.",
        "example": "2: to keep Mend diagnoses rare on a quiet device.",
    },
    "dispatch.github.floor": {
        "help": "Every gh call Istaryo makes goes through one gate that counts it and reads what is left of your GitHub account's hourly budget, which every device and agent session signed in as you shares (ADR 0326). While less than this percent of a budget is left, background polling (CI and pull-request checks, Mend's symptoms) waits until GitHub's reset; what you ask for and merges in progress still go through. 20 by default; 0 never holds polling.",
        "example": "40: to keep more of the hour for your own gh and agents on a busy account.",
    },
    "dispatch.setup_projects": {
        "help": "When a role of this device's Dispatcher has work in a project this device has no folder for, clone that project's repository into ~/.imprint/projects/<project> (on Windows, inside the WSL distribution your other projects live in, if they all share one) and use it, from the remote and branch another device that has the project recorded (ADR 0253). The clone uses this device's own git credentials; one that fails shows on the Board's strip and is tried again later. Istaryo never deletes a clone. On by default.",
        "example": "false: to keep this device to the projects you set up yourself.",
    },
    "dispatch.review_rounds": {
        "help": "How many times Dispatched reviews may send a Task back to Ready, counted on every paired device, before the Dispatcher hands the Task to you (ADR 0255). A reviewer that finds an earlier round's finding still unfixed hands it to you sooner. 4 by default.",
        "example": "2: to see a Task after its second failed review.",
    },
    "dispatch.decision_wait_hours": {
        "help": "How long a decision Question an agent asked on a Task waits for your answer before Istaryo takes the agent's recommendation, records it as an Assumption and offers the Task again (ADR 0256). Questions about security, data loss, spending or access always wait for you. You can still answer later: an answer that differs sends the work back. The same wait gives you time to object before a complete Refinement moves to Ready (ADR 0257). 12 by default; 0 disables both automatic actions.",
        "example": "48: to have two days to answer before agents go ahead.",
    },
    "dispatch.codex.command": {
        "help": "The Codex binary the Dispatcher starts for Dispatched sessions, when codex is neither on the PATH of the system the project lives on nor bundled with the ChatGPT/Codex VS Code extension. Empty by default.",
        "example": "/opt/codex/bin/codex: when Codex is installed outside PATH.",
    },
    "dispatch.cursor.command": {
        "help": "The Cursor CLI binary for Dispatched and hosted sessions. Left empty, Istaryo takes cursor-agent, else agent, on the PATH of the system the project lives on (in WSL, its login shell's PATH) when that program is Cursor CLI, else the newest version Cursor's installer keeps in ~/.local/share/cursor-agent/versions. Cursor CLI is started only where its sandbox runs: on Linux, a kernel with Landlock. Empty by default.",
        "example": "/opt/cursor/cursor-agent: when Cursor CLI is installed outside PATH and its installer's folder.",
    },
    "dispatch.opencode.command": {
        "help": "The OpenCode binary for Dispatched sessions, when opencode is neither on the PATH of the system the project lives on nor in a folder its installers use, such as ~/.opencode/bin. OpenCode runs inside Istaryo's sandbox using bubblewrap on Linux and in WSL or Seatbelt on Apple Silicon Macs, with the model your opencode.json sets. Empty by default.",
        "example": "/opt/opencode/bin/opencode: when OpenCode is installed outside PATH and its installers' folders.",
    },
    "dispatch.grok.command": {
        "help": "The Grok binary for Dispatched sessions, when grok is neither on the PATH of the system the project lives on nor in a folder its installer uses, such as ~/.grok/bin. Grok runs inside Istaryo's sandbox using bubblewrap on Linux and in WSL or Seatbelt on Apple Silicon Macs, with the model and sign-in of your own Grok. Empty by default.",
        "example": "/opt/grok/bin/grok: when Grok is installed outside PATH and its installer's folders.",
    },
    "dispatch.default_client": {
        "help": "Empty by default: when a role has no pin of its own, Tasks assigned to no client go to the clients you allow in turn, one after another (Claude Code, Codex, Cursor CLI, OpenCode, Grok), skipping one that is unavailable or already running a session, and each review goes to the next client that did not do the work (ADR 0261). Set it to claude-code, codex, cursor, opencode or grok to send every unassigned Task to that client instead, unless a role pin or Task assignee says otherwise. Per-role pins are set on the Board's strip or with istaryo tasks dispatch client (ADR 0298). A Task assigned to a client always goes to that client, or waits when it is not available here.",
        "example": "codex: to have Codex work every unassigned Task, and the other clients review it.",
    },
    "dispatch.ci_wait_minutes": {
        "help": "Minutes Land waits for an unknown GitHub base CI result before it may push. The wait survives a restart. A known failure always holds that base until its current commit passes CI. The default is 60 minutes.",
        "example": "90: give CI 90 minutes to report a result before Land may proceed on an unknown verdict.",
    },
    "dispatch.deploy_branches": {
        "help": "Land pushes to the remote’s default branch (usually main) only if it is listed here. The list is empty by default. A device migrated from Shepherd alone lands only approved pull requests into non-default branches, regardless of this list.",
        "example": "main: when Tasks are worked from main and a passed review should reach it by itself.",
    },
    "dispatch.per_task_pr_projects": {
        "help": "List projects that should keep landing each Task separately, with one pull request per Task where needed. Separate the names with commas. Set this before the first Task starts on each device that starts Features.",
        "example": "shop, api keeps the per-Task workflow for shop and api while other projects use Feature branches.",
    },
    "dispatch.feature_branches": {
        "help": "When on, each new Feature gets a Feature branch (feature/<id>-<slug>) that its Tasks merge into; the Feature lands on the project base as a whole once its Tasks are Done. On by default. Features that already had a started Task when you turn it on keep landing each Task on the base. In Features, pause landing or choose to land each Task separately before the first Task starts.",
        "example": "Set false to land the Tasks of new Features individually.",
    },
    "dispatch.excluded_clients": {
        "help": "Clients the Dispatcher never starts on this device, though they are installed and connected; the Board's strip unticks them here. Empty by default: every available client is allowed.",
        "example": "codex: to keep Dispatched sessions to Claude Code.",
    },
    "dispatch.claude_code.command": {
        "help": "The Claude Code binary the Dispatcher starts for Dispatched sessions, when claude is not on the PATH of the system the project lives on. Empty by default: the Dispatcher looks for claude on PATH.",
        "example": "/home/me/.local/bin/claude: when Claude Code is installed outside PATH.",
    },
    "instructions.full_rules": {
        "help": "Clients that get Istaryo's full rules block in their global instructions file instead of the short one. Claude Code, Codex, Cursor, Copilot, OpenCode and Grok load skills, so setup writes them four lines that say to search Istaryo Imprint first and to load the imprint skill for the rest; a client listed here gets the whole guidance in its file, as Cline and the desktop apps always do. Istaryo adds a client itself when its agents search first less often after the switch. Takes effect the next time setup or istaryo connect runs for that client. Empty by default.",
        "example": "codex,cursor: to keep the full guidance in Codex's AGENTS.md and Cursor's rule.",
    },
    "organize.auto_move": {
        "help": "Lets Organize move a source by itself when the evidence is strong: the source names exactly one project's registered folder, or one distinctive project name (such as checkout-service) at least twice and no other. Those moves are listed on the Organize page with an undo. Weaker proposals, including every one that rests on the local model's reading, wait for your review. On by default; off sends every proposal to review.",
        "example": "false: to review every move yourself before anything changes project.",
    },
    # ── Workspaces and updates ───────────────────────────────────────────
    "workspace.unassigned": {
        "help": "The workspace (a separate set of memories) used by agent sessions that no project assigns one, such as desktop app chats, or folders without an approved .imprint/workspace.json or workspace root. Empty (the default) uses whichever workspace is active in the CLI and dashboard at the time; set it to keep such sessions in one fixed workspace. It resets to empty if that workspace is removed.",
        "example": "\"personal\": so Claude Desktop chats always use your personal workspace, not whichever work workspace is active.",
    },
    "sync.push": {
        "help": "Send an encrypted notification when a Question, a Task waiting for your review or a comment to you originates here. Only paired devices that asked for notifications and receive this workspace can get one. Turning this off also withdraws this device's request for notifications at the next sync.",
        "example": "false to silence notifications from this device.",
    },
    "sync.push_hosts": {
        "help": "The exact HTTPS host names this device trusts for paired notifications. Include a port for a nonstandard port. Enter only hosts, never subscription URLs. A paired phone can use your own gateway or a UnifiedPush distributor after you add its host and sync again.",
        "example": "push.quentistaryo.com,push.example.org to allow both gateways.",
    },
    "sync.recordings": {
        "help": "Whether this device exchanges meeting recordings with paired devices: the audio, the details and the transcript, end-to-end encrypted like the rest of sync. Both devices must turn it on, since recordings hold other people's voices. Once on, finished recordings travel by themselves; the audio goes in 1 MiB pieces, so an interrupted transfer resumes. A recording deleted on one device, or its audio deleted, is deleted on the other too. The transcript's memories sync either way, like any memories. Recordings larger than audio.max_file_size_mb are not received.",
        "example": "true on your laptop and your desktop: record a call on the laptop, listen to it or transcribe it again on the desktop.",
    },
    "sync.notes": {
        "help": "Whether this device exchanges your Notes with paired devices: the exact words, secrets in them included, with their versions and the Trash, end-to-end encrypted like the rest of sync, so the relay cannot read them. On by default; both devices must have it on. A Note edited on two devices before they synced keeps the words edited last, and the others stay as a version. One deleted for good is deleted on the other device too. Off, the device keeps the Notes it has and neither sends nor receives any; what search holds of each Note, with its secrets hidden, syncs either way, like any memories.",
        "example": "false on a shared or work computer that should find what your Notes say but not hold them.",
    },
    "sync.satellite": {
        "help": "Whether this device is a satellite, as the Android app is: it pairs and syncs like any device but keeps only the small datasets (the Board, Notes, Artifacts, core memories, skills and personas, and recordings where both turn them on). Paired devices send it no memories, facts or source snapshots, and their Dispatchers neither wait for it nor send it claims. Search, chat and transcription go to a linked device instead. The Android app sets it; a laptop or desktop leaves it off.",
        "example": "true only in the Android app's own data folder.",
    },
    "sync.home_device": {
        "help": "The fingerprint of the paired device you prefer for searches, recall, Chat, captures and help with Notes on this satellite. Leave it empty to pick the most recently seen linked device that can answer. The same choice applies when your preferred device is offline or cannot handle that request. Each request goes to one device.",
        "example": "a3f2c1d4 to ask your laptop first if that is its fingerprint on the Devices page.",
    },
    "sync.reembed_received": {
        "help": "Memories synced between the default MLX and llama.cpp runtimes are searchable as soon as they arrive. During upkeep this device embeds them again with its own runtime. Turn this off to keep using the received vectors. Search rankings may differ until this device replaces them.",
        "example": "Turn this off on a busy laptop and back on later to let upkeep catch up.",
    },
    "artifacts.sync": {
        "help": "Whether this device exchanges Artifacts, the pages, documents, diagrams and mockups agents make, with paired devices, end-to-end encrypted like the rest of sync. On by default: every kept Version of every Artifact in a paired workspace reaches the other device by itself, with its files in 1 MiB pieces that resume where an interrupted transfer stopped. Deleting an Artifact deletes it on the other device too, but one sync never deletes more than half of a workspace's Artifacts when that is 200 or more. Off, the device keeps the Artifacts it has and neither sends nor receives any; the other device must also have it on. What memory search holds of each Artifact, its latest Version's text, syncs either way, like any memories.",
        "example": "false on a device short of disk space, to keep only the Artifacts made on it.",
    },
    "desktop.floating_orb": {
        "help": "In the desktop app, whether a small floating Istaryo button stays on screen while the dashboard is hidden, with Dashboard, Echo, Record and Agents around it. Off (the default), minimizing keeps the dashboard in the taskbar, closing hides it to the tray, and nothing floats over other windows. A running recording shows the button either way, because it is where a hidden recording shows and stops; it goes when the recording ends. A change applies the next time the dashboard is hidden.",
        "example": "true: to start a recording or talk to Echo with one click while the dashboard is out of the way.",
    },
    "desktop.notify_waiting": {
        "help": "In the desktop app, whether a notification says each time an agent on this computer starts waiting for you: its turn ended, or it asked you something. The floating button, its Agents action and the tray show how many wait either way. Off by default, since several agents at once make it noisy. The count follows Live's rules, read from the agents' own transcripts every 30 seconds, and asks no model.",
        "example": "true: to hear when an agent needs you while you work in another window.",
    },
    "ui.mode": {
        "help": "Which dashboard this device shows. Simple keeps the everyday pages (Home, Chat, Search, Voice, Recordings, Reminders, Library, About you, Skills, Devices, Settings), a short list of settings and plain words; Advanced shows every page and every setting. It only changes what is shown: both read and write the same memories and settings, every address works in both, and nothing is turned off. The first start after this setting arrived chose it once: advanced for an installation that had already been used, simple for a new one. The switch is also in the top bar.",
        "example": "\"advanced\": to see the queue, agent sessions and every setting while you look into a problem; back to \"simple\" afterwards.",
    },
    "ui.tutorials": {
        "help": "Whether a page's short tutorial starts the first time it opens in a browser or in the desktop app. A tutorial points at a few controls of the page, one step at a time, and can be skipped; \"Skip all tutorials\" turns this off. Off, nothing starts by itself, and the help button in the top bar still replays the tutorial of the page you are on. Which tutorials were already seen is kept per browser, not here. An installation that was already in use when tutorials arrived starts with this off.",
        "example": "false: on a computer whose user knows the dashboard; true again before handing it to someone new.",
    },
    "update.channel": {
        "help": "Which releases `istaryo update` and the dashboard's update check offer. \"stable\" (the default) offers releases from main only; \"dev\" also offers prerelease builds from the dev branch, which are less tested, and stable releases once they are newer. --stable or --dev overrides it for one `istaryo update`.",
        "example": "\"dev\": to try fixes before they reach a stable release, on a machine where occasional breakage is acceptable.",
    },
    "update.auto": {
        "help": "Whether the dashboard installs a new release on the update channel by itself. It looks every 30 minutes (asking GitHub at most every 6 hours) and installs only when nothing would be interrupted: no job, recording, chat reply or Echo conversation running, no agent using Istaryo in the last 15 minutes, and no keyboard or mouse input for 10 minutes where the system can tell (Windows, macOS). An update restarts the dashboard and, on Windows, closes and reopens the desktop app. macOS package installs still ask, since the Installer needs you. It needs the dashboard to be running; `istaryo update` works either way.",
        "example": "false: on a machine where you want to choose when Istaryo changes, for example before a demo.",
    },
    "collection": {
        "help": "The name of the Qdrant collection (the table of vectors) the \"default\" workspace stores its memories in; other workspaces always use \"memories_<workspace>\". Changing it points the default workspace at a different collection, empty or not: the old memories stay where they were but are no longer searched. Use workspaces to keep memories apart, and leave this alone.",
        "example": "\"memories\", the default: set it back if search suddenly returns nothing after it was changed.",
    },
}
