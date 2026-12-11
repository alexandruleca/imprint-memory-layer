"""Metadata tag derivation for chunks.

Four layered sources, ordered from cheap+reliable to rich+expensive:

  1. derive_deterministic(rel_path) → {lang, layer, kind} from file metadata.
  2. derive_keywords(content)       → domain:[...] via hand-rolled keyword dict.
  3. derive_zero_shot(vector)       → topics:[...] by cosine against label
                                       prototypes (on by default; opt-out via
                                       IMPRINT_ZERO_SHOT_TAGS=0).
  4. derive_llm_classify(content)   → {type, domains[], topics[]} via a single
                                       LLM call (opt-in via IMPRINT_LLM_TAGS=1;
                                       anthropic, openai, ollama, vllm, gemini
                                       or local). Replaces keyword domains,
                                       zero-shot topics and classifier.py regex.
                                       Uses dynamic taxonomy registry to
                                       prefer existing labels while allowing
                                       new ones to emerge. Every provider
                                       receives the prompt with its secrets
                                       redacted (ADR 0060).

  The ``local`` provider runs the shared local helper via llama-cpp-python —
  no API key, no network.

`build_payload_tags` is the orchestrator — always runs (1) and (2) when LLM
is off, or (1) and (4) when LLM is on. Merges results into a single
structured dict that matches the vectorstore payload schema.
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any

# ── 1. Deterministic (ext + path) ──────────────────────────────
_EXT_LANG = {
    ".py": "python",
    ".ts": "typescript", ".tsx": "typescript",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".vue": "vue", ".svelte": "svelte",
    ".go": "go",
    ".rs": "rust",
    ".java": "java", ".kt": "kotlin",
    ".swift": "swift",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "csharp",
    ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp", ".c": "c", ".h": "c", ".hpp": "cpp",
    ".sql": "sql",
    ".graphql": "graphql", ".gql": "graphql",
    ".proto": "protobuf",
    ".sh": "shell", ".bash": "shell", ".zsh": "shell",
    ".md": "markdown", ".txt": "text",
    ".yaml": "yaml", ".yml": "yaml",
    ".toml": "toml",
    ".json": "json",
    ".html": "html", ".htm": "html", ".css": "css",
    # Document formats (routed through imprint.extractors).
    ".pdf": "pdf",
    ".docx": "docx", ".doc": "doc",
    ".pptx": "pptx",
    ".xlsx": "xlsx", ".csv": "csv", ".tsv": "csv",
    ".epub": "epub",
    ".rtf": "rtf",
    ".eml": "email", ".mbox": "email",
    ".png": "image", ".jpg": "image", ".jpeg": "image",
    ".gif": "image", ".bmp": "image", ".tiff": "image",
    ".tif": "image", ".webp": "image",
}

# Lang values that are "prose-ish" — the LLM is allowed to refine these with
# a natural-language name (english, romanian, …) since the extension alone
# can't distinguish the spoken language of the text. For anything else the
# extension-derived coding language wins.
_PROSE_LANGS = {"", "markdown", "text", "conversation", "html", "rtf"}

_LAYER_PATTERNS = [
    ("api",       [r"(?:^|/)api(?:/|$)", r"(?:^|/)backend(?:/|$)", r"(?:^|/)server(?:/|$)"]),
    ("ui",        [r"(?:^|/)ui(?:/|$)", r"(?:^|/)frontend(?:/|$)", r"(?:^|/)components?(?:/|$)", r"(?:^|/)views?(?:/|$)", r"(?:^|/)pages?(?:/|$)"]),
    ("tests",     [r"(?:^|/)tests?(?:/|$)", r"(?:^|/)__tests__(?:/|$)", r"(?:^|/)spec(?:/|$)", r"\.test\.", r"\.spec\."]),
    ("infra",     [r"(?:^|/)infra(?:/|$)", r"(?:^|/)deploy(?:/|$)", r"(?:^|/)k8s(?:/|$)", r"(?:^|/)docker(?:/|$)", r"(?:^|/)terraform(?:/|$)"]),
    ("config",    [r"(?:^|/)config(?:/|$)", r"(?:^|/)settings(?:/|$)"]),
    ("migrations", [r"(?:^|/)migrations?(?:/|$)"]),
    ("docs",      [r"(?:^|/)docs?(?:/|$)", r"(?:^|/)documentation(?:/|$)"]),
    ("scripts",   [r"(?:^|/)scripts?(?:/|$)", r"(?:^|/)tools?(?:/|$)"]),
    ("cli",       [r"(?:^|/)cmd(?:/|$)", r"(?:^|/)cli(?:/|$)"]),
]
_LAYER_RES = [(name, [re.compile(p, re.IGNORECASE) for p in pats]) for name, pats in _LAYER_PATTERNS]


_DOC_EXTS = {".pdf", ".docx", ".doc", ".pptx", ".xlsx", ".csv", ".tsv",
             ".epub", ".rtf", ".html", ".htm", ".eml", ".mbox"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff", ".tif", ".webp"}


def _derive_kind(rel_path: str) -> str:
    name = os.path.basename(rel_path).lower()
    stem, ext = os.path.splitext(name)
    # URL sources (prefixed with http:// or https://) → web.
    if rel_path.startswith(("http://", "https://")):
        return "web"
    if ext in _IMAGE_EXTS:
        return "ocr"
    if ext in _DOC_EXTS:
        return "document"
    if stem.startswith("test_") or stem.endswith("_test") or ".test." in name or ".spec." in name:
        return "test"
    if stem.startswith("migration_") or "migrate" in stem:
        return "migration"
    if name in {"readme.md", "readme.txt", "readme"}:
        return "readme"
    if stem.endswith("_types") or name.endswith(".d.ts"):
        return "types"
    if stem.startswith("__") or name == "__init__.py":
        return "module"
    return "source"


def derive_deterministic(rel_path: str) -> dict:
    # Non-file source schemes used internally: conversation transcripts,
    # auto-extracted chat memories. These have no file extension, so
    # without the explicit check retag would wipe lang/layer/kind.
    if rel_path.startswith("conversation/"):
        return {"lang": "conversation", "layer": "session", "kind": "qa"}
    if rel_path == "auto-extract" or rel_path.startswith("auto-extract/"):
        return {"lang": "conversation", "layer": "session", "kind": "auto-extract"}

    is_url = rel_path.startswith(("http://", "https://"))
    ext = os.path.splitext(rel_path)[1].lower() if not is_url else ""
    if is_url:
        # URL path may or may not carry an ext; guess lang from URL ext
        # when present, otherwise default to html.
        from urllib.parse import urlparse
        path_part = urlparse(rel_path).path
        url_ext = os.path.splitext(path_part)[1].lower()
        lang = _EXT_LANG.get(url_ext, "html")
    else:
        lang = _EXT_LANG.get(ext, "")
    layer = ""
    p = rel_path.replace("\\", "/")
    for name, regs in _LAYER_RES:
        if any(r.search(p) for r in regs):
            layer = name
            break
    return {"lang": lang, "layer": layer, "kind": _derive_kind(rel_path)}


# ── 2. Keyword dictionary for domain tags ──────────────────────
# Order-insensitive. Each entry: domain_tag -> list of keyword patterns.
# Matches are whole-word (or part-of-identifier) and case-insensitive.
_DOMAIN_KEYWORDS: dict[str, list[str]] = {
    "auth": [
        r"\bauth(?:entication|orization)?\b", r"\bjwt\b", r"\boauth2?\b",
        r"\blogin\b", r"\blogout\b", r"\bsession\b", r"\btoken\b", r"\bcookie\b",
        r"\bpassword\b", r"\bbcrypt\b", r"\bsaml\b", r"\brbac\b",
    ],
    "db": [
        r"\bsql\b", r"\bquery\b", r"\bmigration\b", r"\btable\b", r"\bschema\b",
        r"\bpostgres\b", r"\bmysql\b", r"\bsqlite\b", r"\bmongo(?:db)?\b",
        r"\bredis\b", r"\borm\b", r"\bprisma\b", r"\bsequelize\b",
        r"\btransaction\b", r"\bindex\b", r"\bforeign\s+key\b",
    ],
    "api": [
        r"\brest\b", r"\brpc\b", r"\bgraphql\b", r"\bendpoint\b", r"\broute\b",
        r"\bwebhook\b", r"\bhttp\b", r"\brequest\b", r"\bresponse\b",
        r"\bcors\b", r"\bmiddleware\b", r"\bcontroller\b",
    ],
    "math": [
        r"\bmatrix\b", r"\bvector\b", r"\bquaternion\b", r"\bequation\b",
        r"\bgeometry\b", r"\blinear\s+algebra\b", r"\btrigonometry\b",
        r"\bdot\s+product\b", r"\bcross\s+product\b", r"\btransform(?:ation)?\b",
    ],
    "rendering": [
        r"\bwebgl\b", r"\bshader\b", r"\bthree\.?js\b", r"\bopengl\b",
        r"\bcanvas\b", r"\btexture\b", r"\bmaterial\b", r"\bmesh\b",
        r"\bgeometry\b", r"\brender(?:er|ing)?\b", r"\bframebuffer\b",
    ],
    "ui": [
        r"\breact\b", r"\bvue\b", r"\bsvelte\b", r"\bcomponent\b",
        r"\bhook\b", r"\bprop(?:s)?\b", r"\bstate\b", r"\bredux\b",
        r"\bzustand\b", r"\btailwind\b", r"\bmui\b", r"\bantd\b",
    ],
    "testing": [
        r"\bjest\b", r"\bmocha\b", r"\bvitest\b", r"\bpytest\b", r"\bcypress\b",
        r"\bplaywright\b", r"\bassertion\b", r"\bmock\b", r"\bstub\b", r"\bfixture\b",
    ],
    "infra": [
        r"\bdocker\b", r"\bkubernetes\b", r"\bk8s\b", r"\bterraform\b",
        r"\bci/?cd\b", r"\bgithub\s+actions\b", r"\bgitlab\s+ci\b",
        r"\bhelm\b", r"\bansible\b", r"\baws\b", r"\bgcp\b", r"\bazure\b",
    ],
    "ml": [
        r"\bembedding\b", r"\bvector\s+(?:store|db|database)\b", r"\bllm\b",
        r"\btransformer\b", r"\bonnx\b", r"\btokeniz(?:er|ation)\b",
        r"\bchunk(?:ing|er)?\b", r"\bcosine\s+similarity\b",
        r"\bhuggingface\b", r"\bopenai\b", r"\banthropic\b", r"\bclaude\b",
    ],
    "perf": [
        r"\bperformance\b", r"\blatenc(?:y|ies)\b", r"\bthroughput\b",
        r"\boom\b", r"\bmemory\s+leak\b", r"\bcpu\b", r"\bgpu\b",
        r"\bcache\b", r"\bcaching\b", r"\bbenchmark\b", r"\boptimiz(?:e|ation)\b",
    ],
    "security": [
        r"\bxss\b", r"\bcsrf\b", r"\bsql\s+injection\b", r"\bvulnerab(?:ility|le)\b",
        r"\bsanitiz(?:e|ation)\b", r"\bescape\b", r"\brate\s+limit(?:ing)?\b",
    ],
    "build": [
        r"\bwebpack\b", r"\bvite\b", r"\brollup\b", r"\besbuild\b",
        r"\bbabel\b", r"\bswc\b", r"\btsc\b", r"\bbuild\b",
    ],
    "payments": [
        r"\bstripe\b", r"\bpaypal\b", r"\bcheckout\b", r"\binvoice\b",
        r"\bsubscription\b", r"\bpricing\b",
    ],
}
_DOMAIN_RES = {k: [re.compile(p, re.IGNORECASE) for p in v] for k, v in _DOMAIN_KEYWORDS.items()}


def derive_keywords(content: str) -> list[str]:
    """Return list of domain tags matched by keyword dict. Deterministic order."""
    hits = []
    for domain, regs in _DOMAIN_RES.items():
        score = sum(1 for r in regs if r.search(content))
        if score >= 1:
            hits.append((domain, score))
    # Sort by score desc, cap to 5 most relevant
    hits.sort(key=lambda x: -x[1])
    return [h[0] for h in hits[:5]]


# ── 3. Zero-shot via embedding prototypes ──────────────────────
# Store pre-embedded label vectors in data/label_prototypes.npy once, reuse
# for every ingest. Cheap (one cosine per chunk per label).
_PROTOTYPE_LABELS = [
    "authentication and authorization",
    "database schema and queries",
    "api routing and http handlers",
    "mathematical operations and geometry",
    "3d rendering shaders and materials",
    "ui components state and rendering",
    "test fixtures and assertions",
    "infrastructure deployment and ci",
    "machine learning embeddings and models",
    "performance optimization and caching",
    "security vulnerabilities and sanitization",
    "build tooling and bundlers",
    "payments billing and subscriptions",
    "data ingestion and pipelines",
    "logging and observability",
    "error handling and retries",
]
_PROTOTYPE_TAGS = [
    "auth", "db", "api", "math", "rendering", "ui", "testing", "infra",
    "ml", "perf", "security", "build", "payments", "ingest", "logging", "errors",
]

_prototype_matrix = None
_prototype_identity = None


def _load_prototypes():
    global _prototype_matrix, _prototype_identity
    from . import config as _cfg
    import hashlib
    identity = hashlib.sha256((_cfg.embedding_identity() + repr(_PROTOTYPE_LABELS)).encode()).hexdigest()
    if _prototype_matrix is not None and _prototype_identity == identity:
        return _prototype_matrix

    from . import config as _cfg
    import numpy as np

    cache_path = _cfg.get_data_dir() / "models" / "prototypes" / f"{identity}.npy"
    if cache_path.exists():
        try:
            mat = np.load(cache_path)
            if mat.shape == (len(_PROTOTYPE_LABELS), _cfg.EMBEDDING_DIM):
                _prototype_matrix = mat
                _prototype_identity = identity
                return mat
        except Exception:
            pass

    # Embed labels once and cache.
    from . import embeddings as emb
    vectors = emb.embed_documents_batch(_PROTOTYPE_LABELS, batch_size=8)
    import numpy as np
    mat = np.array(vectors, dtype=np.float32)
    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        np.save(cache_path, mat)
    except Exception:
        pass
    _prototype_matrix = mat
    _prototype_identity = identity
    return mat


def derive_zero_shot(vector: list[float], threshold: float = 0.35, top_k: int = 3) -> list[str]:
    """Match chunk vector against label prototypes via cosine similarity."""
    import numpy as np

    mat = _load_prototypes()
    v = np.array(vector, dtype=np.float32)
    # Both sides are L2-normalized by the embedder, so dot = cosine.
    sims = mat @ v
    ranked = sorted(
        [(float(s), _PROTOTYPE_TAGS[i]) for i, s in enumerate(sims)],
        reverse=True,
    )
    return [tag for s, tag in ranked[:top_k] if s >= threshold]


# ── 4. LLM providers (opt-in) ──────────────────────────────────
# Provider configs: default model + API key env var + base URL.
# Ollama and vLLM use OpenAI-compatible API with custom base_url.
_PROVIDER_DEFAULTS: dict[str, dict] = {
    "anthropic": {"model": "claude-haiku-4-5", "key_env": "ANTHROPIC_API_KEY"},
    "openai":    {"model": "gpt-4o-mini",      "key_env": "OPENAI_API_KEY"},
    "gemini":    {"model": "gemini-2.0-flash",  "key_env": "GOOGLE_API_KEY", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/"},
    "ollama":    {"model": "llama3.2",          "key_env": None, "base_url": "http://localhost:11434/v1"},
    "vllm":      {"model": "default",           "key_env": None, "base_url": "http://localhost:8000/v1"},
    "local":     {"model": "qwen3.5:4b",        "key_env": None},
}


def _get_llm_provider() -> str:
    from .config_schema import resolve
    return str(resolve("tagger.llm_provider")[0]).lower()


def _get_llm_model() -> str:
    from .config_schema import resolve
    val, source = resolve("tagger.llm_model")
    if source != "default" and val:
        return str(val)
    # If user didn't override model, use provider-specific default
    provider = _get_llm_provider()
    defaults = _PROVIDER_DEFAULTS.get(provider, _PROVIDER_DEFAULTS["anthropic"])
    return defaults["model"]


# Reasoning-content fields emitted by OpenAI-compat servers that parse
# thinking-model output server-side (vLLM --reasoning-parser, Ollama think=true,
# DeepSeek API, OpenRouter). When any of these is populated on the response
# message, `content` is already free of <think> tokens.
_REASONING_FIELDS: tuple[str, ...] = ("reasoning_content", "reasoning", "thinking")

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
_THINK_OPEN_RE = re.compile(r"<think>.*", re.DOTALL)


def _strip_think(text: str) -> str:
    """Remove <think>…</think> blocks + any unterminated opening tag.

    Fallback for servers that do not split reasoning from content. Called
    defensively even after _extract_openai_content — no-op on already-clean
    text. Safe to call on empty/None-coerced strings.
    """
    if not text:
        return ""
    text = _THINK_BLOCK_RE.sub("", text)
    text = _THINK_OPEN_RE.sub("", text)
    return text.strip()


def _extract_openai_content(resp: Any) -> str:
    """Pull final content from an OpenAI-compat ChatCompletion response.

    Handles server-side reasoning parsers (vLLM, Ollama think=true,
    DeepSeek, OpenRouter) which expose the thinking trace in a separate
    `reasoning_content` / `reasoning` / `thinking` field and leave `content`
    clean. Falls back to regex strip when no reasoning field is present.

    Stable across SDK shapes: tries pydantic v2 model_dump, then v1 dict(),
    then attribute access. Returns "" on any structural anomaly.
    """
    try:
        choices = getattr(resp, "choices", None)
        if not choices:
            return ""
        msg = choices[0].message

        # Serialize to plain dict so extra fields (vLLM adds these outside the
        # typed schema) are visible. model_dump is pydantic v2; dict() is v1.
        as_dict: dict = {}
        if hasattr(msg, "model_dump"):
            try:
                as_dict = msg.model_dump() or {}
            except Exception:
                as_dict = {}
        if not as_dict and hasattr(msg, "dict"):
            try:
                as_dict = msg.dict() or {}
            except Exception:
                as_dict = {}

        content = as_dict.get("content")
        if content is None:
            content = getattr(msg, "content", None)
        content = content or ""

        # If any reasoning field is populated, server already split — trust content.
        server_parsed = any(
            (as_dict.get(f) or "").strip() for f in _REASONING_FIELDS
        )
        if server_parsed:
            return content

        # No server-side split: strip inline <think> defensively.
        return _strip_think(content)
    except Exception:
        return ""


def _sanitize_tags(text: str) -> list[str]:
    """Parse comma-separated LLM response into sanitized tag list."""
    # Defensive strip — no-op if upstream already removed reasoning.
    text = _strip_think(text)
    tags = [t.strip().lower() for t in text.split(",") if t.strip()]
    tags = [re.sub(r"[^a-z0-9\-]+", "-", t).strip("-") for t in tags]
    # Min 2 chars, max 32, must contain at least one letter (reject "1", "2", pure numbers)
    tags = [t for t in tags if 2 <= len(t) <= 32 and re.search(r"[a-z]", t)]
    return tags[:4]


# ── 4b. Local LLM tagger (llama-cpp, shared local helper) ─────────────

_tagger_llm: Any = None
_tagger_llm_lock = threading.Lock()
from .local_llm import INFERENCE_LOCK as _tagger_inference_lock


def _tagger_cfg(key: str) -> Any:
    from .config_schema import resolve
    return resolve(key)[0]


def _tagger_models_dir() -> Path:
    from . import config as _cfg
    d = _cfg.get_data_dir() / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _resolve_tagger_model_path() -> tuple[Path | None, str | None]:
    """Where the tagger GGUF should live (may not exist yet)."""
    explicit = _tagger_cfg("tagger.local.model_path")
    if explicit:
        return Path(explicit), None
    from . import mlx_runtime
    if mlx_runtime.enabled():
        return mlx_runtime.model_path(*_mlx_tagger_source()), None
    fname = _tagger_cfg("tagger.local.model_file")
    if not fname:
        return None, "tagger.local.model_file is empty"
    return _tagger_models_dir() / fname, None


def _mlx_tagger_source() -> tuple[str, str]:
    from . import mlx_runtime, model_profiles

    repo = _tagger_cfg("tagger.local.model_repo")
    return mlx_runtime.HELPER if repo == model_profiles.HELPER_REPO else (repo, "main")


def _download_tagger_model() -> tuple[Path | None, str | None]:
    """Download tagger GGUF from HuggingFace.  Atomic .part rename."""
    target, err = _resolve_tagger_model_path()
    if err or target is None:
        return None, err
    if target.exists():
        return target, None

    if _tagger_cfg("tagger.local.model_path"):
        return None, f"tagger model_path does not exist: {target}"
    try:
        from . import mlx_runtime
        if mlx_runtime.enabled():
            return mlx_runtime.snapshot(*_mlx_tagger_source(), target), None
        from .local_llm import download
        return download(_tagger_cfg("tagger.local.model_repo"), _tagger_cfg("tagger.local.model_file"), target), None
    except Exception as exc:
        return None, f"tagger model download failed: {exc}"


def _load_tagger_model() -> tuple[Any, str | None]:
    """Lazy-load local tagger model.  Thread-safe singleton."""
    global _tagger_llm
    if _tagger_llm is not None:
        return _tagger_llm, None

    from . import mlx_runtime
    try:
        if mlx_runtime.enabled():
            mlx_runtime.check()
        else:
            import llama_cpp
            from . import _llama_compat
            _llama_compat.apply()
    except (ImportError, OSError, RuntimeError) as error:
        return None, f"The local model runtime does not load ({error}). Run: imprint bootstrap --non-interactive"

    with _tagger_llm_lock:
        if _tagger_llm is not None:
            return _tagger_llm, None

        path, err = _resolve_tagger_model_path()
        if err or path is None:
            return None, err or "could not resolve tagger model path"
        if not path.exists():
            path, err = _download_tagger_model()
            if err or path is None:
                return None, err or "download failed"

        n_ctx = int(_tagger_cfg("tagger.local.n_ctx"))
        n_gpu = int(_tagger_cfg("tagger.local.n_gpu_layers"))

        try:
            from .local_llm import load
            from . import model_profiles as profiles
            pin = None if mlx_runtime.enabled() or _tagger_cfg("tagger.local.model_path") else profiles.pinned(
                _tagger_cfg("tagger.local.model_repo"), _tagger_cfg("tagger.local.model_file"))
            _tagger_llm = load(path, n_ctx, n_gpu, expected_sha256=pin[1] if pin else None)
        except Exception as e:
            return None, f"tagger model load failed: {e}"

    return _tagger_llm, None


# ── 5. Unified LLM classification (type + domains + topics) ───

_LLM_CLASSIFY_PROMPT = (
    "Classify this code/text chunk. Return a JSON object with exactly these keys:\n"
    '- "type": one string — the memory/content type\n'
    '- "domains": 1-5 short domain tags for the technical area\n'
    '- "topics": 1-4 short topic tags for search indexing\n'
    '- "lang": one string — the primary language of the content\n'
    '- "layer": one string — the architectural layer\n'
    '- "kind": one string — the content kind\n'
    "\n"
    "Existing taxonomy (prefer these, but propose new values if none fit):\n"
    "  Types: {types}\n"
    "  Domains: {domains}\n"
    "  Langs (code): python, typescript, javascript, go, rust, java, kotlin, swift, ruby, php, csharp, cpp, c, sql, graphql, protobuf, shell, markdown, yaml, toml, json, html, css\n"
    "  Langs (natural, for prose/docs/conversation): english, romanian, german, spanish, french, italian, portuguese, dutch, polish, russian, ukrainian, chinese, japanese, korean, arabic, hebrew, turkish, hindi\n"
    "  Layers: api, ui, tests, infra, config, migrations, docs, scripts, cli, session\n"
    "  Kinds: source, test, migration, readme, types, module, document, web, qa, auto-extract\n"
    "\n"
    "Rules:\n"
    "- type: use decision for an explicitly adopted choice and its rationale; preference for personal tastes without an adopted choice; bug for a defect/root cause; pattern for a reusable technique; finding for an observation.\n"
    "- All values lowercase, short noun-phrases (e.g. 'auth', 'redis-cache')\n"
    "- Never return numbers, single characters, or content copied verbatim\n"
    "- lang/layer/kind must each be a single token from the taxonomy when possible\n"
    "- lang: for code chunks use a programming language (python, go, …). For prose, documentation, conversation, or comment-only chunks use the natural language the text is written in (english, romanian, german, …). Never pick a programming language when the chunk is not code; if you are unsure of the natural language, use 'english'.\n"
    "- Return ONLY the JSON object, no explanation\n"
    # Indented JSON took about 76 tokens a reply, one line about 36: generating
    # the reply was most of a memory's time on a GPU (ADR 0163).
    "- Write the JSON on one line: no line breaks, no indentation\n\n"
)

# The registry gains labels with almost every classification. The most used
# ones are what steer the model toward reuse; listing all of them (1,955
# domains on one device, 30,000 characters) overflowed the local model's
# context, and every classification after the first failed.
_PROMPT_TYPES = 30
_PROMPT_DOMAINS = 80


class ClassificationFailed(RuntimeError):
    """The model gave no usable classification. The caller keeps its
    deterministic tags and does not mark the memory LLM-tagged."""


_CLASSIFY_FALLBACK = {
    "type": "finding", "domains": [], "topics": [],
    "lang": "", "layer": "", "kind": "",
}


# What asks an OpenAI-compatible server's thinking model to answer without
# thinking first (ADR 0166). vLLM, llama.cpp's server and SGLang pass
# chat_template_kwargs to the template; Ollama's /v1 endpoint reads
# reasoning_effort. Hosted APIs refuse fields they do not know, so they get
# none: their default tagging models do not think, and Anthropic's think
# only when asked.
_NO_THINKING: dict[str, dict] = {
    "vllm": {"chat_template_kwargs": {"enable_thinking": False}},
    "ollama": {"reasoning_effort": "none"},
}
# (provider, address, model) whose server refused the switch above: it is
# not sent to them again in this process.
_thinking_switch_refused: set[tuple[str, str, str]] = set()


def _no_thinking(provider: str, configured_url: str) -> dict | None:
    """The request fields that switch thinking off, or None. The openai
    provider pointed at another address is taken for a local server."""
    if provider == "openai" and configured_url:
        return _NO_THINKING["vllm"]
    return _NO_THINKING.get(provider)


def _call_llm_raw_text(full_input: str) -> str:
    """Call the configured LLM provider and return raw response text.

    The one place the tagger hands text to a model: every provider receives
    the prompt with its secrets redacted, so classifications and stored tags
    are derived from redacted text too (ADR 0060). No provider is asked to
    think (ADR 0166); the local model's template already has thinking off."""
    from .redaction import redact
    full_input = redact(full_input)
    provider = _get_llm_provider()

    if provider == "local":
        llm, err = _load_tagger_model()
        if err or llm is None:
            return ""
        # No grammar: on a GPU it cost more than the inference itself
        # (ADR 0049). The reply is parsed and validated like a remote one.
        from .local_llm import complete
        # Replies are a small JSON object, under 120 tokens; remote providers cap at 200 too.
        return complete(llm, full_input, max_tokens=200)

    if provider == "anthropic":
        key = os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            return ""
        import anthropic
        client = anthropic.Anthropic(api_key=key)
        resp = client.messages.create(
            model=_get_llm_model(),
            max_tokens=200,
            messages=[{"role": "user", "content": full_input}],
        )
        return resp.content[0].text if resp.content else ""

    # OpenAI-compatible (openai, ollama, vllm, gemini)
    defaults = _PROVIDER_DEFAULTS.get(provider, _PROVIDER_DEFAULTS["openai"])
    key_env = defaults.get("key_env")
    api_key = (os.environ.get(key_env) if key_env
               else os.environ.get("IMPRINT_LLM_TAGGER_API_KEY", "no-key-needed"))
    if key_env and not api_key:
        return ""
    from .config_schema import resolve
    configured_url = resolve("tagger.llm_base_url")[0]
    base_url = configured_url if configured_url else defaults.get("base_url")
    import openai
    kwargs: dict = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    client = openai.OpenAI(**kwargs)
    model = _get_llm_model()

    def create(switch: dict | None):
        return client.chat.completions.create(
            model=model,
            max_tokens=200,
            messages=[{"role": "user", "content": full_input}],
            **({"extra_body": switch} if switch else {}),
        )

    switch = _no_thinking(provider, configured_url)
    server = (provider, base_url or "", model)
    if not switch or server in _thinking_switch_refused:
        return _extract_openai_content(create(None))
    try:
        resp = create(switch)
    except openai.BadRequestError:
        # A server that does not know the field. The same request without
        # it raises when the request itself was the problem.
        resp = create(None)
        _thinking_switch_refused.add(server)
    return _extract_openai_content(resp)


