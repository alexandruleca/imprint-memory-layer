"""Qdrant-backed vector store.

Talks over HTTP to the local Qdrant server that qdrant_runner auto-spawns, so
the MCP server, hooks and ingest share one store (ADR 0063).

Collection schema:
  - vector: named "dense", f32[EMBEDDING_DIM], cosine distance
  - payload: {content, project, type, tags, source, chunk_index, source_mtime,
              timestamp}
    where tags = {lang, layer, kind, domain: [...], topics: [...]}
    with vector_identity and vector_provisional while provisional, and
    received_identity and received_vector for the copy kept by upkeep
  - payload indexes on project, type, source, source_mtime, timestamp,
    tags.lang, tags.domain (keyword list), tags.topics (keyword list),
    tag_pending and vector_provisional (bool)

Public API (kept stable for callers):
  store, store_batch, search, delete, delete_by_source, get_source_mtimes,
  recent, recent_ordered, facet_counts, status, _get_existing_ids
"""

from __future__ import annotations

import atexit
import base64
import gc
import hashlib
import json
import logging
import math
import os
import shutil
import struct
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Iterable

from qdrant_client import QdrantClient, models as qm
from qdrant_client.http.exceptions import UnexpectedResponse

from .source_memory import SPAN_FIELDS
from . import config, embeddings, imprint_graph, qdrant_runner, device

_client: QdrantClient | None = None
_collections_ready: set[str] = set()
_id_caches: dict[str, set[str]] = {}
_cache_lock = threading.Lock()

_inserts_since_compact = 0
_COMPACT_EVERY = int(os.environ.get("IMPRINT_COMPACT_EVERY", "500"))
_SCAN_BATCH = int(os.environ.get("IMPRINT_SCAN_BATCH", "2000"))


class EmbeddingProfileError(ValueError):
    """A collection needs an explicit rebuild under the configured encoder.

    Keep this distinct from unexpected storage errors so the dashboard can
    explain the compatibility conflict without suggesting another API start.
    The rejection policy is defined by ADR 0010 and ADR 0086.
    """

    def __init__(self, collection: str, message: str):
        super().__init__(message)
        self.collection = collection


class CollectionUnavailableError(RuntimeError):
    """Qdrant does not list a collection whose files are in the storage
    Imprint runs it on. Qdrant skips a collection it cannot load, and
    creating one of the same name would replace its directory, so Imprint
    stops instead (docs/evaluation/reliability.md), unless the folder never
    held a point (``_never_written``)."""

    def __init__(self, collection: str, path: Path):
        super().__init__(
            f"Qdrant did not load collection {collection!r}, but its files are at {path}. "
            f"Istaryo will not create a new one over them. Check {qdrant_runner._log_file()} "
            "for why Qdrant skipped it. Stop Qdrant (`istaryo server stop`), move that folder "
            "under data/qdrant_set_aside, start Qdrant again, then for notes run "
            "`istaryo restore --notes --apply`.")
        self.collection = collection
        self.path = path


def _unloaded_on_disk(collection: str) -> Path | None:
    """The folder of a collection Qdrant did not list, when it is in the
    storage of the Qdrant Imprint runs; never for a remote server."""
    if qdrant_runner.DISABLE_SPAWN:
        return None
    path = qdrant_runner._storage_dir() / "collections" / collection
    return path if path.exists() else None


def _never_written(path: Path) -> bool:
    """Whether a collection folder Qdrant skipped never held a point. Qdrant
    logs a write in its shard's WAL before acknowledging it, and a segment
    holding points has its segment.json; a creation cut short (Qdrant died
    under a file-size limit) leaves neither."""
    return not any(path.glob("*/wal/*")) and not any(path.glob("*/segments/*/segment.json"))


def _set_aside(path: Path) -> Path:
    """Move a collection folder out of Qdrant's storage, kept for inspection."""
    target = path.parents[2] / "qdrant_set_aside" / f"{path.name}-{time.strftime('%Y%m%d-%H%M%S')}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(path), str(target))
    logging.getLogger(__name__).warning(
        "Qdrant skipped collection %r, whose creation stopped before it held anything: "
        "its folder is now %s, and Istaryo creates the collection again", path.name, target)
    return target


# ── Client + schema ─────────────────────────────────────────────
def _get_client() -> QdrantClient:
    """Connect to the local Qdrant server. The runner auto-spawns it
    (downloading the binary on first use) if nothing is listening on the
    configured host:port. HTTP server mode supports unlimited concurrent
    clients, so MCP + CLI ingest + hooks coexist without lock contention.

    To use a managed/remote server instead, set IMPRINT_QDRANT_HOST and
    IMPRINT_QDRANT_NO_SPAWN=1 to skip the auto-spawn.
    """
    global _client
    if _client is not None:
        return _client
    _client = qdrant_runner.client(timeout=30.0)
    return _client


def _close_client() -> None:
    """Close Qdrant client deterministically at interpreter exit. Without
    this, QdrantClient.__del__ fires during shutdown when sys.meta_path is
    already None and prints a noisy ImportError traceback."""
    global _client
    if _client is None:
        return
    try:
        _client.close()
    except Exception:
        pass
    _client = None
    _collections_ready.clear()
    _id_caches.clear()


atexit.register(_close_client)


def release_idle_client(after_seconds: float = 30.0) -> None:
    """Compatibility no-op for the retired embedded-client idle timer.

    HTTP clients hold no embedded database lock. A timer can expire while a
    caller retains the client across slow model loading/inference, breaking its
    subsequent read or durable write. Keep the pool until explicit cleanup or
    interpreter exit instead. ``after_seconds`` is ignored.
    """


def _resolve_collection(workspace: str | None = None) -> str:
    """Return collection name for the given (or active) workspace."""
    return config.collection_name(workspace)


def _ensure_collection(workspace: str | None = None) -> tuple[QdrantClient, str]:
    coll = _resolve_collection(workspace)
    client = _get_client()
    with _cache_lock:
        if coll in _collections_ready:
            return client, coll

    with qdrant_runner.creating_collections():
        if coll not in {c.name for c in client.get_collections().collections}:
            unloaded = _unloaded_on_disk(coll)
            if unloaded is not None:
                if not _never_written(unloaded):
                    raise CollectionUnavailableError(coll, unloaded)
                _set_aside(unloaded)
            client.create_collection(
                collection_name=coll,
                vectors_config={
                    config.QDRANT_VECTOR_NAME: qm.VectorParams(
                        size=config.EMBEDDING_DIM,
                        distance=qm.Distance.COSINE,
                        on_disk=True,
                    )
                },
                quantization_config=qm.ScalarQuantization(
                    scalar=qm.ScalarQuantizationConfig(
                        type=qm.ScalarType.INT8,
                        always_ram=True,
                    )
                ),
                on_disk_payload=True,
                hnsw_config=qm.HnswConfigDiff(m=16, ef_construct=128),
                metadata={"imprint_embedding_identity": config.embedding_identity()},
            )

    info = client.get_collection(coll)
    vectors = info.config.params.vectors
    dense = vectors.get(config.QDRANT_VECTOR_NAME) if isinstance(vectors, dict) else None
    identity = (info.config.metadata or {}).get("imprint_embedding_identity")
    if dense is None or dense.size != config.EMBEDDING_DIM or (identity and identity != config.embedding_identity()):
        from . import embedding_migration
        if embedding_migration.pending(info):
            raise EmbeddingProfileError(coll, f"Workspace collection {coll!r} needs its MLX embeddings. "
                                        "Open the dashboard to start reindexing and check progress in Queue.")
        raise EmbeddingProfileError(coll, f"Embedding profile mismatch for collection {coll!r}. Create a new workspace and reindex your sources; --force cannot change a collection's embedding profile. See docs/embeddings.md.")
    if not identity:
        if client.count(coll, exact=True).count:
            raise EmbeddingProfileError(coll, f"Collection {coll!r} has unversioned embeddings. Create a new workspace and reindex, or back up and explicitly wipe this workspace before rebuilding. See docs/embeddings.md.")
        client.update_collection(coll, metadata={**(info.config.metadata or {}), "imprint_embedding_identity": config.embedding_identity()})

    # Payload indexes — server mode honors these and uses them to skip
    # full payload scans on filtered queries. Big speedup for tag-narrow
    # searches (lang/domain/etc) once the collection grows past ~10k pts.
    # create_payload_index is idempotent in Qdrant, safe to call every init.
    for field, kind in [
        ("project", qm.PayloadSchemaType.KEYWORD),
        ("related_projects", qm.PayloadSchemaType.KEYWORD),
        ("type", qm.PayloadSchemaType.KEYWORD),
        ("source", qm.PayloadSchemaType.KEYWORD),
        ("source_type", qm.PayloadSchemaType.KEYWORD),
        ("source_url", qm.PayloadSchemaType.KEYWORD),
        ("source_mtime", qm.PayloadSchemaType.FLOAT),
        ("content", qm.TextIndexParams(type="text", tokenizer=qm.TokenizerType.WORD, lowercase=True)),
        ("tags.lang", qm.PayloadSchemaType.KEYWORD),
        ("tags.layer", qm.PayloadSchemaType.KEYWORD),
        ("tags.kind", qm.PayloadSchemaType.KEYWORD),
        ("tags.domain", qm.PayloadSchemaType.KEYWORD),
        ("tags.topics", qm.PayloadSchemaType.KEYWORD),
        ("timestamp", qm.PayloadSchemaType.FLOAT),
        # The background tagging backlog (ADR 0067): counted and scanned by it.
        ("tag_pending", qm.PayloadSchemaType.BOOL),
        ("vector_provisional", qm.PayloadSchemaType.BOOL),
    ]:
        try:
            client.create_payload_index(
                collection_name=coll,
                field_name=field,
                field_schema=kind,
            )
        except Exception:
            pass

    with _cache_lock:
        _collections_ready.add(coll)
    return client, coll


# ── ID + WAL helpers ────────────────────────────────────────────
def _make_id(content: str, project: str = "", source: str = "", chunk_index: int | None = None) -> str:
    """Version 2 identity includes full content and optional chunk position.

    Existing IDs remain readable; replacing a source retires its legacy IDs.
    """
    key = json.dumps([project, source, content.strip(), chunk_index], ensure_ascii=False)
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def relabeled_id(memory_id: str, record: dict, **changes) -> str:
    """The logical ID ``memory_id`` takes when its record's ``project`` or
    ``content`` changes (a move, a redaction). A note stored without a
    position keeps that form."""
    content, project, source = record.get("content", ""), record.get("project", ""), record.get("source", "")
    new = {"content": content, "project": project, **changes}
    if memory_id == _make_id(content, project, source):
        return _make_id(new["content"], new["project"], source)
    return _make_id(new["content"], new["project"], source, record.get("chunk_index"))


