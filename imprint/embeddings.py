"""Embeddings through llama.cpp, with explicit Qwen query and pooling semantics (ADR 0086).

The model is a GGUF that llama.cpp runs whole on one GPU, or on the CPU
(``llama_runtime``). Each input is capped at ``model.seq_length`` tokens
including the special tokens the model's tokenizer adds: Qwen3-Embedding
reads its vector at the end-of-text token it appends, so a long input loses
words from its end, never that token. Vectors are cut to ``model.dim``
(Matryoshka) and L2-normalized.

A process frees the model once it has embedded nothing for
``model.idle_seconds`` and loads it again when it next embeds: an agent's MCP
server lives for hours and embeds for seconds (ADR 0466).
"""

from __future__ import annotations

import hashlib
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np
from huggingface_hub import hf_hub_download

from . import config, mlx_runtime

_model = None
_on_gpu = False
_specials = 0  # Tokens the tokenizer adds around every input.
_lock = threading.RLock()  # A llama.cpp context serves one call at a time.
_last_used = 0.0  # time.monotonic() when the model last loaded or embedded.

_PRETRIM_CHARS = max(2048, config.MAX_SEQ_LENGTH * 8)


def _pooling() -> int:
    """llama.cpp's pooling for ``model.pooling``; ``auto`` follows the model
    family, or the GGUF's own metadata for other models."""
    import llama_cpp
    mode = config.POOLING
    if mode == "auto":
        mode = {"qwen3": "last", "bge-m3": "cls"}.get(config.MODEL_FAMILY, "auto")
    return {"auto": llama_cpp.LLAMA_POOLING_TYPE_UNSPECIFIED, "cls": llama_cpp.LLAMA_POOLING_TYPE_CLS,
            "mean": llama_cpp.LLAMA_POOLING_TYPE_MEAN, "last": llama_cpp.LLAMA_POOLING_TYPE_LAST}[mode]


CPU_UBATCH = 512  # tokens per micro-batch when embedding on the CPU


def _cpu_options(length: int) -> dict | None:
    """The smaller CPU micro-batch, only for the model it was measured on:
    Qwen3, causal with last-token pooling. llama.cpp aborts a non-causal model
    (BGE-M3, EmbeddingGemma) whose input spans micro-batches, and other
    pooling would see only part of a long input."""
    if config.MODEL_FAMILY == "qwen3" and config.POOLING in ("auto", "last"):
        return {"n_ubatch": min(length, CPU_UBATCH)}
    return None


class ModelNotDownloaded(RuntimeError):
    """The embedding model's GGUF is not on this device, and the caller reads
    only: search never downloads it (ADR 0357)."""


def _model_file(download: bool) -> Path:
    """The GGUF of the configured model, downloaded first when ``download``
    allows it; otherwise ModelNotDownloaded when it is not here yet."""
    if not config.MODEL_FILE:
        raise ValueError(f"Set model.file to the GGUF file in {config.MODEL_NAME}")
    model_key = hashlib.sha256(f"{config.MODEL_NAME}@{config.MODEL_REVISION}".encode()).hexdigest()[:16]
    model_dir = config.get_data_dir() / "models" / "embeddings" / model_key
    if download:
        return Path(hf_hub_download(config.MODEL_NAME, config.MODEL_FILE, revision=config.MODEL_REVISION,
                                    local_dir=model_dir, token=config.hub_token()))
    # Where hf_hub_download puts the file. It moves a fresh download here
    # whole, but copies one the global hub cache holds onto this path in
    # place, so a reader can meet a partial file for a moment: the default
    # model then fails its checksum and records nothing (ADR 0358).
    path = model_dir / config.MODEL_FILE
    if not path.is_file():
        raise ModelNotDownloaded(
            f"The embedding model {config.MODEL_FILE} is not downloaded on this device, and search does not "
            "download it; storing a memory, `istaryo ingest` or `istaryo learn` does.")
    return path


