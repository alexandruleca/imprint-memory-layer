"""Re-tag existing memories with the current tagger pipeline.

Scrolls all chunks (or filtered by project/workspace), runs
``build_payload_tags`` with LLM tagging, and updates ``tags`` + ``topics``
in-place via Qdrant ``set_payload``.

By default skips chunks already marked ``llm_tagged: True`` — re-running
retag is idempotent.  Use ``--all`` to force re-tagging of everything.
``--pending`` tags only the background tagging backlog, newest first: the
memories learn and ingest left for the dashboard's background job (ADR 0067).

Usage:
    python -m imprint.cli_retag [--project NAME] [--workspace NAME]
                                [--batch-size N] [--dry-run] [--all]
    python -m imprint.cli_retag --pending [--project NAME] [--workspace NAME]
"""

from __future__ import annotations

import argparse
import sys

from qdrant_client import models as qm

from . import tag_backlog, tagger, vectorstore
from .progress import Task
from ._cli_signals import install as _install_signals

_install_signals()


_SCROLL_BATCH = 100


def _build_scroll_filter(
    project: str = "",
    include_tagged: bool = False,
) -> qm.Filter | None:
    must: list = []
    must_not: list = []
    if project:
        must.append(qm.FieldCondition(
            key="project", match=qm.MatchValue(value=project),
        ))
    should: list = []
    if not include_tagged:
        # Not yet LLM-tagged, or tagged with the empty "finding" a failed
        # classification used to be stored as (no topics, no domains): retag
        # repairs those.
        should = [
            qm.Filter(must_not=[qm.FieldCondition(key="llm_tagged", match=qm.MatchValue(value=True))]),
            qm.Filter(must=[
                qm.FieldCondition(key="llm_tagged", match=qm.MatchValue(value=True)),
                qm.FieldCondition(key="type", match=qm.MatchValue(value="finding")),
                qm.IsEmptyCondition(is_empty=qm.PayloadField(key="tags.topics")),
                qm.IsEmptyCondition(is_empty=qm.PayloadField(key="tags.domain")),
            ]),
        ]
    if not must and not must_not and not should:
        return None
    return qm.Filter(must=must or None, must_not=must_not or None, should=should or None)


def retag(
    project: str = "",
    workspace: str | None = None,
    batch_size: int = 50,
    dry_run: bool = False,
    all_tagged: bool = False,
) -> tuple[int, int]:
    """Re-tag memories.  Returns (updated, total_scanned).

    When ``all_tagged`` is False (default), skips chunks already marked
    ``llm_tagged: True`` so retag is idempotent across runs.
    """
    client, coll = vectorstore._ensure_collection(workspace)
    scroll_filter = _build_scroll_filter(project, include_tagged=all_tagged)

    # Pre-count so the dashboard progress bar has a denominator. Approximate
    # count is fine — we refine against scanned if it ends up higher.
    try:
        total = client.count(
            collection_name=coll, count_filter=scroll_filter, exact=False,
        ).count
    except Exception:
        total = 0

    updated = 0
    scanned = 0
    offset = None
    batch_updates: list[tuple[str, dict, str]] = []  # (point_id, new_tags, new_type)
    workers = tag_backlog.concurrency()

    with Task("retag", phase="llm_tagging", unit="memories", total=total,
              projects=[project] if project else []) as task:
        while True:
            points, offset = client.scroll(
                collection_name=coll,
                limit=_SCROLL_BATCH,
                offset=offset,
                scroll_filter=scroll_filter,
                with_payload=["content", "source", "tags"],
                with_vectors=False,
            )

            # Re-derive tags with LLM enabled (unified classification), keeping
            # deterministic fields the re-derivation leaves blank;
            # tagger.llm_concurrency memories are classified at once.
            for start in range(0, len(points), workers):
                group = points[start:start + workers]
                classified = tag_backlog.classify_all([pt.payload or {} for pt in group], workspace, workers)
                for pt, (new_tags, new_type) in zip(group, classified):
                    scanned += 1
                    batch_updates.append((pt.id, new_tags, new_type))
                    task.update(scanned, total=max(total, scanned), detail=(pt.payload or {}).get("source", ""))

                if len(batch_updates) >= batch_size:
                    if not dry_run:
                        _flush_updates(client, coll, batch_updates, workspace=workspace)
                    updated += len(batch_updates)
                    task.update(stored=updated)
                    batch_updates = []

            if offset is None:
                break

        # Flush remaining
        if batch_updates:
            if not dry_run:
                _flush_updates(client, coll, batch_updates, workspace=workspace)
            updated += len(batch_updates)

        task.update(scanned, total=max(total, scanned), stored=updated, detail="")
        mode = " [--all]" if all_tagged else ""
        task.finish(f"Done: {updated:,} retagged out of {scanned:,} scanned{mode}{' [DRY RUN]' if dry_run else ''}")
    return updated, scanned


def retag_pending(project: str = "", workspace: str | None = None) -> int:
    """Tag the background tagging backlog in the foreground, newest first.
    Returns how many memories were tagged."""
    total = tag_backlog.pending_count(workspace, project)
    with Task("retag", phase="llm_tagging", unit="memories", total=total,
              projects=[project] if project else []) as task:
        def tagged_one(n: int) -> None:
            task.update(n, total=max(total, n), stored=n)

        tagged, _ = tag_backlog.drain(workspace, project=project, on_tagged=tagged_one)
        task.finish(f"Done: {tagged:,} memories waiting for LLM tagging tagged")
    return tagged


def _flush_updates(
    client, coll: str, updates: list[tuple[str, dict, str]], workspace: str | None = None,
) -> None:
    """Batch-update tags + type payloads.

    ``llm_tagged: True`` is stamped whenever the LLM produced a type (i.e.
    the LLM classification succeeded) so future retag runs can skip this
    point, and ``tagged_at`` lets sync carry the new tags to peers.
    """
    vectorstore.set_classifications(client, coll, updates, workspace=workspace)


def main():
    parser = argparse.ArgumentParser(
        description="Re-tag existing memories with current tagger pipeline",
    )
    parser.add_argument("--project", default="", help="Filter by project name")
    parser.add_argument("--workspace", default=None, help="Target workspace")
    parser.add_argument("--batch-size", type=int, default=50, help="Flush every N updates")
    parser.add_argument("--dry-run", action="store_true", help="Scan and tag but don't write")
    parser.add_argument(
        "--all", dest="all_tagged", action="store_true",
        help="Re-tag everything, even chunks already marked llm_tagged",
    )
    parser.add_argument(
        "--pending", action="store_true",
        help="Tag only the memories waiting for background LLM tagging, newest first",
    )
    args = parser.parse_args()
    if args.pending and (args.all_tagged or args.dry_run):
        parser.error("--pending tags the background tagging backlog; it cannot be combined with --all or --dry-run")

    provider = tagger._get_llm_provider()
    mode = ("memories waiting for LLM tagging" if args.pending
            else "all chunks" if args.all_tagged else "untagged chunks only")
    print(f"\n  Retag using provider: {provider} ({mode})", file=sys.stderr)
    if args.pending:
        retag_pending(project=args.project, workspace=args.workspace)
        return

    retag(
        project=args.project,
        workspace=args.workspace,
        batch_size=args.batch_size,
        dry_run=args.dry_run,
        all_tagged=args.all_tagged,
    )


if __name__ == "__main__":
    main()