def _position(record: dict) -> tuple:
    """Where a memory sits: its versions differ only in redaction (ADR 0060)."""
    return record.get("project", ""), record.get("source", ""), int(record.get("chunk_index") or 0)


def _stored_versions(client, coll: str, records: list[dict], *, redacted_only: bool) -> dict[tuple, list]:
    """Stored memories at the records' positions, by position."""
    if not records:
        return {}
    must = [qm.FieldCondition(key="project", match=qm.MatchAny(any=sorted({r.get("project", "") for r in records}))),
            qm.FieldCondition(key="source", match=qm.MatchAny(any=sorted({r.get("source", "") for r in records})))]
    if redacted_only:
        must.append(qm.FieldCondition(key="content", match=qm.MatchText(text="REDACTED")))
    wanted, found, offset = {_position(r) for r in records}, {}, None
    while True:
        points, offset = client.scroll(collection_name=coll, scroll_filter=qm.Filter(must=must), limit=_SCAN_BATCH,
                                       offset=offset, with_payload=["_mid", "content", "project", "source", "chunk_index"],
                                       with_vectors=False)
        for point in points:
            if _position(point.payload or {}) in wanted:
                found.setdefault(_position(point.payload), []).append(point)
        if offset is None:
            return found


def _redacted(records: list[dict], workspace: str, filtered: list[bool] | None = None) -> list[dict]:
    """Records with their secrets replaced, before anything derives from
    their content (ADR 0060). A record takes the content of the most redacted
    version of itself this workspace holds or receives with it, so a stricter
    device's redaction wins here too and a looser copy is never stored. A
    source chunk's prefix is derived context, not source text (ADR 0081):
    only the text after it is redacted. ``filtered``: the records the
    Privacy Filter has already gone over (ADR 0122)."""
    from .redaction import kinds, redact_all, redacted, supersedes
    prefixes = [r.get("source_prefix", "") for r in records]
    texts = [r["content"][len(prefix):] for r, prefix in zip(records, prefixes)]
    texts = redact_all(texts, filtered) if filtered and any(filtered) else redact_all(texts)
    records = [{**r, "content": prefix + text} for r, prefix, text in zip(records, prefixes, texts)]
    client, coll = _ensure_collection(workspace)
    versions = {position: [(p.payload or {}).get("content", "") for p in points] for position, points in
                _stored_versions(client, coll, records, redacted_only=True).items()}
    for record in records:
        if redacted(record["content"]):
            versions.setdefault(_position(record), []).append(record["content"])
    out = []
    for record in records:
        stricter = [text for text in versions.get(_position(record), []) if supersedes(text, record["content"])]
        # The maximal versions; incomparable ones are ordered by redaction count.
        stricter = [text for text in stricter if not any(supersedes(other, text) for other in stricter)]
        out.append({**record, "content": min(stricter, key=lambda text: (-sum(kinds(text).values()), text))}
                   if stricter else record)
    return out


def _retire_superseded(client, coll: str, records: list[dict], workspace: str) -> None:
    """Delete the stored versions that stored ``records`` redact further."""
    from .redaction import redacted, supersedes
    records = [r for r in records if redacted(r["content"])]
    retired = [point for position, points in _stored_versions(client, coll, records, redacted_only=False).items()
               for point in points
               if any(_position(r) == position and supersedes(r["content"], (point.payload or {}).get("content", ""))
                      for r in records)]
    if retired:
        from . import note_journal
        from .workspace_policy import write_guard
        with write_guard([], workspace):
            note_journal.forget([(point.payload or {}).get('_mid', '') for point in retired], workspace)
            client.delete(collection_name=coll, points_selector=qm.PointIdsList(points=[point.id for point in retired]),
                          wait=True)
        with _cache_lock:
            _id_caches.pop(coll, None)
        _wal_log("supersede", workspace=workspace, count=len(retired))


def _point_uuid(memory_id: str) -> str:
    """Qdrant point ids must be uuid or unsigned int. Convert our 16-hex id
    deterministically to a uuid5 so the same logical id always maps to the
    same point."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"imprint::{memory_id}"))


def _wal_log(operation: str, workspace: str | None = None, **kwargs) -> None:
    wal_path = config.wal_path(workspace)
    entry = {"ts": time.time(), "op": operation, **kwargs}
    try:
        with open(wal_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def _normalize_tags(tags) -> dict:
    """Accept either legacy comma-string or new structured dict. Return the
    canonical dict shape so payload filters work regardless of caller."""
    if isinstance(tags, dict):
        out = {
            "lang": tags.get("lang", "") or "",
            "layer": tags.get("layer", "") or "",
            "kind": tags.get("kind", "") or "",
            "domain": list(tags.get("domain") or []),
            "topics": list(tags.get("topics") or []),
        }
        return out
    if isinstance(tags, str) and tags:
        return {
            "lang": "",
            "layer": "",
            "kind": "",
            "domain": [t.strip() for t in tags.split(",") if t.strip()],
            "topics": [],
        }
    return {"lang": "", "layer": "", "kind": "", "domain": [], "topics": []}


# ── Existing-id cache ───────────────────────────────────────────
def _get_existing_ids(workspace: str | None = None) -> set[str]:
    coll = _resolve_collection(workspace)
    with _cache_lock:
        if coll in _id_caches:
            return _id_caches[coll]
    # Build locally, then atomically swap in to avoid partial visibility.
    client, coll = _ensure_collection(workspace)
    local_cache: set[str] = set()
    offset = None
    try:
        while True:
            points, offset = client.scroll(
                collection_name=coll,
                limit=_SCAN_BATCH,
                offset=offset,
                with_payload=["_mid"],
                with_vectors=False,
            )
            for p in points:
                mid = (p.payload or {}).get("_mid")
                if mid:
                    local_cache.add(mid)
            if offset is None:
                break
    except Exception:
        pass
    with _cache_lock:
        # Another thread may have populated it already — use first writer wins.
        if coll not in _id_caches:
            _id_caches[coll] = local_cache
        return _id_caches[coll]


def _live_existing_ids(client, collection: str, memory_ids: Iterable[str]) -> set[str]:
    """Check requested IDs, avoiding stale process caches and whole-index scans."""
    requested = list(dict.fromkeys(memory_ids))
    existing = set()
    for start in range(0, len(requested), 256):
        points = client.retrieve(collection_name=collection,
                                 ids=[_point_uuid(mid) for mid in requested[start:start + 256]],
                                 with_payload=["_mid"], with_vectors=False)
        existing.update(point.payload["_mid"] for point in points if point.payload and point.payload.get("_mid"))
    return existing


def _journal_existing_notes(client, collection: str, memory_ids: Iterable[str], workspace: str | None) -> None:
    """Repair a journal write on retry without reconstructing the stored payload."""
    from . import note_journal
    from .workspace_policy import write_guard
    missing = note_journal.unrecorded(memory_ids, workspace)
    if not missing:
        return
    with write_guard([], workspace):
        for start in range(0, len(missing), 256):
            points = client.retrieve(collection_name=collection,
                                     ids=[_point_uuid(mid) for mid in missing[start:start + 256]],
                                     with_payload=True, with_vectors=False)
            note_journal.upsert((point.payload or {} for point in points), workspace)


def _tagged_at(client, collection: str, memory_ids: Iterable[str]) -> dict[str, float]:
    """The classification stamp of each requested memory that exists (0 when
    it was never tagged after creation)."""
    requested = list(dict.fromkeys(memory_ids))
    stamps = {}
    for start in range(0, len(requested), 256):
        points = client.retrieve(collection_name=collection,
                                 ids=[_point_uuid(mid) for mid in requested[start:start + 256]],
                                 with_payload=["_mid", "tagged_at"], with_vectors=False)
        stamps.update((point.payload["_mid"], float(point.payload.get("tagged_at") or 0))
                      for point in points if point.payload and point.payload.get("_mid"))
    return stamps


def set_classifications(client, collection: str, updates: list[tuple[str, dict, str]],
                        workspace: str | None = None) -> None:
    """Store tags, and an LLM type when there is one, from tagging existing points.

    ``tagged_at`` moves past both now and the stamp it replaces, so this
    classification supersedes the previous one in every synced copy whatever
    the devices' clocks say (ADR 0051). The memory leaves the tagging backlog
    in the same write (ADR 0067).
    """
    if not updates:
        return
    previous = {}
    mids = {}
    ids = [point_id for point_id, _, _ in updates]
    for start in range(0, len(ids), 256):
        for point in client.retrieve(collection_name=collection, ids=ids[start:start + 256],
                                     with_payload=["_mid", "tagged_at"], with_vectors=False):
            previous[str(point.id)] = float((point.payload or {}).get("tagged_at") or 0)
            if (point.payload or {}).get('_mid'):
                mids[str(point.id)] = point.payload['_mid']
    now = time.time()
    from . import note_journal
    for point_id, tags, kind in updates:
        payload: dict = {"tags": _normalize_tags(tags), "tagged_at": max(now, previous.get(str(point_id), 0.0) + 0.001),
                         "tag_pending": False}
        if kind:
            payload["type"] = kind
            payload["llm_tagged"] = True
        client.set_payload(collection_name=collection, payload=payload, points=[point_id])
        mid = mids.get(str(point_id))
        if mid:
            note_journal.patch(mid, payload, workspace)


def _classification(record: dict) -> dict:
    """The synced classification of a received record (ADR 0051). A memory
    another device classified leaves this device's tagging backlog (ADR 0067)."""
    return {"tags": _normalize_tags(record.get("tags")), "type": record.get("type", ""),
            "llm_tagged": bool(record.get("llm_tagged", False)), "tagged_at": float(record["tagged_at"]),
            "tag_pending": False}


