"""Embedding cache: compute every vector once, on whichever host is fastest.

Imprint embeds through ``imprint.embeddings._embed_raw``. The harness replaces
that one function, so every store and search path above it runs unchanged:

- ``collecting()``: returns deterministic stand-in vectors and records each
  text, so a dry run lists exactly the texts the real run will embed.
- ``cached(cache)``: serves vectors from the cache by the sha256 of the text,
  and embeds a text the cache lacks with the real model, counting it.

``python -m evals.memory.vectors embed TEXTS OUT`` computes a cache from a
collected text list with this checkout's Imprint code on the local llama.cpp
(the Windows install's Vulkan build on the GPU, for example). Vectors are
stored as float16; the harness re-normalizes them.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import sys
import time
from pathlib import Path

import numpy as np


def key(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


class Cache:
    def __init__(self, keys: list[str], matrix: np.ndarray, meta: dict | None = None):
        self.index = {k: i for i, k in enumerate(keys)}
        self.matrix = matrix
        self.meta = meta or {}
        self.misses = 0

    @classmethod
    def load(cls, *directories: Path) -> 'Cache':
        """One cache, or several searched together (a later one adds texts an earlier one lacks)."""
        keys, matrices, metas = [], [], []
        for directory in map(Path, directories):
            keys += json.loads((directory / 'keys.json').read_text())
            matrices.append(np.load(directory / 'vectors.npy', mmap_mode='r'))
            metas.append(json.loads((directory / 'meta.json').read_text()) if (directory / 'meta.json').exists() else {})
        matrix = matrices[0] if len(matrices) == 1 else np.concatenate(matrices)
        return cls(keys, matrix, metas[0] if len(metas) == 1 else {'parts': metas})

    def get(self, text: str):
        row = self.index.get(key(text))
        return None if row is None else np.asarray(self.matrix[row], dtype=np.float32)


def _unit(rows: np.ndarray) -> np.ndarray:
    return rows / np.linalg.norm(rows, axis=1, keepdims=True)


def stand_in(text: str, dim: int) -> np.ndarray:
    seed = int(key(text)[:8], 16)
    return _unit(np.random.default_rng(seed).standard_normal((1, dim)).astype(np.float32))[0]


@contextlib.contextmanager
def collecting(sink: set):
    from imprint import config, embeddings
    original = embeddings._embed_raw

    def fake(texts, download=True):
        sink.update(texts)
        return np.stack([stand_in(text, config.EMBEDDING_DIM) for text in texts])
    embeddings._embed_raw = fake
    try:
        yield
    finally:
        embeddings._embed_raw = original


@contextlib.contextmanager
def cached(cache: Cache):
    from imprint import embeddings
    original = embeddings._embed_raw

    def served(texts, download=True):
        rows = [cache.get(text) for text in texts]
        missing = [i for i, row in enumerate(rows) if row is None]
        if missing:
            cache.misses += len(missing)
            for i, vector in zip(missing, original([texts[i] for i in missing])):
                rows[i] = vector
        return _unit(np.stack(rows).astype(np.float32))
    embeddings._embed_raw = served
    try:
        yield
    finally:
        embeddings._embed_raw = original


def embed(texts_path: Path, out: Path, batch: int = 32) -> dict:
    """Embed every text in ``texts_path`` (JSON list) into ``out`` with the real model."""
    from imprint import config, embeddings
    texts = json.loads(Path(texts_path).read_text(encoding='utf-8'))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
    matrix = np.zeros((len(texts), config.EMBEDDING_DIM), dtype=np.float16)
    started, done = time.perf_counter(), 0
    for start in range(0, len(order), batch):
        chunk = order[start:start + batch]
        matrix[chunk] = embeddings._embed_raw([texts[i] for i in chunk]).astype(np.float16)
        done += len(chunk)
        if start // batch % 50 == 0:
            rate = done / (time.perf_counter() - started)
            print(f'{done}/{len(texts)} texts, {rate:.1f}/s', file=sys.stderr, flush=True)
    seconds = time.perf_counter() - started
    np.save(out / 'vectors.npy', matrix)
    (out / 'keys.json').write_text(json.dumps([key(t) for t in texts]))
    import llama_cpp
    meta = {'texts': len(texts), 'seconds': round(seconds, 1), 'model': config.MODEL_NAME, 'file': config.MODEL_FILE,
            'revision': config.MODEL_REVISION, 'dim': config.EMBEDDING_DIM, 'seq_length': config.MAX_SEQ_LENGTH,
            'on_gpu': embeddings.on_gpu(), 'llama_cpp': llama_cpp.__version__, 'batch': batch,
            'chars': sum(map(len, texts)), 'platform': sys.platform}
    (out / 'meta.json').write_text(json.dumps(meta, indent=2))
    return meta


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    e = sub.add_parser('embed')
    e.add_argument('texts')
    e.add_argument('out')
    e.add_argument('--batch', type=int, default=32)
    args = parser.parse_args()
    print(json.dumps(embed(Path(args.texts), Path(args.out), args.batch), indent=2))


if __name__ == '__main__':
    main()
