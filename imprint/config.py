import json
import os
import re
import hashlib
from pathlib import Path


def get_project_dir() -> Path:
    """Return the imprint project root (parent of the imprint/ package)."""
    return Path(__file__).parent.parent


def get_data_dir() -> Path:
    """Resolve the data directory for storage. Priority:
    1. IMPRINT_DATA_DIR env var
    2. data/ relative to this package's parent (the repo root)
    """
    env = os.environ.get("IMPRINT_DATA_DIR")
    if env:
        return Path(env)
    return get_project_dir() / "data"


# ── Schema-driven resolution ────────────────────────────────────
# All settings now go through config_schema.resolve() which checks:
#   env var > data/config.json > hardcoded default
from . import page_reading
from .config_schema import resolve as _resolve
from . import model_profiles as _profiles
from . import mlx_runtime


def _get(key: str):
    val, _ = _resolve(key)
    return val


# ── Embedding model ─────────────────────────────────────────────
MODEL_NAME = _get("model.name")
DEVICE = str(_get("model.device")).lower()
_revision_raw = _get("model.revision")
_model_file_raw = _get("model.file")
if (mlx_runtime.enabled() and MODEL_NAME == _profiles.EMBEDDING_REPO
        and _revision_raw in ("auto", _profiles.EMBEDDING_REVISION)
        and _model_file_raw in ("auto", _profiles.EMBEDDING_FILE)):
    MODEL_NAME = mlx_runtime.EMBEDDING[0]
    _revision_raw, _model_file_raw = "auto", "auto"
MODEL_FAMILY = _profiles.family(MODEL_NAME)
if _revision_raw != "auto":
    MODEL_REVISION = _revision_raw
elif mlx_runtime.enabled() and MODEL_NAME == mlx_runtime.EMBEDDING[0]:
    MODEL_REVISION = mlx_runtime.EMBEDDING[1]
elif MODEL_NAME == _profiles.EMBEDDING_REPO:
    MODEL_REVISION = _profiles.EMBEDDING_REVISION
else:
    MODEL_REVISION = "main"
# A custom GGUF model repo must name its file. MLX uses the checkpoint directory.
MODEL_FILE = ((_profiles.EMBEDDING_FILE if MODEL_NAME == _profiles.EMBEDDING_REPO else "")
              if _model_file_raw == "auto" else _model_file_raw)
EMBEDDING_DIM, _dim_source = _resolve("model.dim")
if _dim_source == "default" and MODEL_FAMILY == "embeddinggemma":
    EMBEDDING_DIM = 768
MAX_SEQ_LENGTH = _get("model.seq_length")
POOLING = str(_get("model.pooling")).lower()
QUERY_INSTRUCTION = _get("model.query_instruction")
if QUERY_INSTRUCTION == "auto":
    QUERY_INSTRUCTION = _profiles.QUERY_INSTRUCTION if MODEL_FAMILY == "qwen3" else ""


_GGUF = (2, _profiles.EMBEDDING_REPO, _profiles.EMBEDDING_REVISION, _profiles.EMBEDDING_FILE)
_MLX = (3, *mlx_runtime.EMBEDDING, "")


def shipped_embedding() -> bool:
    """Whether search embeds with a shipped checkpoint as shipped: the GGUF
    Imprint's similarity cut-off was measured on, or the same Qwen3 checkpoint
    on MLX (ADR 0364)."""
    return (_embedding_checkpoint() in (_GGUF, _MLX)
            and EMBEDDING_DIM == _profiles.EMBEDDING_DIM and POOLING in ("auto", "last")
            and QUERY_INSTRUCTION == _profiles.QUERY_INSTRUCTION)


def _embedding_identity(encoder: int, repo: str, revision: str, file: str) -> str:
    profile = {"encoder": encoder, "repo": repo, "revision": revision,
               "file": file, "dim": EMBEDDING_DIM, "seq_length": MAX_SEQ_LENGTH,
               "pooling": POOLING, "instruction": QUERY_INSTRUCTION}
    return hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()


