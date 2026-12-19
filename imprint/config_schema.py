"""Centralized configuration schema for Imprint.

Single source of truth for all user-facing settings. Each setting has:
- A dot-notation key (e.g. "model.name") used by the CLI
- An env var name (e.g. IMPRINT_MODEL_NAME) for backwards compat
- A typed default value
- A short description

Precedence: env var > config.json > hardcoded default.

Secret settings resolve like any other, but every display surface (CLI,
dashboard API) shows them through ``display_value`` so the stored value is
never echoed back.
"""

from __future__ import annotations

import difflib
import json
import logging
import ntpath
import os
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import page_reading, public_link
from . import tool_formats
from . import model_profiles
from .model_profiles import EMBEDDING_DIM, EMBEDDING_REPO, HELPER_REPO, HELPER_FILE
from .text_files import read_text


@dataclass(frozen=True)
class Choice:
    value: Any
    label: str
    detail: str = ""
    unavailable: str = ""  # why this host cannot use it; empty when it can
    working: bool = False  # it is being made ready: the dashboard asks again until it is


@dataclass(frozen=True)
class Setting:
    key: str         # dot-notation: "model.name"
    env: str         # IMPRINT_MODEL_NAME
    default: Any     # "Xenova/bge-m3"
    type: Callable[[Any], Any]  # str, int, float, bool, or a parser like device_index
    desc: str        # one-line description
    secret: bool = False  # credential: never displayed, only its last 4 characters
    # Known values: a tuple, or a function that reads them from this host.
    choices: tuple[Choice, ...] | Callable[[], tuple[Choice, ...]] = ()
    custom: bool = False  # values outside choices are valid too

    def options(self) -> tuple[Choice, ...]:
        return self.choices() if callable(self.choices) else self.choices


def device_index(raw: Any) -> str:
    """``auto`` or the index of a GPU llama.cpp offloads to."""
    value = str(raw).strip().lower()
    if value != "auto" and not value.isdigit():
        raise ValueError("expected auto or a GPU index")
    return value if value == "auto" else str(int(value))


def fallback_seconds(raw: Any) -> int:
    return _bounded_integer(raw, 5, 600)


def analysis_worker_count(raw: Any) -> int:
    if isinstance(raw, (bool, float)):
        raise ValueError("expected a whole number from 0 to 8")
    count = int(raw)
    if not 0 <= count <= 8:
        raise ValueError("expected a whole number from 0 to 8")
    return count


def idle_seconds(raw: Any) -> int:
    return _bounded_integer(raw, 0, 86400)


def tagging_concurrency(raw: Any) -> int:
    return _bounded_integer(raw, 1, 8)


def _bounded_integer(raw: Any, low: int, high: int) -> int:
    if isinstance(raw, (bool, float)):
        raise ValueError(f"expected a whole number from {low} to {high}")
    try:
        count = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"expected a whole number from {low} to {high}") from None
    if not low <= count <= high:
        raise ValueError(f"expected a whole number from {low} to {high}")
    return count


def research_seconds(raw):
    return _bounded_integer(raw, 10, 3600)


# The Dispatcher's limits (ADR 0220), bounded so a typo cannot start hundreds of sessions.
DISPATCH_LIMITS = {
    'dispatch.concurrency': (0, 8),
    'dispatch.daily_limit': (0, 500),
    'dispatch.session_minutes': (5, 1440),
    'dispatch.failure_limit': (0, 100),
    'dispatch.review_rounds': (1, 20),
    'dispatch.decision_wait_hours': (0, 720),
    'dispatch.unlanded_limit': (0, 100),
    'dispatch.min_free_percent': (0, 50),
    # Mend symptom thresholds (ADR 0299); 0 turns that check off.
    'dispatch.ci_wait_minutes': (1, 1440),
    'dispatch.mend.pass_over_minutes': (0, 24 * 60),
    'dispatch.mend.waiting_minutes': (0, 24 * 60),
    'dispatch.mend.failures_in_a_row': (0, 100),
    'dispatch.mend.not_landed_hours': (0, 720),
    'dispatch.mend.deploy_conflicts': (0, 20),
    'dispatch.mend.deploy_conflict_hours': (0, 720),
    'dispatch.mend.daily_limit': (0, 100),
    'dispatch.mend.base_flake_hours': (0, 720),
    # Percent of an hour's GitHub budget below which optional polling waits (ADR 0326).
    'dispatch.github.floor': (0, 90),
}


def _bounded_float(raw: Any, low: float, high: float) -> float:
    value = float(raw)
    if value < low or value > high:
        raise ValueError(f'must be between {low} and {high}')
    return value