# ── store / store_batch ─────────────────────────────────────────
def store(
    content: str,
    project: str = "",
    type: str = "",
    tags="",
    source: str = "",
    chunk_index: int = 0,
    source_mtime: float = 0.0,
    source_type: str = "",
    source_url: str = "",
    doc_metadata: dict | None = None,
    etag: str = "",
    last_modified: str = "",
    source_path: str = "",
    workspace: str | None = None,
    tag_pending: bool = False,
    *,
    origin: str = "agent-store",
) -> str:
    """Store a single memory. Returns the 16-hex logical id.

    ``tag_pending`` puts the memory on the background LLM tagging backlog
    (ADR 0067); storing paths that defer LLM tagging set it.
    ``origin`` is the write path (ADR 0372): only Imprint callers set it;
    MCP/chat keep the default ``agent-store`` and cannot change it through
    source metadata.

    New optional fields for document/URL ingestion:
        source_type: "file" | "url" | "ocr" | "" (legacy)
        source_url:  original URL when ingested from http(s)
        doc_metadata: flat dict (title/author/page_count/etc)
        etag / last_modified: HTTP cache headers for URL refresh
    """
    from .workspace_policy import check_records, workspace_name
    workspace = workspace_name(workspace)
    check_records([{'source': source, 'source_path': source_path}], workspace)
    from .projects import place
    placed = place([{'project': project, 'source': source}], workspace)[0]
    project = placed['project']
    note = {"content": content, "project": project, "source": source, "chunk_index": chunk_index}
    content = _redacted([note], workspace)[0]["content"]
    client, coll = _ensure_collection(workspace)
    memory_id = _make_id(content, project, source)
    if memory_id in _live_existing_ids(client, coll, [memory_id]):
        _journal_existing_notes(client, coll, [memory_id], workspace)
        _retire_superseded(client, coll, [{**note, "content": content}], workspace)
        return memory_id

    _wal_log("store", workspace=workspace, id=memory_id, project=project, source=source, type=type)

    vector = embeddings.embed_document(content)
    from . import device, origin as write_origin
    stamped = origin if origin in write_origin.ORIGINS else 'agent-store'
    payload = {
        "_mid": memory_id,
        "content": content,
        "project": project,
        "origin_project": placed["origin_project"],
        "related_projects": placed['related_projects'],
        "type": type,
        "tags": _normalize_tags(tags),
        "source": source,
        "source_path": source_path,
        "source_type": source_type,
        "source_url": source_url,
        "doc_metadata": dict(doc_metadata) if doc_metadata else {},
        "etag": etag,
        "last_modified": last_modified,
        "chunk_index": chunk_index,
        "source_mtime": source_mtime,
        "timestamp": time.time(),
        "origin": stamped,
        **({"tag_pending": True} if tag_pending else {}),
    }
    payload = device.prepare(payload)
    _persist_points(client, coll, [
            qm.PointStruct(
                id=_point_uuid(memory_id),
                vector={config.QDRANT_VECTOR_NAME: vector},
                payload=payload,
            )
        ], workspace)
    with _cache_lock:
        _id_caches.pop(coll, None)
    _retire_superseded(client, coll, [payload], workspace)
    return memory_id


# Qdrant caps inbound JSON at 32 MB by default. Target ~14 MB so we have
# generous headroom for JSON-encoding overhead (floats serialize to ~16B
# each; content gets escape-char bloat; metadata dict keys repeat per point).
_MAX_UPSERT_BYTES = 14 * 1024 * 1024


def _point_size_estimate(p: qm.PointStruct) -> int:
    payload = getattr(p, "payload", None) or {}
    content = payload.get("content") or ""
    # JSON-escape inflates UTF-8 content by ~20%.
    content_bytes = int(len(content.encode("utf-8", errors="ignore")) * 1.2)
    # Each float serializes to ~16 bytes in JSON (digits + comma).
    vec_bytes = 0
    try:
        vec_map = p.vector if isinstance(p.vector, dict) else {"_": p.vector}
        for v in vec_map.values():
            vec_bytes += len(v) * 16
    except Exception:
        pass
    # Payload keys + doc_metadata + tags dict + timestamps.
    meta_bytes = 3072
    return content_bytes + vec_bytes + meta_bytes


def _upsert_chunked(client, coll: str, points: list, workspace: str) -> None:
    """Upsert points in size-bounded sub-batches so we stay under Qdrant's
    32 MB per-request payload limit."""
    def flush(batch):
        client.upsert(collection_name=coll, points=batch, wait=True)
        # A later batch or journal write can fail. Schedule each successful
        # import here, including copies into another workspace.
        if any((point.payload or {}).get("vector_provisional") for point in batch):
            from . import upkeep
            upkeep.received_provisional(workspace)

    batch: list = []
    size = 0
    for p in points:
        est = _point_size_estimate(p)
        if batch and (size + est) > _MAX_UPSERT_BYTES:
            flush(batch)
            batch = []
            size = 0
        batch.append(p)
        size += est
    if batch:
        flush(batch)


def _persist_points(client, coll, points, workspace):
    from . import note_journal
    from .workspace_policy import write_guard
    payloads = [point.payload or {} for point in points]
    with write_guard(payloads, workspace):
        _upsert_chunked(client, coll, points, workspace)
        note_journal.upsert(payloads, workspace)


PROVISIONAL_MARKERS = ["vector_provisional", "vector_identity"]
RECEIVED_FIELDS = ["received_vector", "received_identity"]
PROVISIONAL_FIELDS = [*PROVISIONAL_MARKERS, *RECEIVED_FIELDS]
_SEARCH_PAYLOAD = qm.PayloadSelectorExclude(exclude=RECEIVED_FIELDS)


def provisional_filter() -> qm.Filter:
    return qm.Filter(must=[qm.FieldCondition(key="vector_provisional", match=qm.MatchValue(value=True))])


def local_vector_payload(payload: dict) -> dict:
    """A copied payload whose vector has been recomputed here."""
    return {key: value for key, value in payload.items() if key not in PROVISIONAL_FIELDS}


# While Qdrant replaces the searchable vector it can belong to either
# runtime. No peer can mistake this label for its own (ADR 0437).
REEMBEDDING = "re-embedding"


def received_vector(encoded: object) -> list[float] | None:
    """Decode a saved vector for sync, or return None if it is missing or damaged."""
    if not isinstance(encoded, str):
        return None
    try:
        vector = struct.unpack(f"<{config.EMBEDDING_DIM}e", base64.b64decode(encoded, validate=True))
    except (ValueError, struct.error):
        return None
    return list(vector) if all(map(math.isfinite, vector)) else None


def _keep_received_vectors(client, coll: str, points: list) -> set[str | int]:
    """Save provisional sibling vectors and return the IDs whose saved copies must survive cleanup."""
    sibling = config.sibling_identity()
    kept = set()
    if sibling is None:
        return kept
    operations = []
    for point in points:
        payload = point.payload
        if payload.get("vector_provisional") is not True:
            continue
        identity = payload.get("vector_identity")
        if identity == REEMBEDDING and payload.get("received_identity") == sibling and payload.get("received_vector"):
            # Retrying after either write. The dense vector may already be
            # ours, so never recapture it under the saved identity.
            kept.add(point.id)
        elif identity == sibling and point.vector:
            vector = point.vector[config.QDRANT_VECTOR_NAME]
            packed = struct.pack(f"<{config.EMBEDDING_DIM}e", *vector)
            # Save both fields in the same point update that relabels the
            # dense vector, before replacing it. Even a partial batch leaves
            # each original either still labelled or safely saved (ADR 0439).
            operations.append(qm.SetPayloadOperation(set_payload=qm.SetPayload(points=[point.id], payload={
                "received_vector": base64.b64encode(packed).decode("ascii"),
                "received_identity": identity, "vector_identity": REEMBEDDING,
            })))
            kept.add(point.id)
    if operations:
        results = client.batch_update_points(coll, operations, wait=True, ordering=qm.WriteOrdering.STRONG)
        if len(results) != len(operations) or any(r.status != qm.UpdateStatus.COMPLETED for r in results):
            raise RuntimeError(f"Qdrant did not finish saving received vectors for {coll}")
    return kept


def reembed_points(client, coll: str, points: list, *, keep_received: bool = True) -> None:
    """Replace vectors in place. Upkeep supplies dense vectors to keep for sync."""
    vectors = embeddings.embed_documents_batch([point.payload["content"] for point in points])
    kept = _keep_received_vectors(client, coll, points) if keep_received else set()
    marked = [point.id for point in points
              if point.id not in kept and any(key in point.payload for key in PROVISIONAL_FIELDS)]
    if marked:
        result = client.set_payload(coll, {"vector_identity": REEMBEDDING}, marked, wait=True,
                                    ordering=qm.WriteOrdering.STRONG)
        if result.status != qm.UpdateStatus.COMPLETED:
            raise RuntimeError(f"Qdrant did not finish marking vectors for {coll}: {result.status}")
    result = client.update_vectors(
        coll, [qm.PointVectors(id=point.id, vector={config.QDRANT_VECTOR_NAME: vector})
               for point, vector in zip(points, vectors, strict=True)],
        wait=True, ordering=qm.WriteOrdering.STRONG,
    )
    if result.status != qm.UpdateStatus.COMPLETED:
        raise RuntimeError(f"Qdrant did not finish writing vectors for {coll}: {result.status}")
    for ids, fields in ((list(kept), PROVISIONAL_MARKERS), (marked, PROVISIONAL_FIELDS)):
        if not ids:
            continue
        result = client.delete_payload(coll, fields, ids, wait=True, ordering=qm.WriteOrdering.STRONG)
        if result.status != qm.UpdateStatus.COMPLETED:
            raise RuntimeError(f"Qdrant did not finish clearing vector markers for {coll}: {result.status}")


def store_batch(records: list[dict], workspace: str | None = None, *, force: bool = False, imported: bool = False) -> tuple[int, int]:
    """Store many records with one embed pass. Skips duplicates by logical id.

    Each record: {content, project?, type?, tags?, source?, chunk_index?,
                  source_mtime?}. tags may be dict or comma-string.
    Secrets in the content are redacted first (ADR 0060).
    Returns (inserted, skipped).
    """
    from .workspace_policy import workspace_name
    from .projects import place
    workspace = workspace_name(workspace)
    return _store_redacted(_redacted(place(records, workspace), workspace), workspace, force=force, imported=imported)