def _load(download: bool = True):
    """The embedding model, loaded when this process does not hold it.
    Writers download a missing GGUF; readers (``download=False``) raise
    ModelNotDownloaded."""
    global _last_used
    with _lock:
        if _model is None:
            _load_model(download)
            if config.MODEL_IDLE_SECONDS:
                _free_later(_model, config.MODEL_IDLE_SECONDS)
        _last_used = time.monotonic()
        return _model


def _free_later(model, seconds: float) -> None:
    timer = threading.Timer(seconds, _free_if_idle, (model,))
    timer.name = "embedding-model-idle"
    timer.daemon = True  # It never keeps a finished command running.
    timer.start()


def _free_if_idle(model) -> None:
    """Free ``model`` when nothing embedded for ``model.idle_seconds``, else
    look again when that time is up. A call in progress holds the lock."""
    global _model
    with _lock:
        if _model is not model:
            return
        left = _last_used + config.MODEL_IDLE_SECONDS - time.monotonic()
        if left > 0:
            _free_later(model, left)
            return
        _model = None
        if mlx_runtime.enabled():
            model.close()
        else:
            from . import llama_runtime
            llama_runtime.free(model)


def _load_model(download: bool) -> None:
    """Load the model into this process. The caller holds ``_lock``."""
    global _model, _on_gpu, _specials
    if mlx_runtime.enabled():
        _model = mlx_runtime.EmbeddingModel(download=download)
        _on_gpu = _model.on_gpu
        if config.DEVICE == "gpu" and not _on_gpu:
            print("istaryo: MLX Metal is unavailable; embedding on the CPU", file=sys.stderr)
        _record_accelerator("MLX GPU (Apple Silicon)" if _on_gpu else "MLX CPU")
        return
    path = _model_file(download)
    from . import model_profiles as profiles
    if (config.MODEL_NAME, config.MODEL_REVISION, config.MODEL_FILE) == (profiles.EMBEDDING_REPO, profiles.EMBEDDING_REVISION, profiles.EMBEDDING_FILE):
        from .downloads import verify_once
        verify_once(path, profiles.EMBEDDING_SHA256)
    from . import llama_runtime
    length = config.MAX_SEQ_LENGTH
    # On the CPU a smaller micro-batch gives Qwen3 the same vectors with
    # about 1 GB less peak memory for a long input; on a GPU it shifts them
    # a little, so stored vectors keep the full one there (docs/evaluation/log.md).
    model, on_gpu = llama_runtime.load(
        str(path), 0 if config.DEVICE == "cpu" else -1, embedding=True, pooling_type=_pooling(),
        n_ctx=length, n_batch=length, n_ubatch=length, cpu_options=_cpu_options(length),
        n_threads=config.CPU_THREADS, n_threads_batch=config.CPU_THREADS)
    if config.DEVICE == "gpu" and not on_gpu:
        print("istaryo: model.device is gpu, but llama.cpp has no GPU here; embedding on the CPU", file=sys.stderr)
    _specials = len(model.tokenize(b"a")) - len(model.tokenize(b"a", add_bos=False))
    _on_gpu = on_gpu
    _model = model
    _record_accelerator(_llama_label(on_gpu))


def _llama_label(on_gpu: bool) -> str:
    """Where llama.cpp put the embedding model, in the doctor's words."""
    if not on_gpu:
        return "CPU"
    try:
        from . import llama_runtime
        gpu = llama_runtime.choose(str(config.GPU_DEVICE), llama_runtime.gpus())
    except Exception:
        gpu = None
    return f"GPU: {gpu.name}" if gpu else "GPU"


def _record_accelerator(label: str) -> None:
    """Tell agents where embeddings run (ADR 0436); never fails the load."""
    try:
        from . import platform_profile
        platform_profile.record_accelerator(label)
    except Exception:
        pass


def on_gpu() -> bool:
    """Whether embeddings run on a GPU. Loads the model."""
    _load()
    return _on_gpu


def _fit(model, text: str) -> str:
    """``text``, shortened from its end until its tokens and the tokenizer's
    special tokens fit ``model.seq_length``."""
    room = config.MAX_SEQ_LENGTH - _specials
    tokens = model.tokenize(text.encode("utf-8"), add_bos=False)
    cut = room
    while len(tokens) > room:
        # The text up to a cut can tokenize into more tokens than the cut
        # kept: cut deeper until it fits.
        text = model.detokenize(tokens[:cut]).decode("utf-8", "ignore")
        tokens = model.tokenize(text.encode("utf-8"), add_bos=False)
        cut -= 8
    return text