def _embedding_checkpoint() -> tuple[int, str, str, str]:
    return (3 if mlx_runtime.enabled() else 2, MODEL_NAME, MODEL_REVISION, MODEL_FILE)


def embedding_identity(*, legacy_mlx: bool = False) -> str:
    """Fingerprint vector semantics, including templates and truncation policy."""
    checkpoint = _GGUF if legacy_mlx else _embedding_checkpoint()
    return _embedding_identity(*checkpoint)


def sibling_identity() -> str | None:
    """The other shipped Qwen checkpoint with this device's encoding settings."""
    if POOLING not in ("auto", "last"):  # MLX supports only last-token pooling.
        return None
    checkpoint = _embedding_checkpoint()
    if checkpoint == _GGUF:
        return _embedding_identity(*_MLX)
    if checkpoint == _MLX:
        return embedding_identity(legacy_mlx=True)
    return None

# ── Qdrant ──────────────────────────────────────────────────────
QDRANT_COLLECTION = _get("collection")
QDRANT_VECTOR_NAME = "dense"
QDRANT_HOST = _get("qdrant.host")
QDRANT_PORT = _get("qdrant.port")
QDRANT_GRPC_PORT = _get("qdrant.grpc_port")
QDRANT_VERSION = _get("qdrant.version")
QDRANT_NO_SPAWN = _get("qdrant.no_spawn")

# ── Chunker ─────────────────────────────────────────────────────
CHUNK_OVERLAP = _get("chunker.overlap")
CHUNK_SIZE_CODE = _get("chunker.size_code")
CHUNK_SIZE_PROSE = _get("chunker.size_prose")
CHUNK_HARD_MAX = _get("chunker.hard_max")

# ── Hugging Face Hub ───────────────────────────────────────────
def hub_token() -> str | None:
    """Token for Hugging Face downloads: HF_TOKEN env > config.json.

    Resolved on every call so a token saved in the dashboard reaches the
    running API server as well as the processes it starts. ``None`` lets
    huggingface_hub use its own login (``hf auth login``).
    """
    return _get("huggingface.token") or None


def viewer_mode() -> str:
    return _get("share.viewer_mode")


def viewer_host() -> str:
    return _get("share.viewer_host")


def share_token() -> str:
    """The share token this device presents to its relay for Public links
    (ADR 0413), or "" when none is set. Resolved on every call, so a token
    saved in the dashboard applies at the share provider's next connection."""
    return _get("share.token") or ""