def _store_redacted(records: list[dict], workspace: str | None, *, force: bool = False,
                    imported: bool = False) -> tuple[int, int]:
    from .workspace_policy import check_records, workspace_name
    workspace = workspace_name(workspace)
    from . import device
    records = [device.prepare(record, imported=imported) for record in records]
    check_records(records, workspace)
    from .projects import place
    records = place(records, workspace)
    client, coll = _ensure_collection(workspace)
    existing = set() if force else _live_existing_ids(client, coll, (
        _make_id(r["content"], r.get("project", ""), r.get("source", ""), r.get("chunk_index"))
        for r in records))

    new_records = []
    existing_notes = []
    pending_ids = set()
    for r in records:
        mid = _make_id(r["content"], r.get("project", ""), r.get("source", ""), r.get("chunk_index"))
        if mid in existing:
            if "source_format" not in r:
                existing_notes.append(mid)
        elif mid not in pending_ids:
            pending_ids.add(mid)
            new_records.append({**r, "_mid": mid})

    _journal_existing_notes(client, coll, existing_notes, workspace)
    if not new_records:
        _retire_superseded(client, coll, records, workspace)
        return 0, len(records)

    texts = [r["content"] for r in new_records]
    vectors = embeddings.embed_documents_batch(texts)
    if len(vectors) != len(new_records):
        raise ValueError("Embedding batch returned an incomplete result; existing source preserved")

    # Zero-shot fallback: backfill empty topics using computed vectors.
    from . import tagger as _tagger
    from .config_schema import resolve
    zero_shot_enabled = resolve("tagger.zero_shot")[0]

    points: list[qm.PointStruct] = []
    now = time.time()
    from . import origin as write_origin
    for r, vec in zip(new_records, vectors):
        tags = _normalize_tags(r.get("tags"))
        # If topics are empty and zero-shot is available, fill from vector.
        if zero_shot_enabled and isinstance(tags, dict) and not tags.get("topics"):
            try:
                zs = _tagger.derive_zero_shot(vec)
                if zs:
                    tags["topics"] = zs
            except Exception:
                pass
        payload = {
            "_mid": r["_mid"],
            "content": r["content"],
            "project": r.get("project", ""),
            "related_projects": r.get("related_projects", []),
            "type": r.get("type", ""),
            "tags": tags,
            "source": r.get("source", ""),
            "source_type": r.get("source_type", ""),
            "source_url": r.get("source_url", ""),
            "doc_metadata": dict(r.get("doc_metadata") or {}),
            "etag": r.get("etag", ""),
            "last_modified": r.get("last_modified", ""),
            "chunk_index": r.get("chunk_index", 0),
            "source_mtime": r.get("source_mtime", 0.0),
            "source_hash": r.get("source_hash", ""),
            "source_size": r.get("source_size", 0),
            "source_path": r.get("source_path", ""),
            "timestamp": now,
            "origin": write_origin.for_write(r, imported=imported),
            "llm_tagged": bool(r.get("llm_tagged", False)),
            **({"tag_pending": True} if r.get("tag_pending") else {}),
            **{key: r[key] for key in SPAN_FIELDS if key in r},
            **device.provenance(r),
        }
        points.append(
            qm.PointStruct(
                id=_point_uuid(r["_mid"]),
                vector={config.QDRANT_VECTOR_NAME: vec},
                payload=payload,
            )
        )

    _persist_points(client, coll, points, workspace)

    with _cache_lock:
        _id_caches.pop(coll, None)

    _wal_log("store_batch", workspace=workspace, count=len(points))
    _retire_superseded(client, coll, records, workspace)

    inserted = len(points)
    del points, vectors, texts, new_records
    gc.collect()

    _maybe_compact(inserted)
    return inserted, len(records) - inserted


# Replacements of one source take turns through one of these lock files.
# A source hashes to one of them, so two sources share a file only rarely.
SOURCE_LOCK_FILES = 256
# A writer waits this long for another's replacement of the same source,
# which embeds every changed chunk first.
SOURCE_LOCK_TIMEOUT = 30 * 60

# Points per step that holds the policy write guard while a replacement
# changes notes and their journal rows. A store waits only 10 s for the
# guard, so a large source takes it a batch at a time (ADR 0399).
_GUARDED_BATCH = 256


def _replacing(workspace: str, project: str, source: str):
    """Exclusive, across this device's processes and threads, while one
    source is stored and pruned. Without it two writers that both stored
    before either pruned deleted each other's chunks (docs/evaluation/reliability.md).
    A Qdrant that other devices also write to is not covered."""
    key = hashlib.sha256('\0'.join((workspace, project, source)).encode('utf-8')).digest()
    number = int.from_bytes(key[:4], 'big') % SOURCE_LOCK_FILES
    return qdrant_runner._exclusive(f'locks/source-{number:03d}.lock', f'replace the source {source!r}',
                                    timeout=SOURCE_LOCK_TIMEOUT)


def replace_source(records: list[dict], source: str, project: str,
                   workspace: str | None = None, *, force: bool = False, batch_size: int | None = None,
                   progress: Callable[[int, int], None] | None = None) -> tuple[int, int]:
    """Upsert a complete source before pruning old chunks; failures keep old data.

    Readers can briefly see old and new chunks. This is not a multi-point
    database transaction. Destructive cleanup is scoped to source AND project.
    Replacements of one source on this device take turns, so the last one
    leaves its complete version (``_replacing``).
    Chunks already stored keep their embedding and tags. ``batch_size``
    stores the chunks that many at a time, calling ``progress(done, total)``
    after each batch.
    """
    document = next((r.get('_source_document') for r in records if r.get('_source_document')), None)
    records = [{key: value for key, value in row.items() if key != '_source_document'} for row in records]
    if not records:
        raise ValueError("Refusing to replace a source with no prepared chunks")
    if any(r.get("source") != source or r.get("project", "") != project for r in records):
        raise ValueError("Replacement records must belong to the specified source and project")
    from .workspace_policy import workspace_name
    workspace = workspace_name(workspace)
    from .projects import place
    records = _redacted(place(records, workspace), workspace)
    project = records[0]["project"]
    source_snapshot = None
    if document is not None:
        from . import source_memory, source_snapshots
        document, records = source_memory.tighten(document, records)
        source_snapshot = source_snapshots.prepare(document, records, source, project)
    with _replacing(workspace, project, source):
        inserted = skipped = 0
        step = batch_size or len(records)
        for start in range(0, len(records), step):
            added, kept = _store_redacted(records[start:start + step], workspace, force=force)
            inserted, skipped = inserted + added, skipped + kept
            if progress:
                progress(min(start + step, len(records)), len(records))
        client, coll = _ensure_collection(workspace)
        ids = list({_point_uuid(_make_id(r["content"], project, source, r.get("chunk_index"))) for r in records})
        # Refresh provenance even when unchanged chunks reused their embeddings.
        provenance = {key: records[0][key] for key in
                      ("source_hash", "source_size", "source_path", "source_mtime", "etag", "last_modified",
                       "source_device", "source_path_local", "source_relative_path")
                      if key in records[0]}
        if provenance:
            client.set_payload(collection_name=coll, payload=provenance, points=ids, wait=True)
        if source_snapshot is not None:
            from . import note_journal
            from .workspace_policy import write_guard
            # Existing vectors/classification stay, while their source version and
            # offsets follow the newly committed complete source.
            for start in range(0, len(records), _GUARDED_BATCH):
                rows = records[start:start + _GUARDED_BATCH]
                points = [_point_uuid(_make_id(row['content'], project, source, row.get('chunk_index'))) for row in rows]
                operations = [qm.SetPayloadOperation(set_payload=qm.SetPayload(
                    # Logical IDs normalize outer whitespace. Keep the exact
                    # current slice even when a whitespace-only edit reuses its ID.
                    payload={'content': row['content'], **{key: row[key] for key in
                             (*SPAN_FIELDS, 'doc_metadata', 'source_type', 'related_projects') if key in row}},
                    points=[point])) for row, point in zip(rows, points)]
                # A kept legacy chunk upkeep journaled as a note becomes a
                # chunk here. Its journal row goes first, in the same guarded
                # step, so an import rebuild cannot journal it in between (ADR 0399).
                with write_guard([], workspace):
                    held = client.retrieve(collection_name=coll, ids=points, with_payload=['_mid', 'source_format'],
                                           with_vectors=False)
                    note_journal.forget([point.payload['_mid'] for point in held if note_journal.is_note(point.payload)],
                                        workspace)
                    client.batch_update_points(collection_name=coll, update_operations=operations, wait=True)
        obsolete = qm.Filter(
            must=[qm.FieldCondition(key="source", match=qm.MatchValue(value=source)),
                  qm.FieldCondition(key="project", match=qm.MatchValue(value=project))],
            must_not=[qm.HasIdCondition(has_id=ids)],
        )
        stale = _scroll_points(client, coll, obsolete, _PROPAGATE_FIELDS)
        # The chunks this device recorded that the new version replaces go on
        # paired devices too; another device's chunks of its own version stay (ADR 0176).
        _propagate(workspace, [point.payload or {} for point in stale], 'own')
        _forget_and_delete(client, coll, stale, workspace)
        with _cache_lock:
            _id_caches.pop(coll, None)
        if source_snapshot is not None:
            source_snapshots.publish(source_snapshot, workspace)
            _drop_stale_heads(client, coll, source, project, workspace)
        _wal_log("replace_source", workspace=workspace, source=source, project=project, count=len(ids))
    return inserted, skipped


def _held(client, coll, project: str, source: str) -> int:
    """How many chunks of ``source`` the collection holds under ``project``;
    a chunk stored without a project counts as the empty project."""
    in_project = (qm.FieldCondition(key="project", match=qm.MatchValue(value=project)) if project else
                  qm.Filter(should=[qm.FieldCondition(key="project", match=qm.MatchValue(value="")),
                                    qm.IsEmptyCondition(is_empty=qm.PayloadField(key="project"))]))
    return int(client.count(collection_name=coll, count_filter=qm.Filter(must=[
        qm.FieldCondition(key="source", match=qm.MatchValue(value=source)), in_project]), exact=True).count)


def source_chunk_count(project: str, source: str, workspace: str | None = None) -> int:
    """How many chunks back the snapshot head of ``source`` in ``project``."""
    client, coll = _ensure_collection(workspace)
    return _held(client, coll, project, source)


def _drop_stale_heads(client, coll, source: str, project: str, workspace: str) -> None:
    """Now that ``project`` holds ``source``, remove its heads under other
    projects that no chunk backs. A move interrupted after it published the
    rehomed head leaves one (``projects._apply_rules``), and it would have
    every refresh index the source again. A head whose file is gone from
    disk keeps its snapshot on purpose (ADR 0196) and stays."""
    from . import source_snapshots
    for head in source_snapshots.heads_of(source, workspace):
        if head["project"] == project or head[source_snapshots.MISSING] is not None:
            continue
        if not _held(client, coll, head["project"], source):
            source_snapshots.discard(head, workspace, forget_associations=False)


FILTER_MARK = "privacy_filter"  # The Privacy Filter a sender ran over a synced record (ADR 0122).


def _filtered_by_sender(record: dict) -> bool:
    from .model_profiles import PRIVACY_FILTER_IDENTITY
    return record.get(FILTER_MARK) == PRIVACY_FILTER_IDENTITY


def _redacted_received(records: list[dict], workspace: str) -> list[dict]:
    """Received records after this device's redaction. A record it changes
    takes the ID of its redacted content and drops the sender's vector. The
    Privacy Filter skips a record its sender marked as gone over by this
    same filter (ADR 0122); the rules and the stricter-version check still
    apply to it."""
    out = []
    marked = [_filtered_by_sender(record) for record in records]
    for record, redacted in zip(records, _redacted(records, workspace, marked)):
        if redacted["content"] != record["content"]:
            redacted["vector"] = None
            if record.get("id"):
                redacted["id"] = relabeled_id(record["id"], record, content=redacted["content"])
        redacted.pop(FILTER_MARK, None)
        out.append(redacted)
    return out