def _embed_raw(texts: list[str], *, download: bool = True) -> np.ndarray:
    """Embed texts into L2-normalized vectors (dimension per config.EMBEDDING_DIM)."""
    global _last_used
    with _lock:
        model = _load(download)
        if mlx_runtime.enabled():
            raw = model.embed(texts)
        else:
            raw = np.array(model.embed([_fit(model, text) for text in texts], normalize=False, truncate=False),
                           dtype=np.float32)
        _last_used = time.monotonic()
    if raw.ndim != 2 or len(raw) != len(texts):
        raise ValueError(f"Invalid embedding output {raw.shape} for {len(texts)} inputs")
    if config.MODEL_FAMILY == "qwen3" and 32 <= config.EMBEDDING_DIM <= raw.shape[-1]:
        raw = raw[:, :config.EMBEDDING_DIM]
    if raw.shape[-1] != config.EMBEDDING_DIM or not np.isfinite(raw).all():
        raise ValueError(f"Invalid embedding output {raw.shape}; expected ({len(texts)}, {config.EMBEDDING_DIM}) finite values")
    norms = np.linalg.norm(raw, axis=1, keepdims=True)
    if np.any(norms <= 1e-9):
        raise ValueError("Embedding model returned a zero vector")
    return raw / norms


def embed_document(text: str) -> list[float]:
    """Embed a document into a dense vector."""
    from .long_events import embedding_text
    return _embed_raw([embedding_text(text)[:_PRETRIM_CHARS]])[0].tolist()


# Query vectors this process embedded last, by embedding identity and text:
# paging through results (offset), the chat's searches and recall's steps ask
# for the same query again. 256 vectors of 1,024 float32 are about 1 MB.
QUERY_CACHE_SIZE = 256
_query_cache: OrderedDict[tuple[str, str], np.ndarray] = OrderedDict()


def embed_query(text: str) -> list[float]:
    """Embed a search query into a dense vector. Search reads only, so a
    model not downloaded yet raises ModelNotDownloaded (ADR 0357)."""
    query = text[:_PRETRIM_CHARS]
    if config.QUERY_INSTRUCTION:
        query = f"Instruct: {config.QUERY_INSTRUCTION}\nQuery: {query}"
    key = (config.embedding_identity(), query)
    with _lock:
        held = _query_cache.get(key)
        if held is not None:
            _query_cache.move_to_end(key)
            return held.tolist()
    vector = _embed_raw([query], download=False)[0]
    with _lock:
        _query_cache[key] = vector
        _query_cache.move_to_end(key)
        while len(_query_cache) > QUERY_CACHE_SIZE:
            _query_cache.popitem(last=False)
    return vector.tolist()


def default_batch_size() -> int:
    """Texts per embedding call: ``model.batch_size``, else 8 on a GPU, where
    llama.cpp packs them into one pass, and 1 on the CPU, so progress moves
    after every text."""
    return config.BATCH_SIZE or (8 if on_gpu() else 1)


def embed_documents_batch(texts: list[str], batch_size: int | None = None) -> list[list[float]]:
    """Embed documents in batches of similar length."""
    size = batch_size or default_batch_size()
    if size < 1:
        raise ValueError("Embedding batch size must be positive")
    # A long conversation tool event is embedded from its reduced view (ADR 0162).
    from .long_events import embedding_text
    pretrimmed = [embedding_text(t)[:_PRETRIM_CHARS] for t in texts]
    order = sorted(range(len(pretrimmed)), key=lambda i: len(pretrimmed[i]))
    vectors: list[list[float] | None] = [None] * len(pretrimmed)
    for start in range(0, len(order), size):
        indices = order[start:start + size]
        for index, vector in zip(indices, _embed_raw([pretrimmed[i] for i in indices])):
            vectors[index] = vector.tolist()
    return vectors  # type: ignore[return-value]