def llm_unavailable() -> str | None:
    """Why the configured LLM tagger cannot classify, or None.

    Checks what is known without a classification call: the local model
    loads (downloading the default GGUF the first time, as tagging always
    has), and a provider that needs an API key has one. Without them every
    classification would fall back to an empty "finding", so the background
    tagging job refuses to start instead (ADR 0067). A provider that fails
    on a call still falls back per call.
    """
    provider = _get_llm_provider()
    if provider == "local":
        return _load_tagger_model()[1]
    key_env = _PROVIDER_DEFAULTS.get(provider, _PROVIDER_DEFAULTS["openai"]).get("key_env")
    if key_env and not os.environ.get(key_env):
        return f"{key_env} is not set for tagger.llm_provider {provider}"
    return None


def _parse_llm_classification(text: str) -> dict:
    """Parse structured JSON from LLM response.  Multi-strategy fallback.

    Returns {"type": str, "domains": list[str], "topics": list[str]}.
    """
    if not text or not text.strip():
        return dict(_CLASSIFY_FALLBACK)

    # Defensive strip — no-op if upstream already removed reasoning.
    text = _strip_think(text)
    if not text:
        return dict(_CLASSIFY_FALLBACK)

    # Strategy 1: direct json.loads
    try:
        obj = json.loads(text.strip())
        if isinstance(obj, dict):
            return _validate_classification(obj)
    except (json.JSONDecodeError, ValueError):
        pass

    # Strategy 2: extract {...} block from surrounding text
    m = re.search(r"\{[^{}]*\}", text, re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group())
            if isinstance(obj, dict):
                return _validate_classification(obj)
        except (json.JSONDecodeError, ValueError):
            pass

    # Strategy 3: comma-separated fallback (legacy compat — topics only)
    tags = _sanitize_tags(text)
    return {
        "type": "finding", "domains": [], "topics": tags,
        "lang": "", "layer": "", "kind": "",
    }