def filtered_for_peer(records: list[dict]) -> list[dict]:
    """Outgoing sync records, marked with this device's Privacy Filter
    identity where it has gone over them unchanged (ADR 0122), so the
    receiver need not run the model again. Only when the filter is on and
    runs on a GPU here: a CPU-only device leaves the work to the receiver.

    A record the filter (or the rules) would change is sent as stored and
    unmarked: its ID and vector derive from its stored content, and the
    receiver redacts it, takes the new ID and embeds it again, as before.
    Any failure sends the records unmarked."""
    from .config_schema import resolve
    if not records or not resolve("redact.privacy_filter")[0]:
        return records
    from . import privacy_filter
    from .model_profiles import PRIVACY_FILTER_IDENTITY
    from .redaction import redact_all
    try:
        if not privacy_filter.accelerated():
            return records
        prefixes = [r.get("source_prefix", "") for r in records]
        texts = [r.get("content", "")[len(prefix):] for r, prefix in zip(records, prefixes)]
        redacted = redact_all(texts)
    except Exception as error:
        logging.getLogger(__name__).warning("Sending records for the other device to filter: %s", error)
        return records
    return [{**r, FILTER_MARK: PRIVACY_FILTER_IDENTITY} if after == before else r
            for r, before, after in zip(records, texts, redacted)]


def first_stored(record: dict, now: float) -> float:
    """When a received memory was first stored (ADR 0200): the time its
    origin device recorded it, else the sender's ``timestamp``, else ``now``.
    Never later than ``now``: a peer's clock may run ahead."""
    for key in ("recorded_at", "timestamp"):
        value = record.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
            return min(float(value), now)
    return now


def store_batch_precomputed(records: list[dict], workspace: str | None = None) -> tuple[int, int, int]:
    """Store records that carry their vectors; the others are embedded here.

    Each record: {content, vector, embedding_identity, project?, type?, tags?,
                  source?, chunk_index?, source_mtime?, timestamp?,
                  llm_tagged?, tagged_at?}.
    A record this workspace already has updates only its classification, and
    only when its ``tagged_at`` is newer (ADR 0051).
    Keep this device's vectors and provisionally keep usable vectors from
    the other shipped runtime. Embed everything else here from its content
    under the same ID (ADRs 0421, 0437).
    Content is redacted here as in every write, whatever the sender did: a
    record it changes takes the ID of its redacted content, and its vector,
    computed from the secret, is replaced by an embedding of the redacted
    text (ADR 0060).
    A new record keeps the time it was first stored (``first_stored``), not
    the time it arrived here (ADR 0200).
    Returns (inserted, retagged, skipped).
    """
    from . import device
    records = [device.prepare(record, imported=True) for record in records]
    identity = config.embedding_identity()
    sibling = config.sibling_identity()

    def usable(vector) -> bool:
        return (isinstance(vector, list) and len(vector) == config.EMBEDDING_DIM
                and all(isinstance(value, (int, float)) and math.isfinite(value) for value in vector))

    for record in records:
        sender = record.get("embedding_identity")
        if sender == identity:
            if not usable(record.get("vector")):
                raise ValueError("Precomputed vectors must have the configured dimension and finite values")
        elif sibling is None or sender != sibling or not usable(record.get("vector")):
            record["vector"] = None

    def record_id(record):
        content, project, source = record["content"], record.get("project", ""), record.get("source", "")
        positioned = _make_id(content, project, source, record.get("chunk_index"))
        supplied = record.get("id")
        if supplied:
            if supplied not in (positioned, _make_id(content, project, source)):
                raise ValueError("Synced logical ID does not match record content and provenance")
            return supplied
        return positioned

    # Validate every ID before touching storage. Notes and positioned chunks
    # have different identities even when their payload chunk_index is zero.
    for record in records:
        record_id(record)
    from .workspace_policy import check_records, workspace_name
    workspace = workspace_name(workspace)
    check_records(records, workspace)
    # After the sender's IDs check out: this workspace's rules place them,
    # and its redaction rewrites them.
    from .projects import place
    records = _redacted_received(place(records, workspace), workspace)
    client, coll = _ensure_collection(workspace)
    stamps = _tagged_at(client, coll, (record_id(r) for r in records))

    new_records = []
    existing_notes = []
    retagged: dict[str, dict] = {}
    pending_ids = set()
    for r in records:
        mid = record_id(r)
        if mid in stamps:
            if "source_format" not in r:
                existing_notes.append(mid)
            # Last tagged wins; ties keep the local classification.
            if float(r.get("tagged_at") or 0) > stamps[mid]:
                stamps[mid] = float(r["tagged_at"])
                retagged[mid] = r
        elif mid not in pending_ids:
            pending_ids.add(mid)
            new_records.append({**r, "_mid": mid})

    from . import note_journal
    _journal_existing_notes(client, coll, existing_notes, workspace)
    for mid, r in retagged.items():
        fields = _classification(r)
        client.set_payload(collection_name=coll, payload=fields, points=[_point_uuid(mid)])
        note_journal.patch(mid, fields, workspace)
    if retagged:
        _wal_log("sync_retag", workspace=workspace, count=len(retagged))

    if not new_records:
        _retire_superseded(client, coll, records, workspace)
        return 0, len(retagged), len(records) - len(retagged)

    # Redaction also drops a usable sibling vector when it changes the text.
    unembedded = [r for r in new_records if r["vector"] is None]
    if unembedded:
        vectors = embeddings.embed_documents_batch([r["content"] for r in unembedded])
        if len(vectors) != len(unembedded):
            raise ValueError("Embedding batch returned an incomplete result; no new memories were stored")
        for r, vector in zip(unembedded, vectors):
            r["vector"] = vector
            r["embedding_identity"] = identity

    points: list[qm.PointStruct] = []
    provisional = 0
    now = time.time()
    from . import origin as write_origin
    for r in new_records:
        payload = {
            "_mid": r["_mid"],
            "content": r["content"],
            "project": r.get("project", ""),
            "related_projects": r.get("related_projects", []),
            "type": r.get("type", ""),
            "tags": _normalize_tags(r.get("tags")),
            "source": r.get("source", ""),
            "source_type": r.get("source_type", ""),
            "source_url": r.get("source_url", ""),
            "doc_metadata": dict(r.get("doc_metadata") or {}),
            "etag": r.get("etag", ""),
            "last_modified": r.get("last_modified", ""),
            "chunk_index": r.get("chunk_index", 0),
            "source_mtime": r.get("source_mtime", 0.0),
            "source_hash": r.get("source_hash", ""),
            "source_size": r.get("source_size", 0),
            "source_path": r.get("source_path", ""),
            "timestamp": first_stored(r, now),
            "origin": write_origin.for_write(r, imported=True),
            "llm_tagged": bool(r.get("llm_tagged", False)),
            **({"tagged_at": float(r["tagged_at"])} if r.get("tagged_at") else {}),
            # A peer's memory that waits for LLM tagging waits here too (ADR 0138).
            **({"tag_pending": True} if r.get("tag_pending") is True and not r.get("tagged_at") else {}),
            **{key: r[key] for key in SPAN_FIELDS if key in r},
            **device.provenance(r),
        }
        if r["embedding_identity"] != identity:
            payload.update(vector_identity=r["embedding_identity"], vector_provisional=True)
            provisional += 1
        points.append(
            qm.PointStruct(
                id=_point_uuid(r["_mid"]),
                vector={config.QDRANT_VECTOR_NAME: r["vector"]},
                payload=payload,
            )
        )

    _persist_points(client, coll, points, workspace)

    if unembedded or provisional:
        logging.getLogger(__name__).info(
            "Embedded %d received memories here, kept %d vectors provisionally", len(unembedded), provisional)

    with _cache_lock:
        _id_caches.pop(coll, None)

    _wal_log("store_batch_precomputed", workspace=workspace, count=len(points))
    _retire_superseded(client, coll, records, workspace)

    inserted = len(points)
    del points, new_records
    gc.collect()

    _maybe_compact(inserted)
    return inserted, len(retagged), len(records) - inserted - len(retagged)


def _maybe_compact(just_inserted: int) -> None:
    """Qdrant has its own background compaction but we can nudge it by
    flushing when many writes accumulate. Local mode flushes automatically
    on close, so this is a no-op placeholder for parity with the old LanceDB
    compact_files call."""
    global _inserts_since_compact
    _inserts_since_compact += just_inserted
    if _inserts_since_compact < _COMPACT_EVERY:
        return
    _inserts_since_compact = 0
    # The Qdrant server compacts on its own; kept to preserve call-site parity.


# ── search ─────────────────────────────────────────────────────
def _build_filter(
    project: str = "",
    type: str = "",
    tag_filters: dict | None = None,
) -> qm.Filter | None:
    must: list[qm.FieldCondition] = []
    if project:
        from .project_associations import project_filter
        must.append(project_filter(project))
    if type:
        must.append(qm.FieldCondition(key="type", match=qm.MatchValue(value=type)))
    if tag_filters:
        for k, v in tag_filters.items():
            if not v:
                continue
            key = f"tags.{k}"
            if isinstance(v, list):
                # multi-value: match any
                must.append(qm.FieldCondition(key=key, match=qm.MatchAny(any=v)))
            else:
                must.append(qm.FieldCondition(key=key, match=qm.MatchValue(value=v)))
    if not must:
        return None
    return qm.Filter(must=must)


def _unavailable(error: Exception) -> str:
    """One line saying why the semantic channel is out: the error's first
    line with credentials redacted, then bounded, never a stack trace.
    Redacting first keeps a credential that crosses the cut whole for the rules."""
    from .redaction import apply, rule_spans
    line = (str(error).strip().splitlines() or [type(error).__name__])[0]
    reason = apply(line, rule_spans(line))[:200]
    return f"Semantic channel unavailable: {reason.rstrip('.')}. Results are exact-term matches only."


