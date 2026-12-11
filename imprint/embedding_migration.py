"""Re-embed stored payloads in place under the queue lock."""
from __future__ import annotations

import sys

from . import config, mlx_runtime

COMMAND = "reindex-embeddings"
_IDENTITY = "imprint_embedding_identity"
_CHECKPOINT = "imprint_embedding_migration"


def supported() -> bool:
    return (mlx_runtime.enabled()
            and (config.MODEL_NAME, config.MODEL_REVISION) == mlx_runtime.EMBEDDING
            and not config.MODEL_FILE and config.POOLING in ("auto", "last")
            and not config.QDRANT_NO_SPAWN and config.QDRANT_HOST in ("localhost", "127.0.0.1", "::1"))


def pending(info) -> bool:
    metadata = info.config.metadata or {}
    vectors = info.config.params.vectors
    dense = vectors.get(config.QDRANT_VECTOR_NAME) if isinstance(vectors, dict) else None
    checkpoint = metadata.get(_CHECKPOINT)
    source = config.embedding_identity(legacy_mlx=True)
    identity = metadata.get(_IDENTITY)
    interrupted = (isinstance(checkpoint, dict) and checkpoint.get("source") == source
                   and identity == f"reindexing:{checkpoint.get('target')}")
    return supported() and dense is not None and dense.size == config.EMBEDDING_DIM and (identity == source or interrupted)


def schedule() -> None:
    if not supported():
        return
    from . import qdrant_runner, queue, vectorstore

    if not qdrant_runner._storage_dir().is_dir():
        return
    client = vectorstore._get_client()
    collections = {item.name for item in client.get_collections().collections}
    for workspace in config.get_known_workspaces():
        name = config.collection_name(workspace)
        if name in collections and pending(client.get_collection(name)):
            queue.submit(COMMAND, {}, workspace)


def run() -> None:
    from qdrant_client import models
    from . import embeddings, progress, vectorstore

    if not supported():
        raise ValueError("This job migrates the default Qwen embedding profile to Apple Silicon MLX")
    client = vectorstore._get_client()
    name = config.collection_name()
    info = client.get_collection(name)
    metadata = dict(info.config.metadata or {})
    target = config.embedding_identity()
    if metadata.get(_IDENTITY) == target:
        return
    if not pending(info):
        raise ValueError(f"{name} has a different embedding profile. This job only migrates the matching Qwen GGUF profile.")
    checkpoint = metadata.get(_CHECKPOINT) or {}
    if checkpoint and checkpoint["target"] != target:
        raise ValueError("Restore the embedding settings used when this migration started")
    offset = checkpoint.get("offset")
    done = checkpoint.get("done", 0)
    total = client.count(name, exact=True).count
    # Gate old and new consumers before writing any vectors. A retry can
    # safely overwrite any batch written just before an interruption.
    source = config.embedding_identity(legacy_mlx=True)
    metadata[_IDENTITY] = f"reindexing:{target}"

    def save(next_checkpoint):
        metadata[_CHECKPOINT] = next_checkpoint
        if not client.update_collection(name, metadata=metadata):
            raise RuntimeError(f"Qdrant did not save migration progress for {name}")

    if not checkpoint:
        save({"source": source, "target": target, "offset": None, "done": 0})
    with progress.Task(COMMAND, phase="embedding", unit="memories", total=total) as task:
        task.update(done, stored=done)
        while True:
            points, next_offset = client.scroll(name, offset=offset, limit=32, with_payload=["content"],
                                                with_vectors=False)
            if points:
                vectors = embeddings.embed_documents_batch([point.payload["content"] for point in points])
                result = client.update_vectors(
                    name, [models.PointVectors(id=point.id, vector={config.QDRANT_VECTOR_NAME: vector})
                           for point, vector in zip(points, vectors, strict=True)],
                    wait=True, ordering=models.WriteOrdering.STRONG,
                )
                if result.status != models.UpdateStatus.COMPLETED:
                    raise RuntimeError(f"Qdrant did not finish writing vectors for {name}: {result.status}")
                done += len(points)
                task.update(done, stored=done)
            if next_offset is None:
                if done != total or client.count(name, exact=True).count != total:
                    raise RuntimeError(f"Point count changed during reindex of {name}. Restore the backup before retrying.")
                metadata[_IDENTITY] = target
                save(None)
                break
            offset = next_offset if isinstance(next_offset, int) else str(next_offset)
            save({"source": source, "target": target, "offset": offset, "done": done})
        task.finish(f"Reindexed {done} memories in {name}")


if __name__ == "__main__":
    from . import queue_lock

    descriptor = queue_lock.acquire(COMMAND, sys.argv[1], block=True)
    try:
        run()
    finally:
        queue_lock.release(descriptor)