def _validate_classification(obj: dict) -> dict:
    """Normalize and sanitize a parsed classification dict."""
    mem_type = str(obj.get("type", "finding")).strip().lower()
    mem_type = re.sub(r"[^a-z0-9\-]+", "-", mem_type).strip("-")
    if not mem_type or len(mem_type) < 2:
        mem_type = "finding"

    raw_domains = obj.get("domains", [])
    if isinstance(raw_domains, str):
        raw_domains = [d.strip() for d in raw_domains.split(",") if d.strip()]
    domains = _sanitize_tags(",".join(raw_domains) if raw_domains else "")
    domains = domains[:5]

    raw_topics = obj.get("topics", [])
    if isinstance(raw_topics, str):
        raw_topics = [t.strip() for t in raw_topics.split(",") if t.strip()]
    topics = _sanitize_tags(",".join(raw_topics) if raw_topics else "")
    topics = topics[:4]

    return {
        "type": mem_type,
        "domains": domains,
        "topics": topics,
        "lang": _clean_token(obj.get("lang")),
        "layer": _clean_token(obj.get("layer")),
        "kind": _clean_token(obj.get("kind")),
    }


def _clean_token(v) -> str:
    """Normalize a single-token taxonomy value (lang/layer/kind).

    Lowercases, strips non-[a-z0-9-] chars, rejects empty or 1-char values.
    """
    if not v:
        return ""
    s = str(v).strip().lower()
    s = re.sub(r"[^a-z0-9\-]+", "-", s).strip("-")
    if len(s) < 2:
        return ""
    return s


