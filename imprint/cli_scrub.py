"""``imprint scrub``: redact secrets already stored in a workspace (ADR 0060).

Memories and facts stored before redaction existed, restored from a snapshot
bundle, or redacted under fewer rules (an older version, Privacy Filter off)
can still hold secrets. Scrub runs today's redaction over every memory and
fact of one workspace. A dry run, the default, counts what it would redact by
kind; ``--apply`` rewrites them. A memory takes the ID of its redacted content
and a new embedding and keeps the rest of its payload: project, source, tags,
timestamps, ``tagged_at`` and device provenance. Secret values are never
printed.

Usage:
    python -m imprint.cli_scrub [--workspace NAME] [--apply]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter

from qdrant_client import models as qm

from . import config, embeddings, imprint_graph as kg, note_journal, vectorstore as vs
from ._cli_signals import install as _install_signals
from .progress import Task
from .redaction import kinds, redact_all

_BATCH = 64


def _added(before: list[str], after: list[str]) -> Counter:
    return sum((kinds(new) - kinds(old) for old, new in zip(before, after)), Counter())


def _scan_memories(client, coll: str, workspace: str, progress) -> tuple[list[tuple], Counter, int]:
    """Every memory the redaction changes, as (point id, redacted content),
    the kinds it redacts, and how many memories were scanned. A memory this
    workspace also holds a more redacted version of takes that version."""
    found, redacted, scanned, offset = [], Counter(), 0, None
    while True:
        points, offset = client.scroll(collection_name=coll, limit=_BATCH, offset=offset, with_vectors=False,
                                       with_payload=["content", "project", "source", "chunk_index", "source_prefix"])
        before = [(point.payload or {}).get("content", "") for point in points]
        after = [record["content"] for record in vs._redacted([point.payload or {} for point in points], workspace)]
        found.extend((point.id, new) for point, old, new in zip(points, before, after) if new != old)
        redacted += _added(before, after)
        scanned += len(points)
        progress(scanned, len(found))
        if offset is None:
            return found, redacted, scanned


def _rewrite_memories(client, coll: str, found: list[tuple], workspace: str, progress=None) -> None:
    """Store each memory under its redacted content, unless that version is
    already stored, then drop the old point. Interrupted, the old point stays
    and the next scrub finishes it. ``progress(done)`` follows each batch."""
    from .workspace_policy import write_guard
    for start in range(0, len(found), _BATCH):
        contents = dict(found[start:start + _BATCH])
        points = client.retrieve(collection_name=coll, ids=list(contents), with_payload=True, with_vectors=False)
        targets = {point.id: vs.relabeled_id((point.payload or {}).get("_mid") or "", point.payload or {},
                                             content=contents[point.id]) for point in points}
        stored = vs._live_existing_ids(client, coll, targets.values())
        writes = [point for point in points if targets[point.id] not in stored]
        vectors = embeddings.embed_documents_batch([contents[point.id] for point in writes])
        if len(vectors) != len(writes):
            raise ValueError("Embedding batch returned an incomplete result; those memories were left as they were")
        vs._persist_points(client, coll, [
            qm.PointStruct(id=vs._point_uuid(targets[point.id]), vector={config.QDRANT_VECTOR_NAME: vector},
                           payload={**vs.local_vector_payload(point.payload or {}),
                                    "_mid": targets[point.id], "content": contents[point.id]})
            for point, vector in zip(writes, vectors)], workspace)
        vs._journal_existing_notes(client, coll, stored, workspace)
        kept = {vs._point_uuid(target) for target in targets.values()}
        # Under the guard, as every delete: an import rebuild between the
        # forget and the delete would journal the unredacted note again.
        with write_guard([], workspace):
            note_journal.forget(
                [(point.payload or {}).get('_mid', '') for point in points
                 if (point.payload or {}).get('_mid') and (point.payload or {}).get('_mid') != targets[point.id]],
                workspace)
            client.delete(collection_name=coll, wait=True, points_selector=qm.PointIdsList(
                points=[point.id for point in points if point.id not in kept]))
        if progress:
            progress(min(start + _BATCH, len(found)))


def _scrub_facts(workspace: str, apply: bool) -> tuple[int, int, Counter]:
    with kg._connection(workspace) as conn:
        rows = conn.execute("SELECT id, subject, predicate, object FROM facts").fetchall()
    before = [text for row in rows for text in (row["subject"], row["predicate"], row["object"])]
    after = redact_all(before)
    changed = [(*after[3 * i:3 * i + 3], row["id"]) for i, row in enumerate(rows)
               if after[3 * i:3 * i + 3] != before[3 * i:3 * i + 3]]
    if apply and changed:
        with kg._connection(workspace) as conn, conn:
            conn.executemany("UPDATE facts SET subject=?, predicate=?, object=? WHERE id=?", changed)
    return len(rows), len(changed), _added(before, after)


def scrub(workspace: str | None = None, apply: bool = False, record: bool = True) -> dict:
    """Count, and with ``apply`` redact, the secrets stored in ``workspace``.
    ``record`` is off for a caller without the queue lock (ADR 0089)."""
    from .workspace_policy import workspace_name
    ws = workspace_name(workspace)
    client, coll = vs._ensure_collection(ws)
    total = client.count(collection_name=coll, exact=False).count

    # Phases: scanning memories, embedding the redacted ones again (with
    # --apply), then facts and source snapshots.
    with Task("scrub", phase="scanning", unit="memories", total=total, record=record) as task:
        found, memory_kinds, scanned = _scan_memories(
            client, coll, ws, lambda done, hits: task.update(done, total=max(total, done), stored=hits))
        if apply and found:
            task.update(0, total=len(found), phase="embedding")
            _rewrite_memories(client, coll, found, ws, progress=task.update)
        task.update(0, total=0, phase="facts", unit="facts")
        facts, changed_facts, fact_kinds = _scrub_facts(ws, apply)
        task.update(facts, stored=changed_facts)
        from . import source_snapshots
        source_scanned = source_changed = 0
        sources = source_snapshots.list_metadata(ws)
        task.update(0, total=len(sources), phase="sources", unit="sources", stored=0)
        for meta in sources:
            source_scanned += 1
            original = source_snapshots.get(meta['source'], meta['project'], ws)
            clean = source_snapshots.sanitize(original)
            changed = clean['text'] != original['text'] or clean['metadata']['details'] != original['metadata']['details']
            if changed:
                source_changed += 1
                if apply:
                    source_snapshots.publish(clean, ws)
            task.advance(stored=int(changed), detail=meta['source'])
        task.finish(f"Scrub checked {scanned:,} memories, {facts:,} facts and {source_scanned:,} source snapshots")
    if apply:
        with vs._cache_lock:
            vs._id_caches.pop(coll, None)
        vs._wal_log("scrub", workspace=ws, memories=len(found), facts=changed_facts)
    return {"workspace": ws, "applied": apply,
            "memories": {"scanned": scanned, "redacted": len(found)},
            "facts": {"scanned": facts, "redacted": changed_facts},
            **({"sources": {"scanned": source_scanned, "redacted": source_changed}} if source_scanned else {}),
            "kinds": dict(sorted((memory_kinds + fact_kinds).items()))}


def summary(result: dict) -> str:
    memories, facts = result["memories"], result["facts"]
    lines = [f"  Workspace {result['workspace']}: {memories['redacted']} of {memories['scanned']} memories "
             f"and {facts['redacted']} of {facts['scanned']} facts hold secrets."]
    width = max((len(kind) for kind in result["kinds"]), default=0)
    lines += [f"    {kind:<{width}}  {count}" for kind, count in result["kinds"].items()]
    sources = result.get('sources', {})
    if sources.get('redacted'):
        lines.append(f"  Source snapshots: {sources['redacted']} of {sources['scanned']} hold secrets.")
    if not memories["redacted"] and not facts["redacted"] and not sources.get('redacted'):
        return lines[0]
    lines.append("  Redacted; changed memories were embedded again." if result["applied"] else
                 "  Dry run: nothing changed. Run 'istaryo scrub --apply' to redact them.")
    return "\n".join(lines)


def main() -> None:
    _install_signals()
    parser = argparse.ArgumentParser(prog="istaryo scrub",
                                     description="Find secrets stored in a workspace's memories and facts. "
                                                 "Previews unless --apply.")
    parser.add_argument("--workspace", default=None, help="Workspace to scrub (default: the active one)")
    parser.add_argument("--apply", action="store_true", help="Redact them and embed changed memories again")
    args = parser.parse_args()
    print(summary(scrub(args.workspace, apply=args.apply)))


if __name__ == "__main__":
    main()