def search(
    query: str, limit: int = 10, offset: int = 0, project: str = "", type: str = "",
    tag_filters: dict | None = None, workspace: str | None = None,
    mode: str = "hybrid", source: str | list[str] = "", *, notes: list[str] | None = None,
) -> list[dict]:
    """Bounded semantic/lexical search. Similarity is not answer confidence.

    ``source`` restricts both channels to one source, or to any of a list
    (the library's Artifacts, ADR 0406).
    When the query cannot be embedded, hybrid search ranks the lexical
    channel alone and appends a note saying so to ``notes``; semantic search
    raises (ADR 0356)."""
    from .retrieval import CANDIDATE_LIMIT, query_terms, fuse
    from . import device
    workspace = workspace or config.get_active_workspace()
    query = query.strip()
    if not query:
        return []
    if len(query) > 4000:
        raise ValueError("Search query exceeds 4000 characters")
    if mode not in {"hybrid", "semantic"}:
        raise ValueError("Search mode must be hybrid or semantic")
    limit = max(1, min(int(limit), 50))
    offset = max(0, min(int(offset), CANDIDATE_LIMIT - 1))
    client, coll = _ensure_collection(workspace)
    if client.get_collection(coll).points_count == 0:
        return []
    flt = _build_filter(project=project, type=type, tag_filters=tag_filters)
    conditions = list(flt.must or []) if flt else []
    if source:
        match = qm.MatchAny(any=list(source)) if isinstance(source, (list, tuple)) else qm.MatchValue(value=source)
        conditions.append(qm.FieldCondition(key="source", match=match))
    flt = qm.Filter(must=conditions) if conditions else None
    try:
        vector = embeddings.embed_query(query)
    except Exception as error:
        if mode == "semantic":
            raise
        vector = None
        if notes is not None:
            notes.append(_unavailable(error))
    terms = query_terms(query) if mode == "hybrid" else []
    first_lexical = None
    if vector is None:
        hits = []
    elif terms:
        # A query without a vector is an ID-ordered read, like scroll.
        semantic_result, lexical_result = client.query_batch_points(coll, requests=[
            qm.QueryRequest(query=vector, using=config.QDRANT_VECTOR_NAME, filter=flt,
                            limit=CANDIDATE_LIMIT, with_payload=_SEARCH_PAYLOAD),
            qm.QueryRequest(filter=_lexical_filter(conditions, terms),
                            limit=CANDIDATE_LIMIT, with_payload=_SEARCH_PAYLOAD),
        ])
        hits = semantic_result.points
        first_lexical = lexical_result.points
    else:
        hits = client.query_points(
            collection_name=coll, query=vector, using=config.QDRANT_VECTOR_NAME, query_filter=flt,
            limit=CANDIDATE_LIMIT, with_payload=_SEARCH_PAYLOAD).points

    def result(point, similarity=0.0):
        payload = point.payload or {}
        return {**payload, "id": payload.get("_mid") or str(point.id),
                "content": payload.get("content", ""), "project": payload.get("project", ""),
                "source": payload.get("source", ""), "type": payload.get("type", ""),
                "tags": _normalize_tags(payload.get("tags")),
                "similarity": round(max(0., float(similarity)), 3)}

    semantic = [result(point, point.score) for point in hits]
    def present(rows):
        return [{**row, 'path_context': device.context(row, workspace)} for row in rows]
    if mode == "semantic":
        return present([{**row, "match_type": "semantic"} for row in semantic[offset:offset + limit]])
    lexical = [result(point) for point in _lexical_candidates(
        client, coll, conditions, terms, CANDIDATE_LIMIT, first_matches=first_lexical,
    )]
    return present(fuse(query, semantic, lexical)[offset:offset + limit])


def _lexical_filter(conditions: list, terms: list[str]) -> qm.Filter:
    return qm.Filter(must=[
        *conditions,
        *(qm.FieldCondition(key="content", match=qm.MatchText(text=term)) for term in terms),
    ])


def _lexical_candidates(
    client, coll: str, conditions: list, terms: list[str], limit: int, *, first_matches: list | None = None,
) -> list:
    """The points the lexical channel ranks, at most ``limit`` (ADR 0172).

    Points holding every term come first, then each term's points from the
    rarest term up while room is left. Qdrant reads matches in point-id order,
    so in a large corpus a term like "2026" or "11" would otherwise fill the
    limit with arbitrary points before an exact phrase match was read."""
    if not terms:
        return []

    if first_matches is None:
        first_matches, _ = client.scroll(
            collection_name=coll, scroll_filter=_lexical_filter(conditions, terms),
            limit=limit, with_payload=_SEARCH_PAYLOAD, with_vectors=False,
        )
    if len(terms) == 1 or len(first_matches) >= limit:
        return first_matches

    found = {point.id: point for point in first_matches}
    counts = {
        term: client.count(collection_name=coll, count_filter=_lexical_filter(conditions, [term]),
                           exact=True).count
        for term in terms
    }
    for term in sorted((term for term in terms if counts[term]), key=counts.__getitem__):
        points, _ = client.scroll(
            collection_name=coll, scroll_filter=_lexical_filter(conditions, [term]),
            limit=limit, with_payload=_SEARCH_PAYLOAD, with_vectors=False,
        )
        for point in points:
            found.setdefault(point.id, point)
            if len(found) >= limit:
                return list(found.values())
    return list(found.values())


def resolve_point_id(memory_id: str) -> str:
    """Accept public logical IDs and legacy point UUIDs without confusing them."""
    try:
        return str(uuid.UUID(memory_id))
    except ValueError:
        if len(memory_id) == 16 and all(c in "0123456789abcdef" for c in memory_id.lower()):
            return _point_uuid(memory_id.lower())
        raise ValueError("Expected a memory ID or point UUID")


# ── delete ─────────────────────────────────────────────────────
def _scroll_points(client, coll: str, flt, fields: list[str]) -> list:
    """The points a filter matches, with ``fields`` of their payloads."""
    found, offset = [], None
    while True:
        points, offset = client.scroll(collection_name=coll, scroll_filter=flt, limit=_SCAN_BATCH, offset=offset,
                                       with_payload=fields, with_vectors=False)
        found += points
        if offset is None:
            return found


def stored_sources(sources: list[str], workspace: str | None = None) -> set[str]:
    """Which of these sources have memories."""
    client, coll = _ensure_collection(workspace)
    held: set[str] = set()
    for start in range(0, len(sources), 500):
        batch = sources[start:start + 500]
        only = qm.Filter(must=[qm.FieldCondition(key='source', match=qm.MatchAny(any=batch))])
        held.update(hit.value for hit in client.facet(coll, 'source', facet_filter=only, limit=len(batch), exact=True).hits)
    return held


def projects_of(source: str, workspace: str | None = None) -> set[str]:
    """Every project that holds memories or a snapshot of ``source``."""
    from . import source_snapshots
    client, coll = _ensure_collection(workspace)
    held = _scroll_points(client, coll, qm.Filter(must=[qm.FieldCondition(key="source", match=qm.MatchValue(value=source))]),
                          ['project'])
    return {(point.payload or {}).get('project', '') for point in held} | {
        head['project'] for head in source_snapshots.heads_of(source, workspace)}


def _forget_and_delete(client, coll: str, points: list, workspace: str | None) -> None:
    """Delete ``points`` and the journal rows of the notes among them. Each
    batch's forget and delete hold the policy write guard together: an
    import rebuild between them would journal a deleted note again, and
    ``imprint restore --notes`` would bring it back (ADR 0399). The points
    need ``_mid`` in their payloads."""
    from . import note_journal
    from .workspace_policy import write_guard
    for start in range(0, len(points), _GUARDED_BATCH):
        batch = points[start:start + _GUARDED_BATCH]
        with write_guard([], workspace):
            note_journal.forget([(point.payload or {}).get('_mid', '') for point in batch], workspace)
            client.delete(collection_name=coll, points_selector=qm.PointIdsList(points=[point.id for point in batch]),
                          wait=True)


def _recorded_here(payload: dict) -> bool:
    from . import device
    try:
        here = device.current()['id']
    except (OSError, ValueError, KeyError):
        return False
    origin = payload.get('recorded_device')
    return isinstance(origin, dict) and bool(here) and origin.get('id') == here


# What _propagate reads of each memory deleted: which, who recorded it and
# when its origin did (ADR 0353).
_PROPAGATE_FIELDS = ['_mid', 'recorded_device', 'recorded_at', 'timestamp']


def _propagate(workspace: str | None, payloads: list[dict], scope: str | None) -> None:
    """Record deletions for paired devices (ADR 0176), before they happen, so
    a failure records one too many rather than one too few: every memory
    (``'all'``, the user's own deletions) or those this device recorded
    (``'own'``, chunks a newer version of their source replaced), each with
    the time its origin recorded it (ADR 0353)."""
    if not scope:
        return
    if scope not in ('all', 'own'):
        raise ValueError("propagate must be 'all', 'own' or None")
    from . import sync_deletions
    chosen = [pl for pl in payloads if pl.get('_mid') and (scope == 'all' or _recorded_here(pl))]
    sync_deletions.record(workspace, [pl['_mid'] for pl in chosen],
                          copies={pl['_mid']: sync_deletions.copy_time(pl) for pl in chosen})


def delete(memory_id: str, workspace: str | None = None) -> bool:
    """Delete one memory on the user's request; paired devices delete it too
    (ADR 0176). False when no memory has the id. A failure of the store
    raises, so it is never reported as a missing memory; the deletion is
    recorded first, and a retry finishes it."""
    client, coll = _ensure_collection(workspace)
    held = client.retrieve(collection_name=coll, ids=[_point_uuid(memory_id)],
                           with_payload=['source', 'project', *_PROPAGATE_FIELDS], with_vectors=False)
    if not held:
        return False
    _propagate(workspace, [point.payload or {} for point in held], 'all')
    from . import note_journal, source_snapshots
    for point in held:
        payload = point.payload or {}
        if payload.get('source'):
            source_snapshots.remove(payload['source'], payload.get('project', ''), workspace)
            # Removing a chunk invalidates its complete-source snapshot and
            # associated decisions. Clear memberships on surviving chunks.
            client.set_payload(coll, {'related_projects': []}, points=qm.Filter(must=[
                qm.FieldCondition(key='source', match=qm.MatchValue(value=payload['source'])),
                qm.FieldCondition(key='project', match=qm.MatchValue(value=payload.get('project', '')))]))
    from .workspace_policy import write_guard
    with write_guard([], workspace):
        note_journal.forget([memory_id], workspace)
        _wal_log("delete", workspace=workspace, id=memory_id)
        client.delete(
            collection_name=coll,
            points_selector=qm.PointIdsList(points=[_point_uuid(memory_id)]),
            wait=True,
        )
    with _cache_lock:
        _id_caches.pop(coll, None)
    return True