def derive_llm_classify(
    content: str,
    max_chars: int = 3000,
    neighbor_context: str = "",
    project_hint: str = "",
    rel_path: str = "",
    workspace: str | None = None,
) -> dict:
    """Unified LLM classification: type + domains + topics in one call.

    Uses the dynamic taxonomy registry to guide the LLM toward existing
    labels while allowing new ones to emerge.

    Returns {"type": str, "domains": list[str], "topics": list[str]}.
    Raises ClassificationFailed (or the provider's error) when there is no usable classification.
    """
    prompt = _classification_prompt(content, max_chars, neighbor_context, project_hint, rel_path, workspace)
    return _classification_result(_call_llm_raw_text(prompt), workspace)


def derive_llm_classify_many(items: list[dict], workspace: str | None = None, slots: int = 1) -> list:
    """``derive_llm_classify(**item)`` for each item with the local model,
    up to ``slots`` of them decoded as one batch (ADR 0165). Returns, in
    order, each classification or the exception that stands for it."""
    from .local_llm import complete_many
    from .redaction import redact
    llm, err = _load_tagger_model()
    if err or llm is None:
        return [ClassificationFailed(err or "the tagger model did not load") for _ in items]
    prompts = [redact(_classification_prompt(workspace=workspace, **item)) for item in items]
    results: list = []
    for reply in complete_many(llm, prompts, max_tokens=200, slots=slots):
        try:
            results.append(reply if isinstance(reply, Exception) else _classification_result(reply, workspace))
        except Exception as error:
            results.append(error)
    return results