def dispatch_concurrency(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.concurrency'])


def dispatch_daily_limit(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.daily_limit'])


def dispatch_min_free_percent(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.min_free_percent'])


def dispatch_session_minutes(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.session_minutes'])


def dispatch_failure_limit(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.failure_limit'])


def dispatch_review_rounds(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.review_rounds'])


def dispatch_decision_wait_hours(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.decision_wait_hours'])


def dispatch_unlanded_limit(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.unlanded_limit'])


def dispatch_ci_wait_minutes(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.ci_wait_minutes'])


def dispatch_mend_pass_over_minutes(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.mend.pass_over_minutes'])


def dispatch_mend_failures_in_a_row(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.mend.failures_in_a_row'])


def dispatch_mend_not_landed_hours(raw: Any) -> float:
    value = float(raw)
    low, high = DISPATCH_LIMITS['dispatch.mend.not_landed_hours']
    if value < low or value > high:
        raise ValueError(f'must be between {low} and {high}')
    return value


def dispatch_mend_deploy_conflicts(raw: Any) -> int:
    return _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.mend.deploy_conflicts'])


def dispatch_mend_deploy_conflict_hours(raw: Any) -> float:
    value = float(raw)
    low, high = DISPATCH_LIMITS['dispatch.mend.deploy_conflict_hours']
    if value < low or value > high:
        raise ValueError(f'must be between {low} and {high}')
    return value


def hosted_max(raw: Any) -> int:
    """Hosted agent sessions at once on this device (ADR 0278): 0 starts none."""
    return _bounded_integer(raw, 0, 16)


def research_tokens(raw):
    return _bounded_integer(raw, 1024, 2_000_000)


def research_patience(raw):
    return _bounded_integer(raw, 2, 20)


def document_megabytes(raw):
    return _bounded_integer(raw, 1, 4096)


def missing_days(raw):
    return _bounded_integer(raw, 0, 36500)


def port(raw):
    return _bounded_integer(raw, 1, 65535)


def thumbnail_browser(raw):
    """``auto``, ``off`` or the path of a Chromium browser (ADR 0409)."""
    value = str(raw).strip()
    if value.lower() in ("", "auto", "off"):
        return value.lower() or "auto"
    return value


_SHARE_TOKEN_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
                               r"|\[[0-9a-f:.]{2,45}\])(?::[0-9]{1,5})?")
_SHARE_TOKEN = re.compile(r"[A-Za-z0-9_-]{32,512}")


def share_token(raw):
    """Empty, or a relay operator's share token as ``<relay host>/<token>``:
    the host the person's devices pair with the relay by, with its port if
    it has one, then 32 to 512 base64url characters (ADR 0413). Devices send
    the token to that relay alone. A ws(s):// or http(s):// prefix is
    dropped. The message never repeats the value: it is a secret."""
    value = re.sub(r"^(?:wss?|https?)://", "", str(raw).strip(), flags=re.IGNORECASE)
    if not value:
        return ""
    host, _, token = value.rpartition("/")
    host = host.lower()
    if not _SHARE_TOKEN_HOST.fullmatch(host) or not _SHARE_TOKEN.fullmatch(token):
        raise ValueError("a share token is <relay host>/<token>, as the relay's operator gave it: the host your "
                         "devices pair with the relay by, then 32 to 512 letters, digits, - and _")
    return f"{host}/{token}"


# What a display name leaves out: control characters and the marks that
# reorder how text reads, as a visitor's name in imprint/artifacts/comments.py.
_NAME_HIDDEN = re.compile("[\x00-\x1f\x7f-\x9f\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]")
PRESENTER_NAME_CHARS = 60


def presenter_name(raw):
    """Empty, or the name a Presentation shows its visitors (ADR 0418): one
    line of at most 60 characters, whitespace collapsed."""
    value = " ".join(_NAME_HIDDEN.sub(" ", str(raw)).split())
    if len(value) > PRESENTER_NAME_CHARS:
        raise ValueError(f"a presenter's name is at most {PRESENTER_NAME_CHARS} characters")
    return value


def embedding_dimensions(raw):
    return _bounded_integer(raw, 1, 65536)  # Qdrant's largest vector


def chunk_target(raw):
    return _bounded_integer(raw, 200, 1_000_000)


def chunk_limit(raw):
    # Room for a chunk's context line: below it every chunk was one character
    # and an ingest never ended (docs/evaluation/reliability.md).
    return _bounded_integer(raw, 1000, 1_000_000)


def chunk_overlap(raw):
    return _bounded_integer(raw, 0, 1_000_000)


def _gpus():
    """The GPUs llama.cpp can offload to; none when the binding cannot load."""
    try:
        from . import llama_runtime
        return llama_runtime.gpus()
    except Exception:
        return []


def _gpu_devices() -> tuple[Choice, ...]:
    from . import mlx_runtime
    if mlx_runtime.enabled():
        return (Choice("auto", "Apple Silicon", "MLX selects the integrated GPU"),)
    return (Choice("auto", "Auto", "The discrete GPU with the most memory"),
            *(Choice(str(gpu.index), f"{gpu.index}: {gpu.name}",
                     f"{gpu.memory_mb / 1024:.0f} GB" + (", integrated" if gpu.integrated else ""))
              for gpu in _gpus()))


def _embedding_devices() -> tuple[Choice, ...]:
    """What each ``model.device`` value does on this device (ADR 0086), with
    the saved ``model.gpu_device``, as the GPU device field shows it; the
    running server's own copy is read once, at start."""
    from . import llama_runtime, mlx_runtime
    if mlx_runtime.enabled():
        try:
            available_on_mlx = mlx_runtime.check()
        except (ImportError, OSError, RuntimeError):
            available_on_mlx = False
        return (Choice("auto", "Auto", "Apple Silicon GPU" if available_on_mlx else "CPU"),
                Choice("cpu", "CPU"),
                Choice("gpu", "GPU", "Apple Silicon GPU" if available_on_mlx else "",
                       "" if available_on_mlx else "MLX Metal is unavailable"))
    available = _gpus()
    setting = str(resolve("model.gpu_device")[0])
    gpu = llama_runtime.choose(setting, available)
    why = llama_runtime.why_cpu(setting, available,
                                "the cpu install profile installed llama.cpp's CPU build (istaryo profile set auto)")
    here = gpu.name if gpu else "CPU here: " + why
    return (Choice("auto", "Auto", here),
            Choice("cpu", "CPU"),
            Choice("gpu", "GPU", here if gpu else "", "" if gpu else why))


def _workspaces() -> tuple[Choice, ...]:
    """This device's workspaces, after following the active one (ADR 0072)."""
    from . import config
    return (Choice("", "Active workspace", "Follow the workspace the CLI and dashboard select"),
            *(Choice(name, name) for name in config.get_known_workspaces()))


def _inbox_workspaces() -> tuple[Choice, ...]:
    from . import config
    return (Choice('', 'Off', 'Skip client conversations without directory evidence'),
            *(Choice(name, name) for name in config.get_known_workspaces()))


def _tool_state(tool: str) -> Callable[[], tuple[Choice, ...]]:
    """Off and On (ADR 0121). The dashboard disables an unavailable choice
    that is not the current value, so On is unavailable only where the tool
    has no build; once on, it says why the tool is not in use yet."""
    def options() -> tuple[Choice, ...]:
        from . import optional_tools
        reason = optional_tools.unsupported(tool)
        if reason:
            on = Choice(True, "On", unavailable=f"{reason}; the native extractors are used instead.")
        elif optional_tools.enabled(tool):
            on = Choice(True, "On", unavailable=optional_tools.status(tool))
        else:
            on = Choice(True, "On", f"Installs {tool} when turned on")
        return Choice(False, "Off"), on
    return options


def _speech_models(key: str, *others: Choice, until: str) -> Callable[[], tuple[Choice, ...]]:
    """The other models, then Eek Whisper, which choosing downloads (ADR 0472).
    Once chosen it says how far the download is or why it failed, and
    ``until`` says what happens meanwhile."""
    def options() -> tuple[Choice, ...]:
        from . import dictation
        reason, working = dictation.status() if resolve(key)[0] == dictation.BACKEND else ("", False)
        files = "on this device" if dictation.installed() else "downloads 787 MiB when chosen · needs Hugging Face access"
        return *others, Choice(dictation.BACKEND, "Eek Whisper Turbo (trial)", f"Romanian and English · {files}",
                               f"{reason} {until}" if reason else "", working)
    return options


AUTO = (Choice("auto", "Auto"),)
PROVIDER_DEFAULT = (Choice("", "Provider default"),)
TOOL_FORMATS = (Choice("auto", "Auto", "Detected from the model's chat template"),
                *(Choice(f.name, f.label, f.detail) for f in tool_formats.FORMATS.values()),
                Choice("none", "None", "Chat without tools"))
PROVIDERS = (Choice("local", "Local", "Bundled llama.cpp model"), Choice("anthropic", "Anthropic"),
             Choice("openai", "OpenAI"), Choice("gemini", "Gemini"), Choice("ollama", "Ollama"),
             Choice("vllm", "vLLM"))
# What Chat, Echo and session recaps can use besides: a connection of the person's own (connections.py).
WITH_CONNECTIONS = (*PROVIDERS, Choice("connection", "Model connection", "One you added, with its own address and key"))


def _connection_choices() -> tuple[Choice, ...]:
    from . import connections
    try:
        return (Choice("", "None"), *(Choice(found.id, found.name, f"{found.model} at {found.host}") for found in connections.every()))
    except ValueError as error:
        _report(str(error))
        return (Choice("", "None"),)
# chat.local_model's named choices (ADR 0153); anything else is a custom GGUF.
CHAT_MODEL_DEFAULT = "default"
CHAT_MODEL_MOE = "qwen3.5-35b-a3b"
_HF_FILE_URL = re.compile(r"https?://(?:www\.)?(?:huggingface\.co|hf\.co)/([^/\s]+/[^/\s]+)/(?:resolve|blob)/[^/\s]+/(\S+)")


def local_chat_model(raw: Any) -> str:
    """A named chat model, or a custom GGUF: a local path, ``owner/repo/file.gguf``
    or a Hugging Face file URL (stored as ``owner/repo/file.gguf``)."""
    value = str(raw).strip()
    if value in (CHAT_MODEL_DEFAULT, CHAT_MODEL_MOE):
        return value
    from . import mlx_runtime
    if mlx_runtime.enabled() and not value.lower().endswith(".gguf"):
        if os.path.isabs(value) or re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", value):
            return value
        raise ValueError("expected default, qwen3.5-35b-a3b, an absolute MLX model directory or owner/repo")
    if match := _HF_FILE_URL.fullmatch(value.split("?", 1)[0]):
        value = f"{match[1]}/{match[2]}"
    if not value.lower().endswith(".gguf"):
        raise ValueError("expected default, qwen3.5-35b-a3b, a .gguf file path, "
                         "<owner>/<repo>/<file>.gguf or a Hugging Face file URL")
    # A POSIX or Windows path, rooted or with a drive; Python 3.13's ntpath
    # no longer counts "/models/x.gguf" as absolute on Windows.
    if os.path.isabs(value) or ntpath.isabs(value) or value.startswith(("/", "\\")):
        return value
    parts = value.split("/")
    if len(parts) < 3 or not all(parts) or ".." in parts:
        raise ValueError("a Hugging Face model is <owner>/<repo>/<file>.gguf")
    return value


def total_memory() -> int | None:
    """This computer's physical memory in bytes, None when it cannot be read."""
    try:
        if sys.platform == "win32":
            import ctypes

            class _Status(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = _Status(dwLength=ctypes.sizeof(_Status))
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return int(status.ullTotalPhys)
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (AttributeError, OSError, ValueError):
        return None


def _chat_models() -> tuple[Choice, ...]:
    memory = total_memory()
    short = memory is not None and memory < model_profiles.CHAT_MOE_MIN_MEMORY
    size = f"{model_profiles.CHAT_MOE_BYTES / 1e9:.0f} GB"
    return (
        Choice(CHAT_MODEL_DEFAULT, "Qwen3.5 4B (default)",
               "Fast on any machine · about 2.7 GB · chat.model_repo / chat.model_file / chat.model_path"),
        Choice(CHAT_MODEL_MOE, "Qwen3.5 35B-A3B (MoE)",
               f"Better answers, about as fast per token · {size} download · needs 32 GB of memory",
               unavailable=(f"Needs 32 GB of memory; this computer has {memory / 1024 ** 3:.0f} GB" if short else "")),
    )


GPU_LAYERS = (Choice(-1, "All layers"), Choice(0, "None", "CPU only"))


def mcp_tool_profile(raw: Any) -> str:
    value = str(raw).strip().lower()
    if value not in ('core', 'full'):
        raise ValueError('expected one of core, full')
    return value


SETTINGS: list[Setting] = [
    # ── Embedding model ───────────────────────────────────────
    Setting("model.name",       "IMPRINT_MODEL_NAME",       EMBEDDING_REPO,  str,   "HuggingFace embedding model repo"),
    Setting("model.revision",   "IMPRINT_MODEL_REVISION",   "auto",           str,   "HF revision (auto = pinned default export, main for custom repos)", choices=AUTO, custom=True),
    Setting("model.file",       "IMPRINT_MODEL_FILE",       "auto",           str,   "GGUF file on Windows or Linux (Apple Silicon uses auto)", choices=AUTO, custom=True),
    Setting("model.device",     "IMPRINT_DEVICE",           "auto",           str,   "Compute device: auto / cpu / gpu (any GPU llama.cpp can use: Vulkan on Windows and Linux, Metal on macOS)",
            choices=_embedding_devices),
    Setting("model.dim",        "IMPRINT_EMBEDDING_DIM",    EMBEDDING_DIM,    embedding_dimensions, "Embedding vector dimension, 1 to 65536 (known model defaults inferred unless overridden)"),
    Setting("model.seq_length", "IMPRINT_MAX_SEQ_LENGTH",   2048,             int,   "Token cap per embed call"),
    Setting("model.threads",    "IMPRINT_ONNX_THREADS",     0,                int,   "CPU threads for local models (0 = half the logical CPUs)",
            choices=(Choice(0, "Auto", "Half the logical CPUs"),), custom=True),
    Setting("model.gpu_device", "IMPRINT_GPU_DEVICE",       "auto",           device_index, "GPU that runs local models (auto = the discrete GPU with the most memory)",
            choices=_gpu_devices, custom=True),
    Setting("model.batch_size", "IMPRINT_BATCH_SIZE",       0,                int,   "Embedding batch size (0 = auto: 8 on a GPU, 1 on the CPU)",
            choices=(Choice(0, "Auto", "8 on a GPU, 1 on the CPU"),), custom=True),
    Setting("model.idle_seconds", "IMPRINT_MODEL_IDLE_SECONDS", 120,          idle_seconds, "Seconds without embedding after which a process frees the embedding model, 0 to 86400 (0 = never)",
            choices=(Choice(120, "2 minutes"), Choice(600, "10 minutes"), Choice(0, "Never", "Keep it loaded")), custom=True),
    Setting("model.pooling",    "IMPRINT_POOLING",          "auto",           str,   "Pooling strategy: auto / cls / mean / last",
            choices=(Choice("auto", "Auto", "By model family, else the model's own"), Choice("cls", "CLS token"),
                     Choice("mean", "Mean"), Choice("last", "Last token"))),
    Setting("model.query_instruction", "IMPRINT_QUERY_INSTRUCTION", "auto", str, "Query instruction (auto = model-specific; Qwen wraps Instruct/Query)",
            choices=AUTO, custom=True),

    # ── Hugging Face Hub ──────────────────────────────────────
    # The env var is the standard one, so an exported HF_TOKEN overrides the
    # stored token. Unset in both, downloads fall back to `hf auth login`.
    Setting("huggingface.token", "HF_TOKEN",                "",               str,   "Hugging Face access token for model downloads", secret=True),

    # ── Qdrant ────────────────────────────────────────────────
    Setting("qdrant.host",      "IMPRINT_QDRANT_HOST",      "127.0.0.1",      str,   "Qdrant host (auto-spawn requires loopback)"),
    Setting("qdrant.port",      "IMPRINT_QDRANT_PORT",      6333,             port,  "Qdrant HTTP port (1 to 65535)"),
    Setting("qdrant.grpc_port", "IMPRINT_QDRANT_GRPC_PORT", 6334,             port,  "Qdrant gRPC port (1 to 65535)"),
    Setting("qdrant.version",   "IMPRINT_QDRANT_VERSION",   "v1.17.1",        str,   "Pinned Qdrant release for auto-download"),
    Setting("qdrant.no_spawn",  "IMPRINT_QDRANT_NO_SPAWN",  False,            bool,  "Skip auto-spawn (BYO server)"),

    # ── Artifacts (ADR 0407) ──────────────────────────────────
    Setting("artifacts.port",   "IMPRINT_ARTIFACTS_PORT",   8421,             port,
            "Loopback port of the Artifact origin, which serves Artifacts' files sandboxed (1 to 65535)"),
    Setting("artifacts.thumbnail_browser", "IMPRINT_ARTIFACTS_THUMBNAIL_BROWSER", "auto", thumbnail_browser,
            "Browser that renders Artifact thumbnails headless: auto finds Chrome or Edge, off leaves them to "
            "the desktop app, or the path of a Chromium browser (ADR 0409)",
            choices=(Choice("auto", "Auto", "Chrome or Edge, if installed"),
                     Choice("off", "Off", "Only the desktop app renders thumbnails, while it runs")), custom=True),

    # ── Public links (ADR 0413) ───────────────────────────────
    Setting("share.viewer_mode", "IMPRINT_SHARE_VIEWER_MODE", "external", str,
            "Who delivers the viewer that can read Public link keys",
            choices=(Choice("external", "Independent viewer"), Choice("embedded", "Trust the relay with viewer code"))),
    Setting("share.viewer_host", "IMPRINT_SHARE_VIEWER_HOST", public_link.OFFICIAL, public_link.authority,
            "Independent viewer DNS suffix and optional port. Its operator can read link keys."),
    Setting("share.token",      "IMPRINT_SHARE_TOKEN",      "",               share_token,
            "Share token from your relay's operator, as <relay host>/<token>, which lets this device answer for "
            "Public links through that relay",
            secret=True),
    Setting("share.presenter_name", "IMPRINT_SHARE_PRESENTER_NAME", "", presenter_name,
            "Your name as visitors of a Public link see it while you present it, beside your pointer (ADR 0418)"),

    # ── Chunker ───────────────────────────────────────────────
    Setting("chunker.overlap",             "IMPRINT_CHUNK_OVERLAP",        400,   chunk_overlap, "Sliding overlap chars between chunks (0 to 1,000,000)"),
    Setting("chunker.size_code",           "IMPRINT_CHUNK_SIZE_CODE",      4000,  chunk_target,  "Soft target chunk size for code (200 to 1,000,000)"),
    Setting("chunker.size_prose",          "IMPRINT_CHUNK_SIZE_PROSE",     6000,  chunk_target,  "Soft target chunk size for prose (200 to 1,000,000)"),
    Setting("chunker.hard_max",            "IMPRINT_CHUNK_HARD_MAX",       8000,  chunk_limit,   "Absolute max chunk size (1,000 to 1,000,000)"),

    # ── Tagger ────────────────────────────────────────────────
    Setting("tagger.zero_shot",    "IMPRINT_ZERO_SHOT_TAGS",        True,        bool, "Enable zero-shot topic tagging"),
    Setting("tagger.llm",          "IMPRINT_LLM_TAGS",              False,       bool, "Enable LLM topic tagging (replaces zero-shot)"),
    Setting("tagger.peer",         "IMPRINT_PEER_TAGS",             True,        bool, "With LLM tagging off here, leave it to a paired device that runs it: new memories wait for its tags"),
    Setting("tagger.llm_provider", "IMPRINT_LLM_TAGGER_PROVIDER",   "local",     str,  "LLM provider: local / anthropic / openai / ollama / vllm / gemini", choices=PROVIDERS),
    Setting("tagger.llm_model",    "IMPRINT_LLM_TAGGER_MODEL",      "",          str,  "Server model override (default per provider); local uses GGUF settings",
            choices=PROVIDER_DEFAULT, custom=True),
    Setting("tagger.llm_base_url", "IMPRINT_LLM_TAGGER_BASE_URL",   "",          str,  "LLM tagger API base URL override"),
    Setting("tagger.llm_concurrency", "IMPRINT_LLM_TAGGER_CONCURRENCY", 1, tagging_concurrency,
            "Memories classified at once (1–8): parallel requests to a server provider, one batch on the local model",
            choices=tuple(Choice(n, str(n)) for n in range(1, 9))),

    # ── Tagger local model (llama-cpp) ───────────────────────
    Setting("tagger.local.model_repo",   "IMPRINT_TAGGER_MODEL_REPO",       HELPER_REPO,                    str,  "HF repo for local tagger GGUF"),
    Setting("tagger.local.model_file",   "IMPRINT_TAGGER_MODEL_FILE",       HELPER_FILE,                    str,  "GGUF filename within repo"),
    Setting("tagger.local.model_path",   "IMPRINT_TAGGER_MODEL_PATH",       "",                              str,  "Absolute path to GGUF or, on Apple Silicon, an MLX model directory (overrides repo/file)"),
    Setting("tagger.local.n_ctx",        "IMPRINT_TAGGER_N_CTX",            8192,                            int,  "Tagger model context window tokens"),
    Setting("tagger.local.n_gpu_layers", "IMPRINT_TAGGER_N_GPU_LAYERS",     -1,                              int,  "GPU layers to offload (-1 = all)", choices=GPU_LAYERS, custom=True),

    # ── Redaction (ADR 0060) ──────────────────────────────────
    # Rules for known credential formats always run; this adds a model.
    Setting("redact.privacy_filter", "IMPRINT_REDACT_PRIVACY_FILTER", False, bool,
            "Also redact secrets and account numbers OpenAI Privacy Filter finds (CPU, or a GPU that passes its check; ~945 MB download on first use)"),

    # ── Ingest (docs + urls) ──────────────────────────────────
    Setting("ingest.max_file_bytes",    "IMPRINT_INGEST_MAX_FILE_BYTES",    2_000_000,    int,  "Per-file byte cap for source text indexing"),
    Setting("ingest.doc_formats",       "IMPRINT_INGEST_DOC_FORMATS",       "pdf,docx,pptx,xlsx,csv,epub,rtf,html,eml,json", str,  "Comma-separated doc formats enabled for file walker"),
    Setting("ingest.data_files",        "IMPRINT_INGEST_DATA_FILES",        "whole",     str,  "Large data files and fixtures: whole (a few chunks found by a digest, restorable) or records (a chunk per record)",
            choices=(Choice("whole", "Kept whole", "A few chunks found by a digest; the file restores exactly"),
                     Choice("records", "Record by record", "A chunk per record, as before ADR 0195"))),
    Setting("ingest.data_file_min_kb",  "IMPRINT_INGEST_DATA_FILE_MIN_KB",  64,          int,  "A JSON/CSV/TSV/XLSX file larger than this (KiB) is kept whole; in fixture, output, training or locale folders above 16 KiB"),
    Setting("ingest.keep_missing_days", "IMPRINT_INGEST_KEEP_MISSING_DAYS", 365,         missing_days, "Days (0–36500) the snapshot of a file gone from disk is kept for istaryo restore after refresh drops its chunks; 0 drops it with them"),
    Setting("ingest.ocr_enabled",       "IMPRINT_INGEST_OCR",               True,       bool, "Local OCR for scanned PDFs + images (installed with runtime)"),
    Setting("ingest.ocr_lang",          "IMPRINT_INGEST_OCR_LANG",          "eng",       str,  "OCR language: eng/auto uses bundled models; other codes need Tesseract"),
    Setting("ingest.max_doc_size_mb",   "IMPRINT_INGEST_MAX_DOC_MB",        25,          document_megabytes, "Largest document (MiB, 1–4096) read for extraction, local or downloaded; larger ones fail and keep prior chunks"),
    Setting("ingest.url_timeout_sec",   "IMPRINT_INGEST_URL_TIMEOUT",       30,          int,  "HTTP connect timeout for URL fetch (seconds)"),
    Setting("ingest.url_read_timeout_sec","IMPRINT_INGEST_URL_READ_TIMEOUT", 300,         int,  "Per-chunk read timeout for URL fetch (seconds) — increase for very large files"),
    Setting("ingest.url_user_agent",    "IMPRINT_INGEST_URL_USER_AGENT",    "imprint/1.0", str, "HTTP User-Agent header for URL fetch"),
    Setting("ingest.url_respect_robots","IMPRINT_INGEST_URL_RESPECT_ROBOTS", True,       bool, "Check robots.txt before fetching URLs; an unreachable or failing robots.txt refuses the site"),
    Setting("ingest.use_kreuzberg",    "IMPRINT_INGEST_USE_KREUZBERG",    False, bool, "Use kreuzberg (ELv2) for doc extraction — replaces PDF/DOCX/image extractors, adds archives; installed when on",
            choices=_tool_state("kreuzberg")),
    Setting("ingest.use_obscura",      "IMPRINT_INGEST_USE_OBSCURA",      False, bool, "Use obscura headless browser for HTML URL fetch (JS rendering); installed when on",
            choices=_tool_state("obscura")),
    Setting("ingest.url_follow",       "IMPRINT_INGEST_URL_FOLLOW",       False, bool, "Follow same-domain links found on ingested pages"),
    Setting("ingest.url_follow_depth", "IMPRINT_INGEST_URL_FOLLOW_DEPTH", 1,     int,  "Max link-follow depth (1 = links on seed pages only)"),
    Setting("ingest.url_follow_max",   "IMPRINT_INGEST_URL_FOLLOW_MAX",   20,    int,  "Max discovered URLs to queue per ingest run"),

    # Audio files use the ordinary ingestion queue; models load only on use.
    Setting("associations.enabled", "IMPRINT_ASSOCIATIONS_ENABLED", True, bool, "Suggest project links after source ingestion; existing manual links remain active"),
    Setting("associations.auto_accept_paths", "IMPRINT_ASSOCIATIONS_AUTO_PATHS", False, bool, "Automatically accept exact registered project-path matches; names and model results always need review"),
    Setting("associations.unassigned_workspace", "IMPRINT_CONVERSATION_INBOX_WORKSPACE", "", str, "Explicit inbox workspace for client conversations without directory evidence; never overrides conflicting directories", choices=_inbox_workspaces),
    Setting("audio.enabled", "IMPRINT_AUDIO_ENABLED", True, bool, "Transcribe audio files during ingestion; the selected multilingual model downloads on first use"),
    Setting("audio.model", "IMPRINT_AUDIO_MODEL", "large-v3", str, "Multilingual transcription model; all run locally on CPU (ADR 0178)",
            choices=_speech_models("audio.model",
                Choice("large-v3", "Large v3", "Most accurate · about twice as slow as Turbo · about 2.88 GiB download"),
                Choice("large-v3-turbo", "Large v3 Turbo", "Faster, a little less accurate · about 1.51 GiB download"),
                Choice("small", "Small", "Smallest and fastest, more mistakes · about 464 MiB download"),
                until="Recordings and audio files wait for it.")),
    Setting("audio.diarize", "IMPRINT_AUDIO_DIARIZE", True, bool,
            "Tell voices apart in meeting recordings: who said what within the microphone and within the computer's audio (ADR 0180)"),
    # A satellite leaves transcription to a paired device (ADR 0512); off
    # takes effect only while sync.recordings is on (recordings.transcribe_here).
    Setting("recordings.transcribe_here", "IMPRINT_RECORDINGS_TRANSCRIBE_HERE", True, bool,
            "Transcribe this device's own meeting recordings; off, a paired device that syncs recordings transcribes them (needs sync.recordings on)"),
    Setting("audio.language", "IMPRINT_AUDIO_LANGUAGE", "auto", str, "Transcription language; Auto detects each audio window and preserves the spoken language",
            choices=(Choice("auto", "Auto"), Choice("ro", "Romanian"), Choice("en", "English"))),
    Setting("audio.max_file_size_mb", "IMPRINT_AUDIO_MAX_FILE_MB", 1024, int, "Maximum audio file size in MiB"),
    Setting("audio.max_duration_minutes", "IMPRINT_AUDIO_MAX_MINUTES", 120, int, "Maximum decoded audio duration in minutes"),

    # ── Chat (optional local helper in dashboard) ───────────────
    Setting("voice.runtime_dir",   "IMPRINT_VOICE_RUNTIME_DIR",   "",                               str,   "Explicit external cache with the built native live voice runtime"),
    Setting("voice.stt_backend", "IMPRINT_VOICE_STT_BACKEND", "lfm", str,
            "Speech recognition for Echo's microphone questions",
            choices=_speech_models("voice.stt_backend", Choice("lfm", "LFM (default)", "English"),
                                   until="Echo hears with LFM until it is here.")),
    Setting("voice.tts_backend", "IMPRINT_VOICE_TTS_BACKEND", "lfm", str,
            "Speech synthesis for Istaryo Echo’s local Chat route",
            choices=(Choice("lfm", "LFM (default)"), Choice("supertonic", "Supertonic 3 (CPU)"))),
    Setting("voice.tts_language", "IMPRINT_VOICE_TTS_LANGUAGE", "auto", str,
            "Supertonic speech language",
            choices=(Choice("auto", "Language-agnostic"), Choice("en", "English"), Choice("ro", "Romanian"))),
    Setting("voice.avatar",        "IMPRINT_VOICE_AVATAR",        "echo",                           str,   "How Istaryo Echo looks and sounds; change it anytime",
            choices=(Choice("echo", "Echo", "Synaptic core with a watching eye; fires as it thinks; robotic voice"),
                     Choice("iris", "Iris", "Indigo straight cut, pale lavender eyes; female voice"),
                     Choice("kai", "Kai", "Spiky orange hair, a determined frown; male voice"))),
    Setting("voice.wake.idle_seconds", "IMPRINT_VOICE_WAKE_IDLE_SECONDS", 15, int,
            "Seconds a conversation started by “Hey Echo” waits for you after a reply before Echo goes back (5–120)"),
    Setting("voice.save_conversations", "IMPRINT_VOICE_SAVE_CONVERSATIONS", True, bool,
            "Save Istaryo Echo's conversations in Chat history, as text on this device; audio is never saved. Off stops saving at once"),
    Setting("chat.provider",       "IMPRINT_CHAT_PROVIDER",       "local",                          str,   "Chat provider: local / connection / vllm / openai / ollama / gemini / anthropic", choices=WITH_CONNECTIONS),
    Setting("chat.connection",     "IMPRINT_CHAT_CONNECTION",     "",                               str,   "The model connection Chat and Echo use while chat.provider is connection",
            choices=_connection_choices, custom=True),
    Setting("chat.fallback",       "IMPRINT_CHAT_FALLBACK",       True,                             bool,  "Answer with the model on this computer, when it is downloaded, while the model connection of Chat and Echo is away"),
    Setting("chat.fallback_after_sec", "IMPRINT_CHAT_FALLBACK_AFTER", 30,                         fallback_seconds, "Seconds a server has to start answering before chat.fallback takes over (5–600), and one more for every 1,000 tokens it must read first"),
    Setting("chat.model",          "IMPRINT_CHAT_MODEL",          "",                               str,   "Model name for remote providers (default per provider)",
            choices=PROVIDER_DEFAULT, custom=True),
    Setting("chat.base_url",       "IMPRINT_CHAT_BASE_URL",       "",                               str,   "Base URL override for OpenAI-compat providers"),
    Setting("chat.local_model",    "IMPRINT_CHAT_LOCAL_MODEL",    CHAT_MODEL_DEFAULT,               local_chat_model,
            "Local chat model: the default, the larger Qwen3.5 MoE, or a custom GGUF (a path, <owner>/<repo>/<file>.gguf or a Hugging Face file URL)",
            choices=_chat_models, custom=True),
    Setting("chat.model_repo",     "IMPRINT_CHAT_MODEL_REPO",     HELPER_REPO,                      str,   "HF repo for GGUF auto-download (local provider)"),
    Setting("chat.model_file",     "IMPRINT_CHAT_MODEL_FILE",     HELPER_FILE,                      str,   "GGUF filename within repo (local provider)"),
    Setting("chat.model_path",     "IMPRINT_CHAT_MODEL_PATH",     "",                               str,   "Absolute path to GGUF or, on Apple Silicon, an MLX model directory (overrides repo/file)"),
    Setting("chat.n_ctx",          "IMPRINT_CHAT_N_CTX",          8192,                             int,   "Chat context window tokens"),
    Setting("chat.n_gpu_layers",   "IMPRINT_CHAT_N_GPU_LAYERS",   -1,                               int,   "GPU layers to offload (-1 = all)", choices=GPU_LAYERS, custom=True),
    Setting("chat.max_tokens",     "IMPRINT_CHAT_MAX_TOKENS",     1024,                             int,   "Max tokens per chat response"),
    Setting("chat.temperature",    "IMPRINT_CHAT_TEMPERATURE",    0.3,                              float, "Chat sampling temperature"),
    Setting("chat.research_timeout_sec", "IMPRINT_CHAT_RESEARCH_TIMEOUT", 300, research_seconds, "Research time budget in seconds (10–3600), excluding model setup and the reserved final answer"),
    Setting("chat.research_token_budget", "IMPRINT_CHAT_RESEARCH_TOKENS", 65536, research_tokens, "Research tokens: each coordinator and section-worker request is charged its prompt past the previous request's prefix plus the output it generates (ADR 0157); remote counts are estimated"),
    Setting("chat.research_no_progress_rounds", "IMPRINT_CHAT_RESEARCH_PATIENCE", 4, research_patience, "Consecutive read rounds without new evidence before synthesis (2–20); detects cycles, repeated evidence and recurring errors"),
    Setting("chat.analysis_workers", "IMPRINT_CHAT_ANALYSIS_WORKERS", 2, analysis_worker_count,
            "Sequential workers for oversized questions and evidence; more workers keep separate notes. 0 disables section analysis.",
            choices=(Choice(0, "Off"), *(Choice(n, str(n)) for n in range(1, 9)))),
    Setting("chat.tool_format",    "IMPRINT_CHAT_TOOL_FORMAT",    "auto",                           str,   "Tool-call format of the local model's chat template (local provider)",
            choices=TOOL_FORMATS),

    # ── Session summarizer (opt-in, local-first) ─────────────
    Setting("summarizer.enabled",       "IMPRINT_SUMMARIZER_ENABLED",       False,              bool, "Enable LLM-based session summarizer (runs on Stop hook)"),
    Setting("summarizer.provider",      "IMPRINT_SUMMARIZER_PROVIDER",      "local",            str,  "Provider: local (shares tagger model) / connection / ollama / vllm / anthropic / openai / gemini",
            choices=WITH_CONNECTIONS),
    Setting("summarizer.connection",    "IMPRINT_SUMMARIZER_CONNECTION",    "",                 str,  "The model connection session recaps use while summarizer.provider is connection",
            choices=_connection_choices, custom=True),
    Setting("summarizer.fallback",      "IMPRINT_SUMMARIZER_FALLBACK",      True,               bool, "Write the recap with the model on this computer, when it is downloaded, if the model connection of recaps is away"),
    Setting("summarizer.model",         "IMPRINT_SUMMARIZER_MODEL",         "qwen3.5:4b",       str,  "Model name for server providers; local uses tagger.local settings"),
    Setting("summarizer.base_url",      "IMPRINT_SUMMARIZER_BASE_URL",      "",                 str,  "API base URL override"),
    Setting("summarizer.min_messages",  "IMPRINT_SUMMARIZER_MIN_MSGS",      5,                  int,  "Skip sessions with fewer messages"),
    Setting("summarizer.max_input_tokens","IMPRINT_SUMMARIZER_MAX_IN",      5000,               int,  "Estimated transcript token budget before summarizing (local also checks actual context)"),

    Setting("mcp.tools", "IMPRINT_MCP_TOOLS", "core", mcp_tool_profile,
            "MCP tool profile for new sessions: core (default) or full",
            choices=(Choice("core", "Core tools"), Choice("full", "Full tool list"))),

    # ── Recall (MCP tool: batched reads, optional local model) ─
    # The model is the tagger's provider when it runs on this computer:
    # local (llama.cpp) or ollama/vllm at a loopback URL. Remote providers
    # never see recall questions or evidence.
    Setting("recall.llm",             "IMPRINT_RECALL_LLM",         False, bool, "Let the local model plan recall reads and answer from the evidence (tagger provider local, or ollama/vllm on loopback)"),
    Setting("recall.llm_timeout_sec", "IMPRINT_RECALL_LLM_TIMEOUT", 30,    int,  "Seconds one recall waits for the local model before returning the evidence without it"),

    # ── Organize (ADR 0130, 0132, 0133) ───────────────────────
    # Background: the queue's idle slot runs it after background tagging.
    # Auto move: placements with strong evidence apply without review.
    Setting("organize.background", "IMPRINT_ORGANIZE_BACKGROUND", False, bool,
            "Organize new and changed memories in the background when the queue is idle"),
    Setting("organize.auto_move",  "IMPRINT_ORGANIZE_AUTO_MOVE",  True,  bool,
            "Move sources with strong evidence without review; weaker proposals still wait"),

    # ── The Board (ADRs 0210, 0211) ───────────────────────────
    Setting("tasks.enabled", "IMPRINT_TASKS_ENABLED", True, bool,
            "Allow Board work on this device, including its WSL distributions. Board data keeps syncing when off."),
    Setting("tasks.lease_minutes",    "IMPRINT_TASKS_LEASE_MINUTES",    15,  int,
            "Minutes a claim lasts without its holder's Istaryo renewing it; then the Task is Stale"),
    Setting("tasks.stalling_minutes", "IMPRINT_TASKS_STALLING_MINUTES", 60,  int,
            "Minutes without progress from its holder before a claimed Task is Stalling"),
    Setting("tasks.stale_minutes",    "IMPRINT_TASKS_STALE_MINUTES",    120, int,
            "Minutes without progress from its holder before a claimed Task is Stale and its claim released"),
    Setting("tasks.autonomy",         "IMPRINT_TASKS_AUTONOMY",         "ready", str,
            "What agents take unasked: off, stale (Stale Tasks only) or ready (Ready and Stale); a workspace can choose its own",
            choices=(Choice("ready", "Ready and Stale"), Choice("stale", "Stale only"), Choice("off", "Off"))),

    # ── The Dispatcher (ADRs 0220, 0222) ──────────────────────
    Setting("dispatch.concurrency",         "IMPRINT_DISPATCH_CONCURRENCY",         1,  dispatch_concurrency,
            "Dispatched sessions that may run at once on this device, across workspaces (0 to 8)"),
    Setting("dispatch.session_minutes",     "IMPRINT_DISPATCH_SESSION_MINUTES",     60, dispatch_session_minutes,
            "Minutes a Dispatched session may run before the Dispatcher stops it (5 to 1440)"),
    Setting("dispatch.daily_limit",         "IMPRINT_DISPATCH_DAILY_LIMIT",         10, dispatch_daily_limit,
            "Dispatched sessions the Dispatcher starts a day on this device (0 to 500)"),
    Setting("dispatch.failure_limit",       "IMPRINT_DISPATCH_FAILURE_LIMIT",       3,  dispatch_failure_limit,
            "Failed Dispatched sessions in a row after which the Dispatcher switches itself off; 0 never (up to 100)"),
    Setting("dispatch.unlanded_limit",      "IMPRINT_DISPATCH_UNLANDED_LIMIT",      5,  dispatch_unlanded_limit,
            "Done Tasks of one project that may wait to land before Work starts no new Ready Task there; 0 never (up to 100)"),
    Setting("dispatch.min_free_percent",    "IMPRINT_DISPATCH_MIN_FREE_PERCENT",    10, dispatch_min_free_percent,
            "Percent of the temp filesystem (the runs' temp folders, or /tmp) that must be free for a Dispatched "
            "session to start; 0 never holds (up to 50, ADR 0325)"),
    Setting("dispatch.setup_projects",      "IMPRINT_DISPATCH_SETUP_PROJECTS",      True, bool,
            "Clone the projects this device's Dispatcher has work for but no folder for"),
    Setting("dispatch.review_rounds",       "IMPRINT_DISPATCH_REVIEW_ROUNDS",       4,  dispatch_review_rounds,
            "Returned Dispatched reviews after which a Task goes to the person (1 to 20)"),
    Setting("dispatch.decision_wait_hours", "IMPRINT_DISPATCH_DECISION_WAIT_HOURS", 12, dispatch_decision_wait_hours,
            "Hours to answer a decision Question before its recommendation is assumed, or to object before a Refinement moves to Ready. "
            "Other Question categories always wait. 0 disables both automatic actions (ADRs 0256 and 0257)"),
    Setting("dispatch.claude_code.command", "IMPRINT_DISPATCH_CLAUDE_CODE_COMMAND", "", str,
            "Claude Code's binary for Dispatched sessions when it is not on PATH"),
    Setting("dispatch.codex.command",       "IMPRINT_DISPATCH_CODEX_COMMAND",       "", str,
            "Codex's binary for Dispatched sessions when it is not on PATH"),
    Setting("dispatch.cursor.command",      "IMPRINT_DISPATCH_CURSOR_COMMAND",      "", str,
            "Cursor CLI's binary for Dispatched sessions when it is not on PATH"),
    Setting("dispatch.opencode.command",    "IMPRINT_DISPATCH_OPENCODE_COMMAND",    "", str,
            "OpenCode's binary for Dispatched sessions when it is neither on PATH nor in its installer's folder"),
    Setting("dispatch.grok.command",        "IMPRINT_DISPATCH_GROK_COMMAND",        "", str,
            "Grok's binary for Dispatched sessions when it is neither on PATH nor in its installer's folder"),
    Setting("dispatch.default_client",      "IMPRINT_DISPATCH_DEFAULT_CLIENT",      "", str,
            "The client every Task assigned to none goes to; empty: the allowed clients in turn"),
    Setting("dispatch.excluded_clients",    "IMPRINT_DISPATCH_EXCLUDED_CLIENTS",    "", str,
            "Comma-separated clients the Dispatcher never starts, though available"),
    Setting("dispatch.deploy_branches",     "IMPRINT_DISPATCH_DEPLOY_BRANCHES",     "", str,
            "Comma-separated branches Land may push to though they are the remote's default (ADR 0239)"),
    Setting("dispatch.per_task_pr_projects", "IMPRINT_DISPATCH_PER_TASK_PR_PROJECTS", "", str,
            "Comma-separated projects where new Features keep the per-Task landing and pull request workflow"),
    Setting("dispatch.feature_branches",    "IMPRINT_DISPATCH_FEATURE_BRANCHES",    True, bool,
            "Whether new Features get a Feature branch that their Tasks merge into before the Feature lands "
            "as a whole. On by default. Features that already had a started "
            "Task when it is turned on keep landing per Task"),
    Setting("dispatch.ci_wait_minutes", "IMPRINT_DISPATCH_CI_WAIT_MINUTES", 60, dispatch_ci_wait_minutes,
            "Minutes Land waits for an unknown base CI verdict; a known failure always holds"),
    # Mend symptoms (ADR 0299): computed and shown whether or not the Mend role is on.
    Setting("dispatch.mend.pass_over_minutes", "IMPRINT_DISPATCH_MEND_PASS_OVER_MINUTES", 30,
            dispatch_mend_pass_over_minutes,
            "Minutes the same pass-over reason for one Task must last before it is a symptom; 0 off"),
    Setting("dispatch.mend.failures_in_a_row", "IMPRINT_DISPATCH_MEND_FAILURES_IN_A_ROW", 2,
            dispatch_mend_failures_in_a_row,
            "Failed Dispatched sessions in a row on this device that make a symptom; 0 off"),
    Setting("dispatch.mend.switch_off", "IMPRINT_DISPATCH_MEND_SWITCH_OFF", True, bool,
            "Whether a failure-limit switch-off is shown as a symptom"),
    Setting("dispatch.mend.not_landed_hours", "IMPRINT_DISPATCH_MEND_NOT_LANDED_HOURS", 2.0,
            dispatch_mend_not_landed_hours,
            "Hours before a Done Task waiting to land becomes a symptom. Excludes waits for your merge. 0 turns this off"),
    Setting("dispatch.mend.deploy_conflicts", "IMPRINT_DISPATCH_MEND_DEPLOY_CONFLICTS", 2,
            dispatch_mend_deploy_conflicts,
            "Landing sessions that began with conflicts on one Task within deploy_conflict_hours that make a symptom; 0 off"),
    Setting("dispatch.mend.deploy_conflict_hours", "IMPRINT_DISPATCH_MEND_DEPLOY_CONFLICT_HOURS", 24.0,
            dispatch_mend_deploy_conflict_hours,
            "Hours over which deploy conflicts are counted for a symptom; 0 off"),
    Setting("dispatch.mend.ci_failed", "IMPRINT_DISPATCH_MEND_CI_FAILED", True, bool,
            "Whether failing push workflows on the current remote base form one symptom when gh is available"),
    Setting("dispatch.mend.stopgap_due", "IMPRINT_DISPATCH_MEND_STOPGAP_DUE", True, bool,
            "Whether a recorded stopgap whose restore condition holds on this device is a symptom"),
    # Failing checks on Task pull requests (ADR 0327).
    Setting("dispatch.mend.pr_ci_failed", "IMPRINT_DISPATCH_MEND_PR_CI_FAILED", True, bool,
            "Whether failing checks on an open Task pull request are a symptom when gh is available"),
    Setting("dispatch.mend.base_flake_hours", "IMPRINT_DISPATCH_MEND_BASE_FLAKE_HOURS", 24.0,
            lambda raw: _bounded_float(raw, *DISPATCH_LIMITS['dispatch.mend.base_flake_hours']),
            "Hours within which the same failure on two or more pull requests of one base is one symptom on the base; 0 off"),
    # Landed work waiting for a release (ADR 0332).
    Setting("dispatch.mend.release_due", "IMPRINT_DISPATCH_MEND_RELEASE_DUE", True, bool,
            "Whether landed work waiting for a release that a green base commit could carry is a symptom when gh is available"),
    # What waits for the person, offered to a mending first (ADR 0494).
    Setting("dispatch.mend.waiting_minutes", "IMPRINT_DISPATCH_MEND_WAITING_MINUTES", 30,
            lambda raw: _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.mend.waiting_minutes']),
            "Minutes something waits in Needs you before Mend looks at it, when you let Mend decide; 0 never"),
    Setting("dispatch.mend.daily_limit", "IMPRINT_DISPATCH_MEND_DAILY_LIMIT", 6,
            lambda raw: _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.mend.daily_limit']),
            "Mending sessions this device may start a day when Mend is on; 0 starts none"),
    # The GitHub gate every gh call goes through (ADR 0326).
    Setting("dispatch.github.floor", "IMPRINT_DISPATCH_GITHUB_FLOOR", 20,
            lambda raw: _bounded_integer(raw, *DISPATCH_LIMITS['dispatch.github.floor']),
            "Percent of an hour's GitHub API budget below which optional polling waits for the reset; 0 never waits (up to 90)"),

    # ── Hosted agent sessions (ADR 0278) ──────────────────────
    # Sessions the person starts and talks to on the Agents page; the
    # Dispatcher's limits do not count them.
    Setting("agents.hosted_max",            "IMPRINT_AGENTS_HOSTED_MAX",            4,  hosted_max,
            "Hosted sessions (Cursor, Grok, OpenCode) that may run at once on this device (0 to 16; 0 starts none)"),

    # ── Client rules (ADR 0214) ───────────────────────────────
    # Setup gives clients that load skills a short rules block pointing to
    # the imprint skill; these clients get the full block anyway. Upkeep
    # adds a client whose agents stopped searching first.
    Setting("instructions.full_rules", "IMPRINT_INSTRUCTIONS_FULL_RULES", "", str,
            "Comma-separated clients that get the full Istaryo rules block instead of the short one (claude-code, codex, cursor, copilot, opencode, grok)"),

    # ── Upkeep (ADR 0201) ─────────────────────────────────────
    # The idle slot's last step: what is stored, brought up to the current
    # form piece by piece (synced memories' dates, data files kept whole).
    Setting("upkeep.background", "IMPRINT_UPKEEP_BACKGROUND", True, bool,
            "Bring stored memories up to date in the background when the queue is idle"),

    # ── Workspace selection (ADR 0072) ────────────────────────
    # A project's .imprint/workspace.json, approved on this device, or its
    # roots choose a session's workspace. This covers the rest: desktop app
    # chats and folders nothing assigns.
    Setting("workspace.unassigned", "IMPRINT_UNASSIGNED_WORKSPACE", "", str,
            "Workspace for agent sessions outside an assigned project, such as desktop app chats (empty: the active workspace)",
            choices=_workspaces),

    # ── Device sync (ADR 0177) ────────────────────────────────
    Setting("sync.push", "IMPRINT_SYNC_PUSH", True, bool,
            "Send and request encrypted Board notifications on paired devices"),
    Setting("sync.push_hosts", "IMPRINT_SYNC_PUSH_HOSTS", "push.quentistaryo.com", str,
            "HTTPS hosts allowed to receive a paired device's encrypted notifications, comma-separated"),
    # Recordings hold other people's voices: they travel only between devices
    # where the user turned this on, both of them.
    Setting("sync.recordings", "IMPRINT_SYNC_RECORDINGS", False, bool,
            "Send meeting recordings, their audio included, to paired devices that also turned this on, and receive theirs"),
    # Notes are the person's own words, between the person's own devices (ADR 0444).
    Setting("sync.notes", "IMPRINT_SYNC_NOTES", True, bool,
            "Send your Notes, their exact words included, to paired devices that also sync them, and receive theirs"),
    # A satellite (the Android app) keeps only the small datasets and asks a
    # linked device for search, chat and transcription (ADR 0509).
    Setting("sync.satellite", "IMPRINT_SYNC_SATELLITE", False, bool,
            "This device is a satellite: it takes no memories, facts or source snapshots from paired devices and asks a linked one for search and chat"),
    Setting("sync.home_device", "IMPRINT_SYNC_HOME_DEVICE", "", str,
            "Fingerprint of the linked device this satellite asks first (empty picks the most recently seen device)"),
    Setting("sync.reembed_received", "IMPRINT_SYNC_REEMBED_RECEIVED", True, bool,
            "Replace vectors received from the other embedding runtime with this device's own during upkeep"),

    # ── Artifacts (ADR 0408) ──────────────────────────────────
    # A Workspace's Artifacts reach every paired device that syncs it; one
    # that turns this off keeps what it has and exchanges no more.
    Setting("artifacts.sync", "IMPRINT_ARTIFACTS_SYNC", True, bool,
            "Send each paired workspace's Artifacts, their files included, to paired devices that also sync them, and receive theirs"),

    # ── Desktop app (ADR 0174) ────────────────────────────────
    # Read by the desktop app each time the dashboard is hidden.
    Setting("desktop.floating_orb", "IMPRINT_DESKTOP_FLOATING_ORB", False, bool,
            "Show the floating Istaryo button while the dashboard is hidden; it shows during a recording either way"),
    # Read by the desktop app as it counts the agents waiting for you (ADR 0232).
    Setting("desktop.notify_waiting", "IMPRINT_DESKTOP_NOTIFY_WAITING", False, bool,
            "Notify on this desktop each time an agent starts waiting for you; the orb and the tray show the count either way"),

    # ── Dashboard (ADR 0182, 0183) ────────────────────────────
    # Presentation only: both dashboards read and write the same settings and
    # data. The API settles ui.mode once per installation (ui_mode.settle).
    Setting("ui.mode", "IMPRINT_UI_MODE", "simple", str,
            "The dashboard this device shows: simple, with the everyday pages and choices in plain words, or advanced, with every page and setting",
            choices=(Choice("simple", "Simple", "The everyday pages, a short list of settings, plain words"),
                     Choice("advanced", "Advanced", "Every page and every setting"))),
    Setting("ui.tutorials", "IMPRINT_UI_TUTORIALS", True, bool,
            "Show a page's short tutorial the first time it opens; every tutorial can be skipped and replayed"),

    # ── Updates (ADR 0108) ────────────────────────────────────
    # Read by `imprint update` when no --stable/--dev is passed, so the
    # dashboard's update check and the terminal follow the same channel.
    Setting("update.channel", "IMPRINT_UPDATE_CHANNEL", "stable", str,
            "Releases this installation updates to: stable, or dev for dev builds as well",
            choices=(Choice("stable", "Stable", "Releases from main"),
                     Choice("dev", "Dev", "Prereleases built from dev, and stable releases once they are newer"))),
    # Read by the dashboard server's automatic update pass (ADR 0175).
    Setting("update.auto", "IMPRINT_UPDATE_AUTO", True, bool,
            "Install new releases by itself when nothing is in progress and the computer is idle"),

    # ── Collection ────────────────────────────────────────────
    Setting("collection",       "IMPRINT_COLLECTION",       "memories",       str,   "Default Qdrant collection name"),
]

SETTINGS_BY_KEY: dict[str, Setting] = {s.key: s for s in SETTINGS}
# The groups settings sit in: "dispatch" and "dispatch.github" for dispatch.github.floor.
_GROUPS = {".".join(s.key.split(".")[:depth]) for s in SETTINGS for depth in range(1, s.key.count(".") + 1)}
SETTINGS_BY_ENV: dict[str, Setting] = {s.env: s for s in SETTINGS}


# ── Config file I/O ──────────────────────────────────────────

def _config_path() -> Path:
    from . import config as _cfg
    return _cfg.get_data_dir() / "config.json"


log = logging.getLogger("imprint.config")
# Problems this process has reported. Every lookup reads config.json again,
# so each problem is reported once.
_reported: set[str] = set()


def _report(problem: str) -> None:
    if problem not in _reported:
        _reported.add(problem)
        log.warning(problem)


class ConfigFileError(ValueError):
    """config.json exists but does not hold a JSON object Imprint can read."""


def _load_config() -> dict:
    p = _config_path()
    try:
        text = read_text(p)
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise ConfigFileError(f"cannot read {p}: {e}") from e
    try:
        cfg = json.loads(text)
    except json.JSONDecodeError as e:
        raise ConfigFileError(f"{p} is not valid JSON ({e})") from e
    if not isinstance(cfg, dict):
        raise ConfigFileError(f"{p} must hold a JSON object, not {type(cfg).__name__}")
    return cfg


def read_config() -> dict:
    """config.json's settings; {} when it is missing. One Imprint cannot read
    is reported once, and every setting then comes from its environment
    variable or default. A page reads them once (``page_reading``)."""
    return page_reading.once("settings", _read_config)


def _read_config() -> dict:
    try:
        return _load_config()
    except ConfigFileError as e:
        _report(f"{e}; settings use their environment variables and defaults until it is fixed")
        return {}


def read_config_for_change() -> dict:
    """config.json's settings for a change, which must not overwrite a file
    Imprint cannot read: that would drop every other setting in it."""
    try:
        return _load_config()
    except ConfigFileError as e:
        _report(f"{e}; settings use their environment variables and defaults until it is fixed")
        raise ConfigFileError(f"{e}. Istaryo will not overwrite it: fix it, "
                              "or run `istaryo config reset --all` to start over") from e


def write_config(cfg: dict) -> None:
    """Atomic write of config.json. Prunes empty groups."""
    from . import board_device
    before = board_device.enabled()
    # Prune empty nested dicts
    pruned = {k: v for k, v in cfg.items() if v or not isinstance(v, dict)}
    p = _config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), suffix=".tmp")
    try:
        os.write(fd, (json.dumps(pruned, indent=2) + "\n").encode())
        os.close(fd)
        os.replace(tmp, str(p))
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    page_reading.forget("settings")
    if board_device.enabled() != before:
        board_device.changed()


def _get_nested(d: dict, key: str) -> tuple[Any, bool]:
    """Get a value from nested dict using dot-notation key.
    Returns (value, found)."""
    parts = key.split(".")
    cur = d
    for part in parts[:-1]:
        if not isinstance(cur, dict) or part not in cur:
            return None, False
        cur = cur[part]
    if not isinstance(cur, dict) or parts[-1] not in cur:
        return None, False
    return cur[parts[-1]], True


def _set_nested(d: dict, key: str, value: Any) -> None:
    """Set a value in nested dict using dot-notation key."""
    parts = key.split(".")
    cur = d
    for part in parts[:-1]:
        if part not in cur or not isinstance(cur[part], dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


def _del_nested(d: dict, key: str) -> bool:
    """Delete a value from nested dict. Prunes empty parent dicts.
    Returns True if key existed."""
    parts = key.split(".")
    # Walk to parent, tracking path for pruning
    stack: list[tuple[dict, str]] = []
    cur = d
    for part in parts[:-1]:
        if not isinstance(cur, dict) or part not in cur:
            return False
        stack.append((cur, part))
        cur = cur[part]
    if not isinstance(cur, dict) or parts[-1] not in cur:
        return False
    del cur[parts[-1]]
    # Prune empty parents bottom-up
    for parent, pkey in reversed(stack):
        if isinstance(parent[pkey], dict) and not parent[pkey]:
            del parent[pkey]
    return True


# ── Resolution ───────────────────────────────────────────────

def _cast(raw: str, typ: Callable[[Any], Any]) -> Any:
    """Cast a string value to the setting's type."""
    if typ is bool:
        return raw.lower() in ("1", "true", "on", "yes")
    return typ(raw)


def _cast_config(val: Any, typ: Callable[[Any], Any]) -> Any:
    """Cast a config.json value (already parsed JSON) to the setting's type."""
    if typ is bool:
        if isinstance(val, bool):
            return val
        text = str(val).strip().lower() if isinstance(val, (str, int)) else None
        if text in ("1", "true", "on", "yes"):
            return True
        if text in ("0", "false", "off", "no", ""):
            return False
        raise ValueError("expected true or false")
    return typ(val)


def _from_env(s: Setting, raw: str) -> tuple[Any, str | None]:
    """The variable's value, or None and why it does not parse."""
    try:
        return _cast(raw, s.type), None
    except (ValueError, TypeError) as e:
        return None, f"ignoring {s.env}={display_value(s, raw)!r}: {e}"


def _from_config(s: Setting, raw: Any) -> tuple[Any, str | None]:
    """The config.json value, or None and why it does not parse."""
    try:
        return _cast_config(raw, s.type), None
    except (ValueError, TypeError) as e:
        return None, f"ignoring {s.key} = {display_value(s, raw)!r} in {_config_path()}: {e}"


def _resolved(s: Setting, cfg: dict) -> tuple[Any, str]:
    """The value of its environment variable, else of config.json, else the
    default, with where it came from. A value that does not parse is
    reported, naming where it is, and skipped."""
    env_val = os.environ.get(s.env)
    if env_val is not None:
        value, problem = _from_env(s, env_val)
        if problem is None:
            return value, "env"
        _report(problem)
    cfg_val, found = _get_nested(cfg, s.key)
    if found:
        value, problem = _from_config(s, cfg_val)
        if problem is None:
            return value, "config"
        _report(problem)
    return s.default, "default"


def _unknown_keys(cfg: dict, prefix: str = "") -> list[str]:
    """The keys in config.json that are no setting, dotted like settings. A
    group that holds no setting is one key, not each key under it.

    A top-level JSON key that itself contains a dot (``{"qdrant.port": 7000}``)
    is a literal key, never a nested setting path: ``_get_nested`` would not
    read it, so it counts as unknown even when its spelling matches a setting.
    """
    found = []
    for name, value in cfg.items():
        key = prefix + str(name)
        if not prefix and "." in str(name):
            found.append(key)
            continue
        if key in SETTINGS_BY_KEY:
            continue
        if key in _GROUPS and isinstance(value, dict):
            found.extend(_unknown_keys(value, key + "."))
        else:
            found.append(key)
    return found


def _unknown(key: str) -> str:
    """Why a key in config.json does nothing, without its value: a credential
    can sit under a mistyped name."""
    close = difflib.get_close_matches(key, SETTINGS_BY_KEY, n=1, cutoff=0.8)
    return (f"{key} in {_config_path()} is no setting, so Istaryo ignores it"
            + (f"; did you mean {close[0]}?" if close else ""))


def problems() -> list[str]:
    """What lookups skip: config.json when it cannot be read, every key in it
    that is no setting, and every environment variable or config.json value
    that does not parse, even one a valid variable hides. Lookups report
    the values they skip; an unknown key only here and in `imprint config`,
    since a lookup never reads it."""
    found = []
    try:
        cfg = _load_config()
    except ConfigFileError as e:
        found.append(str(e))
        cfg = {}
    found.extend(_unknown(key) for key in _unknown_keys(cfg))
    for s in SETTINGS:
        env_val = os.environ.get(s.env)
        if env_val is not None:
            found.append(_from_env(s, env_val)[1])
        cfg_val, present = _get_nested(cfg, s.key)
        if present:
            found.append(_from_config(s, cfg_val)[1])
    return [problem for problem in found if problem]


def resolve(key: str) -> tuple[Any, str]:
    """Resolve a setting value. Returns (value, source).
    Source is one of: "env", "config", "default"."""
    s = SETTINGS_BY_KEY.get(key)
    if s is None:
        raise KeyError(f"unknown setting: {key}")
    return _resolved(s, read_config())


def full_mcp_tools() -> bool:
    """Whether a new coding-client session uses the full tool profile."""
    return bool(os.environ.get('IMPRINT_DISPATCH_RUN')) or resolve('mcp.tools')[0] == 'full'


def resolve_all() -> list[tuple[str, Any, str, Any, str]]:
    """Resolve all settings. Returns list of (key, value, source, default, desc)."""
    cfg = read_config()
    return [(s.key, *_resolved(s, cfg), s.default, s.desc) for s in SETTINGS]


def display_value(setting: Setting, value: Any) -> Any:
    """The value as shown to users: secrets reveal only whether they are set
    and their last four characters."""
    if not setting.secret or not value:
        return value
    value = str(value)
    return "****" + (value[-4:] if len(value) >= 12 else "")


# ── Mutations ────────────────────────────────────────────────

def set_value(key: str, raw: str, *, until_tasks=None, until_commits=None, until_date=None,
              workspace: str | None = None) -> Any:
    """Validate and persist a setting to config.json. Returns the cast value.

    A Dispatched session may not change settings (ADRs 0229, 0324). With an
    until_* condition the change is a stopgap: this device records the
    earlier value to restore. Without one, the person's change ends any
    stopgap on the key, and a restore from a stopgap Question comes through
    here like any other change."""
    from .dispatch import stopgaps

    stopgaps.refuse_dispatched(f'changing {key}')
    s = SETTINGS_BY_KEY.get(key)
    if s is None:
        raise KeyError(f"unknown setting: {key}")
    try:
        val = _cast(raw, s.type)
    except (ValueError, TypeError) as e:
        # A parser of its own says what it expects; a plain type is named.
        expected = f" (expected {s.type.__name__})" if s.type in (int, float, str) else ""
        raise ValueError(f"invalid value for {key}{expected}: {e}")
    if s.choices and not s.custom and val not in {c.value for c in s.options()}:
        raise ValueError(f"invalid value for {key}: expected one of {', '.join(str(c.value) for c in s.options())}")
    condition = stopgaps.parse_until(until_tasks=until_tasks, until_commits=until_commits,
                                     until_date=until_date)
    if condition is not None and s.secret:
        raise ValueError(f'Secret setting {key} cannot be marked temporary')
    previous, _source = resolve(key)
    # For JSON, bools stay native; ints/floats stay numeric
    json_val: Any = val
    cfg = read_config_for_change()
    _set_nested(cfg, key, json_val)
    write_config(cfg)
    if condition is not None:
        from . import config as config_mod
        stopgaps.record(workspace or config_mod.get_active_workspace(), stopgaps.KIND_SETTING, key,
                        previous, val, condition[0], condition[1])
    else:
        stopgaps.resolve_key(stopgaps.KIND_SETTING, key)
    if s.secret or val == s.default:
        stopgaps.clear_setting_change(key)
    else:
        stopgaps.note_setting_change(key, val)
    return val


def reset_value(key: str) -> bool:
    """Remove a setting override. Returns True if it existed. The person's
    reset ends any stopgap on the key."""
    from .dispatch import stopgaps
    stopgaps.refuse_dispatched(f'resetting {key}')
    cfg = read_config_for_change()
    # A top-level dotted JSON key is deleted by its literal name, even when
    # that spelling matches a nested setting path ``_get_nested`` would use.
    if "." in key and key in cfg:
        del cfg[key]
        write_config(cfg)
        if key in SETTINGS_BY_KEY:
            stopgaps.resolve_key(stopgaps.KIND_SETTING, key)
            stopgaps.clear_setting_change(key)
        return True
    if key not in SETTINGS_BY_KEY:
        # A key config.json holds that is no setting goes the same way.
        if key not in _unknown_keys(cfg):
            raise KeyError(f"unknown setting: {key}")
        if not _del_nested(cfg, key):
            raise KeyError(f"unknown setting: {key}")
        write_config(cfg)
        return True
    removed = _del_nested(cfg, key)
    if removed:
        write_config(cfg)
    stopgaps.resolve_key(stopgaps.KIND_SETTING, key)
    stopgaps.clear_setting_change(key)
    return removed


def reset_all() -> None:
    """Clear all overrides, and with them every setting stopgap on this device."""
    from .dispatch import stopgaps
    stopgaps.refuse_dispatched('resetting every setting')
    write_config({})
    stopgaps.resolve_key(stopgaps.KIND_SETTING)
    stopgaps.clear_setting_change()


# ── CLI output functions (called from Go via python -c) ──────

C_RESET = "\033[0m"
C_GREEN = "\033[0;32m"
C_CYAN = "\033[0;36m"
C_YELLOW = "\033[1;33m"
C_DIM = "\033[2m"
C_BOLD = "\033[1m"


def cli_list() -> None:
    """Print all settings with current values, grouped."""
    rows = resolve_all()
    print()
    print(f"{C_GREEN}═══ Istaryo Configuration ═══{C_RESET}")
    print()

    current_group = ""
    # Find max key length for alignment
    rows = [(key, display_value(SETTINGS_BY_KEY[key], val), source, default, desc)
            for key, val, source, default, desc in rows]
    max_key = max(len(r[0]) for r in rows)
    max_val = max(len(str(r[1])) for r in rows)

    for key, val, source, default, desc in rows:
        group = key.split(".")[0] if "." in key else ""
        if group != current_group:
            if current_group:
                print()
            current_group = group

        val_str = str(val)
        if source == "default":
            src_str = f"{C_DIM}(default){C_RESET}"
            line = f"  {C_DIM}{key:<{max_key}}{C_RESET}  {val_str:<{max_val}}  {src_str}"
        elif source == "config":
            src_str = f"{C_CYAN}(config.json){C_RESET}"
            line = f"  {C_BOLD}{key:<{max_key}}{C_RESET}  {C_CYAN}{val_str:<{max_val}}{C_RESET}  {src_str}"
        else:  # env
            src_str = f"{C_YELLOW}(env){C_RESET}"
            line = f"  {C_BOLD}{key:<{max_key}}{C_RESET}  {C_YELLOW}{val_str:<{max_val}}{C_RESET}  {src_str}"
        print(line)

    print()
    unknown = _unknown_keys(read_config())
    for key in unknown:
        print(f"  {C_YELLOW}{_unknown(key)}{C_RESET}")
    if unknown:
        print(f"  {C_DIM}Remove one with istaryo config reset <key>.{C_RESET}")
        print()


def cli_get(key: str) -> None:
    """Print one setting."""
    try:
        val, source = resolve(key)
    except KeyError:
        print(f"unknown setting: {key}", file=sys.stderr)
        _print_did_you_mean(key)
        sys.exit(1)
    s = SETTINGS_BY_KEY[key]
    print(f"{key} = {display_value(s, val)}")
    print(f"  source:  {source}")
    print(f"  env var: {s.env}")
    print(f"  default: {s.default}")
    print(f"  {s.desc}")


def cli_set(key: str, value: str, until_tasks: str = '', until_commits: str = '',
            until_date: str = '') -> None:
    """Set a config value, optionally recording a stopgap restore condition."""
    try:
        val = set_value(key, value, until_tasks=until_tasks or None,
                        until_commits=until_commits or None, until_date=until_date or None)
    except KeyError:
        print(f"unknown setting: {key}", file=sys.stderr)
        _print_did_you_mean(key)
        sys.exit(1)
    except (ValueError, PermissionError) as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
    print(f"{C_GREEN}[+]{C_RESET} {key} = {display_value(SETTINGS_BY_KEY[key], val)}")
    if until_tasks or until_commits or until_date:
        from .dispatch import stopgaps
        active = stopgaps.active(key=key)
        if active:
            entry = active[-1]
            print(f"  stopgap: restore to {display_value(SETTINGS_BY_KEY[key], entry['previous'])} "
                  f"{stopgaps.condition_text(entry)}")
    _install_tool(key, val)
    _print_effect(key, val)


def _install_tool(key: str, value: Any) -> None:
    """Turning on an optional tool installs it now (ADR 0121); a failure is
    the setting's effect, which _print_effect reports. Choosing Eek Whisper
    downloads it the same way (ADR 0472)."""
    from . import dictation
    if key in dictation.SETTINGS and value == dictation.BACKEND and not dictation.installed():
        print("  Downloading Eek Whisper…", flush=True)
        dictation.install_if_chosen(wait=True)
        return
    from . import optional_tools
    tool = next((t for t, k in optional_tools.SETTINGS.items() if k == key), None)
    if tool is None or value is not True or optional_tools.installed(tool):
        return
    print(f"  Installing {tool}…", flush=True)
    try:
        optional_tools.ensure(tool)
    except optional_tools.InstallFailed:
        return
    print(f"{C_GREEN}[+]{C_RESET} {tool} installed")


def _print_effect(key: str, value: Any) -> None:
    """What the value means on this device."""
    choice = next((c for c in SETTINGS_BY_KEY[key].options() if c.value == value), None)
    if choice is not None and choice.unavailable:
        print(f"  {C_YELLOW}{choice.unavailable}{C_RESET}")
    elif choice is not None and choice.detail:
        print(f"  {choice.detail}")


def cli_reset(key: str) -> None:
    """Reset one setting to default."""
    try:
        removed = reset_value(key)
    except KeyError:
        print(f"unknown setting: {key}", file=sys.stderr)
        _print_did_you_mean(key)
        sys.exit(1)
    except (ValueError, PermissionError) as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
    if removed and key not in SETTINGS_BY_KEY:
        print(f"{C_GREEN}[+]{C_RESET} {key} removed from {_config_path()}")
    elif removed:
        s = SETTINGS_BY_KEY[key]
        print(f"{C_GREEN}[+]{C_RESET} {key} reset to default ({s.default})")
        _print_effect(key, resolve(key)[0])
    else:
        print(f"{C_DIM}[-]{C_RESET} {key} was already at default")


def cli_reset_all() -> None:
    """Reset all settings to defaults."""
    try:
        reset_all()
    except PermissionError as e:
        print(str(e), file=sys.stderr)
        sys.exit(1)
    print(f"{C_GREEN}[+]{C_RESET} all config overrides cleared")


def cli_status_overrides() -> None:
    """Print non-default settings for imprint status. Outputs nothing if all defaults."""
    rows = resolve_all()
    overrides = [(k, display_value(SETTINGS_BY_KEY[k], v), src) for k, v, src, _d, _desc in rows if src != "default"]
    if not overrides:
        return
    max_key = max(len(k) for k, _, _ in overrides)
    print("  Config overrides:")
    for key, val, source in overrides:
        if source == "config":
            src_tag = f"{C_CYAN}(config.json){C_RESET}"
        else:
            src_tag = f"{C_YELLOW}(env){C_RESET}"
        print(f"    {key:<{max_key}} = {val}  {src_tag}")


def _print_did_you_mean(key: str) -> None:
    """Suggest similar keys on typo."""
    candidates = []
    for s in SETTINGS:
        # Simple substring match
        if key in s.key or s.key.split(".")[-1].startswith(key.split(".")[-1][:3]):
            candidates.append(s.key)
    if candidates:
        print(f"  did you mean: {', '.join(candidates[:5])}", file=sys.stderr)
    else:
        groups = sorted(set(s.key.split(".")[0] for s in SETTINGS if "." in s.key))
        print(f"  valid groups: {', '.join(groups)}, collection", file=sys.stderr)