def delete_memories(memory_ids: Iterable[str], workspace: str | None = None) -> int:
    """Delete memories another device deleted (ADR 0176). Their sources'
    snapshots stop being complete, as with :func:`delete`; no deletion is
    recorded here, the caller records it with its original time."""
    client, coll = _ensure_collection(workspace)
    mids = list(dict.fromkeys(memory_ids))
    ids = [_point_uuid(mid) for mid in mids]
    sources = set()
    for start in range(0, len(ids), 256):
        for point in client.retrieve(collection_name=coll, ids=ids[start:start + 256],
                                     with_payload=['source', 'project'], with_vectors=False):
            payload = point.payload or {}
            if payload.get('source'):
                sources.add((payload.get('project', ''), payload['source']))
    from . import note_journal, source_snapshots
    from .workspace_policy import write_guard
    with write_guard([], workspace):
        note_journal.forget(mids, workspace)
        _wal_log("delete_synced", workspace=workspace, count=len(ids))
        for start in range(0, len(ids), 256):
            client.delete(collection_name=coll, points_selector=qm.PointIdsList(points=ids[start:start + 256]), wait=True)
    for project, source in sources:
        source_snapshots.remove(source, project, workspace)
        client.set_payload(coll, {'related_projects': []}, points=qm.Filter(must=[
            qm.FieldCondition(key='source', match=qm.MatchValue(value=source)),
            qm.FieldCondition(key='project', match=qm.MatchValue(value=project))]))
    with _cache_lock:
        _id_caches.pop(coll, None)
    return len(ids)


def delete_by_source(source: str, workspace: str | None = None, project: str | None = None,
                     propagate: str | None = None, *, keep_snapshot: bool = False) -> bool:
    """Delete a source's memories. ``propagate`` says which of them paired
    devices delete too (ADR 0176): ``'all'`` for the user's own deletion,
    ``'own'`` for the chunks this device recorded when a newer version of
    the source replaces them, None (a file gone from disk) for none.
    ``keep_snapshot`` keeps the source's snapshot, marked missing from disk,
    for ``imprint restore`` (ADR 0196); otherwise it goes with the chunks.

    The policy write guard is held for one batch at a time, as when a
    replacement prunes, since a store waits only 10 s for it. A store can
    land in the source between batches, so the source is read again until
    nothing of it is left."""
    client, coll = _ensure_collection(workspace)
    conditions = [qm.FieldCondition(key="source", match=qm.MatchValue(value=source))]
    if project is not None:
        conditions.append(qm.FieldCondition(key="project", match=qm.MatchValue(value=project)))
    from . import source_snapshots
    _wal_log("delete_by_source", workspace=workspace, source=source)
    while points := _scroll_points(client, coll, qm.Filter(must=conditions),
                                   _PROPAGATE_FIELDS if propagate else ['_mid']):
        for start in range(0, len(points), _GUARDED_BATCH):
            batch = points[start:start + _GUARDED_BATCH]
            _propagate(workspace, [point.payload or {} for point in batch], propagate)
            _forget_and_delete(client, coll, batch, workspace)
    # Invalidate id cache for this collection.
    with _cache_lock:
        _id_caches.pop(coll, None)
    if keep_snapshot:
        source_snapshots.mark_missing(source, project, workspace)
    else:
        source_snapshots.remove(source, project, workspace)
    return True


# ── bulk reads ─────────────────────────────────────────────────
def _scroll_all(fields: list[str] | bool, workspace: str | None = None, with_vectors: bool = False) -> Iterable[dict]:
    client, coll = _ensure_collection(workspace)
    offset = None
    while True:
        points, offset = client.scroll(
            collection_name=coll,
            limit=_SCAN_BATCH,
            offset=offset,
            with_payload=fields,
            with_vectors=with_vectors,
        )
        for p in points:
            rec = p.payload or {}
            if with_vectors and p.vector:
                vec = p.vector
                if isinstance(vec, dict):
                    vec = vec.get(config.QDRANT_VECTOR_NAME, next(iter(vec.values()), None))
                rec["_vector"] = vec
            yield rec
        if offset is None:
            break


def retrieve_payloads(memory_ids: Iterable[str], fields: list[str] | bool, workspace: str | None = None,
                      with_vectors: bool = False, batch: int = 256) -> Iterable[dict]:
    """The payloads of the requested memories that exist, as ``_scroll_all``
    gives them, without scanning the collection. Each request asks for
    ``batch`` IDs: a larger batch saves round trips when few fields come back."""
    client, coll = _ensure_collection(workspace)
    requested = list(dict.fromkeys(memory_ids))
    for start in range(0, len(requested), batch):
        points = client.retrieve(collection_name=coll,
                                 ids=[_point_uuid(mid) for mid in requested[start:start + batch]],
                                 with_payload=fields, with_vectors=with_vectors)
        for p in points:
            rec = p.payload or {}
            if with_vectors and p.vector:
                vec = p.vector
                if isinstance(vec, dict):
                    vec = vec.get(config.QDRANT_VECTOR_NAME, next(iter(vec.values()), None))
                rec["_vector"] = vec
            yield rec


def _snapshot_heads(workspace: str | None) -> tuple[list[dict], dict[tuple[str, str], str]]:
    """Every published source snapshot, and its version by (project, source)."""
    from . import source_snapshots
    metadata = source_snapshots.list_metadata(workspace)
    return metadata, {(row['project'], row['source']): row['version'] for row in metadata}


def _behind_head(payload: dict, heads: dict[tuple[str, str], str]) -> bool:
    """Whether a chunk belongs to another version than its source's published
    snapshot: a replacement stopped before it published or pruned."""
    return bool(payload.get('source_format')) and \
        heads.get((payload.get('project', ''), payload.get('source', ''))) != payload.get('source_version')


def _unlike_manifest(metadata: list[dict], seen: dict[tuple[str, str], set]) -> set[tuple[str, str]]:
    """The (project, source) pairs whose snapshot names other chunks than the
    index holds for them."""
    return {(meta['project'], meta['source']) for meta in metadata
            if seen.get((meta['project'], meta['source']), set()) != {row['id'] for row in meta['manifest']}}


def get_source_states(workspace: str | None = None) -> dict[str, dict]:
    """Fail visibly if provenance cannot be read; never infer an empty index."""
    states = {}
    fields = ["_mid", "source", "project", "source_hash", "source_size", "source_path", "source_mtime", "source_type", "doc_metadata", "source_device", "source_path_local", "source_relative_path", 'source_version', 'source_format', 'source_profile']
    metadata, heads = _snapshot_heads(workspace)
    seen = {}
    for payload in _scroll_all(fields, workspace=workspace):
        key = (payload.get('project', ''), payload.get('source', ''))
        seen.setdefault(key, set()).add(payload.get('_mid'))
        if payload.get("source") and payload.get("source_type") in ("file", "ocr", "audio"):
            source = payload["source"]
            previous = states.get(source)
            if previous and previous.get("source_hash") != payload.get("source_hash"):
                # Incomplete replacement: force a repair rather than calling it unchanged.
                payload = {**payload, "source_hash": ""}
            if (previous and payload.get('source_type') == 'audio'
                    and previous.get('doc_metadata', {}).get('audio_profile') != payload.get('doc_metadata', {}).get('audio_profile')):
                payload = {**payload, 'source_hash': ''}
            if _behind_head(payload, heads):
                payload = {**payload, 'source_hash': ''}
            states[source] = payload
    for _, source in _unlike_manifest(metadata, seen):
        if source in states:
            states[source]['source_hash'] = ''
    return states


def complete_conversation(source: str, source_mtime: float, learner_version: int,
                          workspace: str | None = None) -> None:
    """Publish a transcript's watermark only after every batch succeeded: the
    modification time it was read at and the learner version that read it."""
    if not source.startswith("conversation/"):
        raise ValueError("Expected a conversation source")
    client, coll = _ensure_collection(workspace)
    client.set_payload(collection_name=coll, payload={"source_mtime": source_mtime, "learner_version": learner_version},
                       points=qm.Filter(must=[qm.FieldCondition(key="source", match=qm.MatchValue(value=source))]),
                       wait=True)


def get_source_mtimes(workspace: str | None = None, learner_version: int | None = None, source_profile: str | None = None) -> dict[str, float]:
    """Return {source: watermark}: the oldest source_mtime of a source's
    memories, 0 when one has none or, given ``learner_version``, when another
    learner version wrote it."""
    out: dict[str, float] = {}
    metadata, heads = _snapshot_heads(workspace)
    seen = {}
    try:
        for pl in _scroll_all(["_mid", "source", "project", "source_mtime", "learner_version", 'source_version', 'source_format', 'source_profile'], workspace=workspace):
            s = pl.get("source")
            seen.setdefault((pl.get('project', ''), s), set()).add(pl.get('_mid'))
            m = pl.get("source_mtime")
            if learner_version is not None and pl.get("learner_version") != learner_version:
                m = 0.0
            if source_profile is not None and pl.get('source_profile') != source_profile:
                m = 0.0
            if _behind_head(pl, heads):
                m = 0.0
            if s:
                out[s] = min(out.get(s, float("inf")), m or 0.0)
    except Exception:
        pass
    for _, source in _unlike_manifest(metadata, seen):
        out[source] = 0.0
    return out


def get_url_sources(workspace: str | None = None) -> dict[str, dict]:
    """Return {source_url: {etag, last_modified, source, project}} for URL refresh.

    Only includes records with source_type == "url" that this device
    recorded: an imported record (from sync) is evidence, not authority to
    fetch on this machine. Deduplicates on source_url (first project per URL).

    A URL whose chunks disagree on etag, last_modified or version, or do not
    match its published snapshot, was left half replaced: its etag and
    last_modified are blank, so the next refresh fetches it again and the
    replacement prunes what is left of the old version.
    """
    from .device import recorded_here
    found: dict[tuple[str, str], dict] = {}
    unfinished = set()
    seen = {}
    try:
        metadata, heads = _snapshot_heads(workspace)
        for pl in _scroll_all(
            ["_mid", "source", "source_url", "source_type", "etag", "last_modified", "project", "recorded_device",
             "source_version", "source_format"],
            workspace=workspace,
        ):
            key = (pl.get("project", "") or "", pl.get("source", "") or "")
            if pl.get("source_type") != "url":
                continue  # a memory stored under the page's address is not one of its chunks
            seen.setdefault(key, set()).add(pl.get("_mid"))
            if not recorded_here(pl):
                continue
            url = pl.get("source_url") or pl.get("source")
            if not url:
                continue
            version = (pl.get("etag", "") or "", pl.get("last_modified", "") or "", pl.get("source_version"))
            first = found.setdefault(key, {"url": url, "version": version})
            if first["version"] != version or _behind_head(pl, heads):
                unfinished.add(key)
        unfinished |= _unlike_manifest(metadata, seen) & found.keys()
    except Exception:
        pass
    out: dict[str, dict] = {}
    for key, first in found.items():
        if first["url"] in out:
            continue
        etag, last_modified, _ = ("", "", None) if key in unfinished else first["version"]
        out[first["url"]] = {"etag": etag, "last_modified": last_modified,
                             "source": key[1] or first["url"], "project": key[0]}
    return out