def _classification_prompt(content: str, max_chars: int = 3000, neighbor_context: str = "",
                           project_hint: str = "", rel_path: str = "", workspace: str | None = None) -> str:
    """The chunk's project and file, the instructions with the registry's
    most used labels, then the chunk. In this order the model classifies by
    the chunk's content; with the fixed instructions first, so that they
    could be kept evaluated, it leaned on the file path (ADR 0164)."""
    from . import taxonomy

    # Build taxonomy-aware prompt
    type_values = taxonomy.get_all_values("type", workspace)[:_PROMPT_TYPES]
    domain_values = taxonomy.get_all_values("domain", workspace)[:_PROMPT_DOMAINS]
    prompt = _LLM_CLASSIFY_PROMPT.format(
        types=", ".join(type_values) if type_values else "(none yet)",
        domains=", ".join(domain_values) if domain_values else "(none yet)",
    )

    # Add context metadata
    ctx_parts = []
    if project_hint:
        ctx_parts.append(f"Project: {project_hint}")
    if rel_path:
        ctx_parts.append(f"File: {rel_path}")
    if neighbor_context:
        ctx_parts.append(
            f"Surrounding context (for reference only, do NOT tag this):\n"
            f"{neighbor_context[:500]}"
        )
    if ctx_parts:
        prompt = "\n".join(ctx_parts) + "\n\n" + prompt

    return prompt + content[:max_chars]