# ── Local model runtime ────────────────────────────────────────
CPU_THREADS = _get("model.threads") or max(1, (os.cpu_count() or 2) // 2)
GPU_DEVICE = _get("model.gpu_device")
BATCH_SIZE = _get("model.batch_size")  # 0 = auto
MODEL_IDLE_SECONDS = _get("model.idle_seconds")  # 0 = keep the embedding model loaded

# ── Workspaces ─────────────────────────────────────────────────
WORKSPACE_NAME_RE = re.compile(r'^[a-z0-9][a-z0-9-]*$')


def _workspace_file() -> Path:
    return get_data_dir() / "workspace.json"


def _read_workspace_config() -> dict:
    wf = _workspace_file()
    if wf.exists():
        try:
            return json.loads(wf.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            pass
    return {"active": "default", "known": ["default"]}


def _write_workspace_config(cfg: dict) -> None:
    import tempfile
    wf = _workspace_file()
    wf.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(wf.parent), suffix=".tmp")
    try:
        os.write(fd, (json.dumps(cfg, indent=2) + "\n").encode())
        os.close(fd)
        os.replace(tmp, str(wf))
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
    page_reading.forget("workspaces")


def validate_workspace_name(name: str) -> str | None:
    """Return error message if invalid, None if ok."""
    if not name:
        return "name cannot be empty"
    if len(name) > 40:
        return "name too long (max 40)"
    if not WORKSPACE_NAME_RE.match(name):
        return "must be lowercase alphanumeric + hyphens, start with letter/digit"
    return None


def get_active_workspace() -> str:
    pinned = os.environ.get("IMPRINT_WORKSPACE")
    if pinned:
        error = validate_workspace_name(pinned)
        if error or pinned not in get_known_workspaces():
            raise ValueError(f"Invalid or unknown pinned workspace: {pinned}")
        return pinned
    return page_reading.once("workspaces", _read_workspace_config).get("active", "default")


def get_known_workspaces() -> list[str]:
    return list(page_reading.once("workspaces", _read_workspace_config).get("known", ["default"]))


def switch_workspace(name: str) -> None:
    cfg = _read_workspace_config()
    cfg["active"] = name
    if name not in cfg.get("known", []):
        cfg.setdefault("known", []).append(name)
    _write_workspace_config(cfg)


def register_workspace(name: str) -> bool:
    """Add name to known list without switching active. Returns True if newly added."""
    cfg = _read_workspace_config()
    known = cfg.setdefault("known", [])
    if name in known:
        return False
    known.append(name)
    _write_workspace_config(cfg)
    return True


def remove_workspace(name: str) -> None:
    cfg = _read_workspace_config()
    if name in cfg.get("known", []):
        cfg["known"].remove(name)
    if cfg.get("active") == name:
        cfg["active"] = "default"
    _write_workspace_config(cfg)


def collection_name(workspace: str | None = None) -> str:
    ws = workspace or get_active_workspace()
    if ws == "default":
        return QDRANT_COLLECTION
    return f"memories_{ws}"


def graph_db_path(workspace: str | None = None) -> Path:
    ws = workspace or get_active_workspace()
    if ws == "default":
        return get_data_dir() / "imprint_graph.sqlite3"
    return get_data_dir() / f"imprint_graph_{ws}.sqlite3"


def tasks_db_path(workspace: str | None = None) -> Path:
    """The workspace's Board: its Tasks' events (ADRs 0208, 0209)."""
    ws = workspace or get_active_workspace()
    if ws == "default":
        return get_data_dir() / "tasks.sqlite3"
    return get_data_dir() / f"tasks_{ws}.sqlite3"


def artifacts_db_path(workspace: str | None = None) -> Path:
    """The workspace's Artifacts: their events and projection (ADR 0406)."""
    ws = workspace or get_active_workspace()
    if ws == "default":
        return get_data_dir() / "artifacts.sqlite3"
    return get_data_dir() / f"artifacts_{ws}.sqlite3"


def artifacts_files_dir(workspace: str | None = None) -> Path:
    """The workspace's Artifact files, each kept once by its SHA-256 (ADR 0406)."""
    return get_data_dir() / "artifacts" / (workspace or get_active_workspace())


def notes_db_path(workspace: str | None = None) -> Path:
    """The workspace's journal of stored notes outside Qdrant (ADR 0399)."""
    ws = workspace or get_active_workspace()
    if ws == "default":
        return get_data_dir() / "notes.sqlite3"
    return get_data_dir() / f"notes_{ws}.sqlite3"


def person_notes_db_path(workspace: str | None = None) -> Path:
    """The workspace's Notes, which the person writes on the Notes page.
    ``notes_db_path`` is another store: the journal of stored memories."""
    ws = workspace or get_active_workspace()
    if ws == "default":
        return get_data_dir() / "person_notes.sqlite3"
    return get_data_dir() / f"person_notes_{ws}.sqlite3"


def wal_path(workspace: str | None = None) -> Path:
    ws = workspace or get_active_workspace()
    if ws == "default":
        return get_data_dir() / "wal.jsonl"
    return get_data_dir() / f"wal_{ws}.jsonl"