# ── file retrieval ────────────────────────────────────────────
def list_sources(
    project: str = "",
    lang: str = "",
    layer: str = "",
    limit: int = 50,
    workspace: str | None = None,
) -> list[tuple[str, int]]:
    """List indexed source files with chunk counts via Qdrant facet API.

    Returns [(source_path, chunk_count)] sorted by count descending.
    """
    client, coll = _ensure_collection(workspace)
    tag_filters: dict = {}
    if lang:
        tag_filters["lang"] = lang
    if layer:
        tag_filters["layer"] = layer
    flt = _build_filter(project=project, tag_filters=tag_filters or None)
    # A failing store raises: an empty list would say nothing is indexed.
    resp = client.facet(
        collection_name=coll,
        key="source",
        facet_filter=flt,
        limit=limit,
    )
    return [(hit.value, hit.count) for hit in resp.hits]


def get_source_summary(
    source: str,
    project: str = "",
    workspace: str | None = None,
) -> dict | None:
    """Return metadata summary for a single source file.

    Returns dict with keys: source, project, type, tags, source_type,
    source_mtime, chunk_count, first_chunk_preview.
    Returns None if source not found.
    """
    client, coll = _ensure_collection(workspace)
    must = [qm.FieldCondition(key="source", match=qm.MatchValue(value=source))]
    if project:
        from .project_associations import project_filter
        must.append(project_filter(project))
    flt = qm.Filter(must=must)

    all_points = []
    offset = None
    while True:
        points, offset = client.scroll(
            collection_name=coll,
            scroll_filter=flt,
            limit=_SCAN_BATCH,
            offset=offset,
            with_payload=["content", "project", "type", "tags", "source_type", "source",
                          "source_mtime", "chunk_index", "source_path", "recorded_device", "recorded_at",
                          "source_device", "source_relative_path", "source_path_local", "origin_project", *SPAN_FIELDS],
            with_vectors=False,
        )
        all_points.extend(points)
        if offset is None:
            break

    if not all_points:
        return None

    # Sort by chunk_index to find first chunk
    all_points.sort(key=lambda p: (p.payload or {}).get("chunk_index", 0))
    first = all_points[0].payload or {}

    # Aggregate tags from all chunks
    all_domains: list[str] = []
    all_topics: list[str] = []
    max_mtime = 0.0
    for p in all_points:
        pl = p.payload or {}
        tags = pl.get("tags") or {}
        if isinstance(tags, dict):
            all_domains.extend(tags.get("domain") or [])
            all_topics.extend(tags.get("topics") or [])
        mt = pl.get("source_mtime") or 0.0
        if mt > max_mtime:
            max_mtime = mt

    first_tags = first.get("tags") or {}
    # Union of domains/topics, deduped
    seen_d: set[str] = set()
    domains = [d for d in all_domains if not (d in seen_d or seen_d.add(d))]
    seen_t: set[str] = set()
    topics = [t for t in all_topics if not (t in seen_t or seen_t.add(t))]

    # First chunk preview: strip [path] prefix, truncate
    preview = first.get("content", "")
    if preview.startswith("["):
        nl = preview.find("\n")
        if nl != -1:
            preview = preview[nl + 1:]
    preview = preview[:200]

    return {
        "source": source,
        "project": first.get("project", ""),
        "type": first.get("type", ""),
        "source_type": first.get("source_type", ""),
        "source_mtime": max_mtime,
        "chunk_count": len(all_points),
        "tags": {
            "lang": first_tags.get("lang", "") if isinstance(first_tags, dict) else "",
            "layer": first_tags.get("layer", "") if isinstance(first_tags, dict) else "",
            "kind": first_tags.get("kind", "") if isinstance(first_tags, dict) else "",
            "domain": domains[:10],
            "topics": topics[:15],
        },
        "first_chunk_preview": preview,
        "path_context": device.context(first, workspace),
        "recorded_device": first.get('recorded_device'),
    }


def get_chunks_by_source(
    source: str,
    start: int = 0,
    end: int | None = None,
    project: str = "",
    workspace: str | None = None,
) -> list[dict]:
    """Return chunks for a source file, ordered by chunk_index.

    Args:
        source: Source file path (exact match).
        start: First chunk index to include (0-based, inclusive).
        end: Last chunk index to include (inclusive). None = all from start.
        project: Filter by project (optional).

    Returns list of dicts: {id, project, source, chunk_index, content, tags,
    recorded_device, path_context}, and taken_by for a Note Echo took.
    """
    from . import origin as write_origin
    client, coll = _ensure_collection(workspace)
    must = [qm.FieldCondition(key="source", match=qm.MatchValue(value=source))]
    if project:
        from .project_associations import project_filter
        must.append(project_filter(project))
    flt = qm.Filter(must=must)

    all_points = []
    offset = None
    while True:
        points, offset = client.scroll(
            collection_name=coll,
            scroll_filter=flt,
            limit=_SCAN_BATCH,
            offset=offset,
            with_payload=["_mid", "content", "chunk_index", "tags", "source", "project", "source_type", "source_path", "recorded_device", "recorded_at", "source_device", "source_relative_path", "source_path_local", "origin_project", "doc_metadata.made_by", *SPAN_FIELDS],
            with_vectors=False,
        )
        all_points.extend(points)
        if offset is None:
            break

    if not all_points:
        return []

    # Sort by chunk_index
    all_points.sort(key=lambda p: (p.payload or {}).get("chunk_index", 0))

    results = []
    for p in all_points:
        pl = p.payload or {}
        idx = pl.get("chunk_index", 0)
        if idx < start:
            continue
        if end is not None and idx > end:
            continue
        results.append({
            "id": pl.get("_mid") or str(p.id),
            "project": pl.get("project", ""),
            "source": pl.get("source", ""),
            "chunk_index": idx,
            "content": pl.get("content", ""),
            "tags": pl.get("tags", {}),
            **{key: pl[key] for key in SPAN_FIELDS if key in pl},
            "recorded_device": pl.get('recorded_device'),
            "path_context": device.context(pl, workspace),
            **write_origin.taken_by(pl),
        })

    return results


def recent(limit: int = 15, types: list[str] | None = None, workspace: str | None = None) -> list[dict]:
    """Top-K most recent memories, optionally filtered by type."""
    import heapq

    client, coll = _ensure_collection(workspace)
    info = client.get_collection(coll)
    if info.points_count == 0:
        return []

    type_set = set(types) if types else None
    heap: list[tuple[float, int, dict]] = []
    counter = 0

    try:
        for pl in _scroll_all([
            "_mid", "content", "project", "type", "tags", "source", "timestamp"
        ], workspace=workspace):
            if type_set and pl.get("type", "") not in type_set:
                continue
            ts = pl.get("timestamp") or 0
            counter += 1
            if len(heap) < limit:
                heapq.heappush(heap, (ts, counter, pl))
            elif ts > heap[0][0]:
                heapq.heapreplace(heap, (ts, counter, pl))
    except Exception:
        return []

    heap.sort(key=lambda x: x[0], reverse=True)
    return [
        {
            "id": pl.get("_mid", ""),
            "content": pl.get("content", ""),
            "project": pl.get("project", ""),
            "type": pl.get("type", ""),
            "tags": pl.get("tags", {}),
            "source": pl.get("source", ""),
        }
        for _, _, pl in heap
    ]


def status(workspace: str | None = None) -> dict:
    client, coll = _ensure_collection(workspace)
    try:
        info = client.get_collection(coll)
        total = info.points_count or 0
    except (UnexpectedResponse, ValueError):
        return {"total_memories": 0, "by_project": {}}

    by_project: dict[str, int] = {}
    if total:
        from .project_associations import project_counts
        facets = project_counts(workspace, limit=50)
        if facets:
            by_project = {v: c for v, c in facets}
        else:
            by_project = {"(unknown)": total}

    return {"total_memories": total, "by_project": by_project}


def facet_counts(key: str, limit: int = 10, workspace: str | None = None) -> list[tuple[str, int]]:
    """Top (value, count) pairs for a payload key via Qdrant facet API.
    Uses keyword indexes — no full scan."""
    client, coll = _ensure_collection(workspace)
    try:
        resp = client.facet(
            collection_name=coll,
            key=key,
            limit=limit,
        )
        return [(hit.value, hit.count) for hit in resp.hits]
    except Exception:
        return []


def count_memories_by_project(
    limit: int = 200, workspace: str | None = None
) -> dict[str, int]:
    """Return {project_name: count} for every project in the collection.

    Uses the Qdrant facet API against the indexed ``project`` keyword field —
    no full scan required.  *limit* caps how many distinct projects are
    returned; 200 is high enough to cover any realistic deployment.
    """
    pairs = facet_counts("project", limit=limit, workspace=workspace)
    return dict(pairs)


def workspace_stats(workspace: str) -> dict:
    """Return summary stats for *workspace*.

    Returns:
        {
            "memories": int,        # total vector-store points
            "facts":    int,        # active facts in the knowledge graph
            "projects": list[str],  # sorted project names with at least one memory
        }
    """
    stat = status(workspace=workspace)
    return {
        "memories": stat["total_memories"],
        "facts": imprint_graph.count(workspace=workspace),
        "projects": sorted(stat["by_project"]),
    }


def recent_ordered(limit: int = 15, types: list[str] | None = None, workspace: str | None = None) -> list[dict]:
    """Top-K most recent memories via indexed order_by. No full scan."""
    client, coll = _ensure_collection(workspace)
    try:
        info = client.get_collection(coll)
        if info.points_count == 0:
            return []
    except Exception:
        return []

    scroll_filter = None
    if types:
        scroll_filter = qm.Filter(must=[
            qm.FieldCondition(key="type", match=qm.MatchAny(any=types))
        ])

    try:
        points, _ = client.scroll(
            collection_name=coll,
            scroll_filter=scroll_filter,
            limit=limit,
            order_by=qm.OrderBy(key="timestamp", direction=qm.Direction.DESC),
            with_payload=["_mid", "content", "project", "type", "tags", "source", "timestamp", "recorded_device"],
            with_vectors=False,
        )
    except Exception:
        return []

    return [
        {
            "id": (p.payload or {}).get("_mid", ""),
            "content": (p.payload or {}).get("content", ""),
            "project": (p.payload or {}).get("project", ""),
            "type": (p.payload or {}).get("type", ""),
            "tags": (p.payload or {}).get("tags", {}),
            "source": (p.payload or {}).get("source", ""),
            "timestamp": (p.payload or {}).get("timestamp", 0),
            "recorded_device": (p.payload or {}).get('recorded_device'),
        }
        for p in points
    ]


def _get_table():
    """Legacy compat. Some sync scripts and cli_viz imported this; now a
    thin shim that returns the Qdrant client so callers can scroll via
    _scroll_all or directly."""
    return _ensure_collection()