def _classification_result(raw_text: str, workspace: str | None) -> dict:
    """The validated classification in a reply, recorded in the registry."""
    from . import taxonomy
    # A failed call or an empty or unreadable reply raises: stored as a real
    # classification, it would mark the memory LLM-tagged as an empty "finding",
    # which background tagging and retag then never revisit.
    result = _parse_llm_classification(raw_text)
    if result == _CLASSIFY_FALLBACK:
        raise ClassificationFailed("the model's reply held no classification")
    # A topic the store already holds under another spelling takes that
    # spelling (ADR 0198); the prompt is unchanged (ADRs 0163, 0164).
    from .topics import canonical
    result["topics"] = canonical(result["topics"], workspace)[:4]

    # Record new values in taxonomy registry
    try:
        if result["type"]:
            taxonomy.record_usage("type", [result["type"]], workspace)
        if result["domains"]:
            taxonomy.record_usage("domain", result["domains"], workspace)
        if result["topics"]:
            taxonomy.record_usage("topic", result["topics"], workspace)
    except Exception:
        pass

    return result


# ── Orchestrator ───────────────────────────────────────────────
def build_payload_tags(
    content: str,
    rel_path: str = "",
    *,
    vector: list[float] | None = None,
    zero_shot: bool = True,
    llm: bool | None = None,
    neighbor_context: str = "",
    project_hint: str = "",
    workspace: str | None = None,
    classification: dict | Exception | None = None,
) -> dict:
    """Combine all tag sources into the canonical payload shape.

    When ``llm=True``, uses unified LLM classification that returns type,
    domains, and topics in a single call — replacing keyword domains,
    zero-shot topics, and the separate classifier.py regex.  The LLM-derived
    type is returned as ``_llm_type`` (transient key for callers to consume).

    When ``llm=False``, falls back to keyword domains + zero-shot topics
    (existing behavior, unchanged).

    Provider selection never enables LLM tagging. Explicit llm=False always
    disables it; llm=None follows tagger.llm configuration.

    ``classification`` is the LLM's result for this content when it was
    already asked, in a batch (``derive_llm_classify_many``): the result, or
    the exception that stands for it.
    """
    d = derive_deterministic(rel_path) if rel_path else {"lang": "", "layer": "", "kind": ""}

    # Provider selection never enables an optional LLM automatically.
    # llm=None means "use config"; True/False is an explicit override.
    if llm is None:
        from .config_schema import resolve
        llm = bool(resolve("tagger.llm")[0])

    llm_type = ""

    if llm:
        # Unified LLM classification: type + domains + topics + lang/layer/kind
        try:
            if isinstance(classification, Exception):
                raise classification
            result = classification if classification is not None else derive_llm_classify(
                content,
                neighbor_context=neighbor_context,
                project_hint=project_hint,
                rel_path=rel_path,
                workspace=workspace,
            )
            domain = result["domains"]
            topics = result["topics"]
            llm_type = result["type"]
            # LLM wins for lang/layer/kind when it produced a value —
            # it sees the actual content, while deterministic only sees
            # the path. Exception: for `lang`, a confident coding-language
            # derived from the file extension (e.g. .py → python) is not
            # overwritten by an LLM natural-language guess (e.g. "english"
            # for a long docstring inside the .py file).
            for k in ("lang", "layer", "kind"):
                new_val = result.get(k)
                if not new_val:
                    continue
                if k == "lang" and d.get("lang") not in _PROSE_LANGS:
                    continue
                d[k] = new_val
        except Exception:
            domain = derive_keywords(content)
            topics = []
    else:
        domain = derive_keywords(content)
        topics = []
        if zero_shot and vector is not None:
            try:
                topics.extend(derive_zero_shot(vector))
            except Exception:
                pass

    # Dedup while preserving order
    seen: set[str] = set()
    topics = [t for t in topics if not (t in seen or seen.add(t))]

    return {
        "lang": d["lang"],
        "layer": d["layer"],
        "kind": d["kind"],
        "domain": domain,
        "topics": topics,
        "_llm_type": llm_type,
    }
