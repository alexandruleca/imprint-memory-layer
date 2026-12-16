"""Imprint Graph — hierarchical bubble visualization of memory.

Server-side aggregation via Qdrant facets. Frontend renders with G6 v5
(AntV) for Neo4j-style combo clustering with drill-down.

Zero build step. G6 loaded via CDN. Handles 100k+ memories by never
sending more than ~500 nodes to the browser at once.

Usage: python -m imprint.cli_viz [--port 8420]
"""

import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
import platform as plat
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from imprint import config, vectorstore as vs, imprint_graph as kg
from imprint import topics as _topics
from imprint import chat as chat_mod, chat_store
from imprint.http_security import (FRAME_HEADERS, from_another_site, local_host, loopback_address, opens_a_page,
                                   own_origin)
from qdrant_client import models as qm

DEFAULT_PORT = 8420

from imprint.project_associations import project_filter


PROJECT_COLORS = [
    "#ff6b6b", "#4ecdc4", "#60a5fa", "#a78bfa", "#fbbf24",
    "#f472b6", "#34d399", "#ff8c42", "#818cf8", "#fb923c",
    "#2dd4bf", "#e879f9", "#facc15", "#38bdf8", "#a3e635",
]

TYPE_COLORS = {
    "decision": "#ff6b6b", "pattern": "#4ecdc4", "bug": "#ff8c42",
    "preference": "#a78bfa", "architecture": "#60a5fa", "milestone": "#34d399",
    "finding": "#fbbf24", "conversation": "#f472b6",
}


def _project_color(name: str) -> str:
    h = int(hashlib.md5(name.encode()).hexdigest(), 16)
    return PROJECT_COLORS[h % len(PROJECT_COLORS)]


def _extract_label(content: str, source: str = "", fallback: str = "") -> str:
    for line in content.split("\n"):
        line = line.strip()
        if line and len(line) > 10 and not line.startswith(("[", "import ", "from ", "#", "---", "```")):
            return line[:80]
    return source or fallback or "memory"


# ── Backend API functions ──────────────────────────────────────


def _facet(
    key: str,
    limit: int = 100,
    filt: qm.Filter | None = None,
    workspace: str | None = None,
) -> list[tuple[str, int]]:
    """Facet counts with optional filter. Index-based, no scan."""
    client, coll = vs._ensure_collection(workspace)
    try:
        if key == "project":
            from imprint.project_associations import project_counts
            return project_counts(workspace, filt, limit)
        resp = client.facet(
            collection_name=coll,
            key=key,
            facet_filter=filt,
            limit=limit,
        )
        return [(hit.value, hit.count) for hit in resp.hits]
    except Exception:
        return []


def build_overview(filters: dict | None = None) -> dict:
    """Project-level aggregation. Returns bubble data for overview."""
    client, coll = vs._ensure_collection()
    try:
        info = client.get_collection(coll)
        total = info.points_count or 0
    except Exception:
        return {"projects": [], "total": 0, "version": int(time.time()), "facets": {}}

    if total == 0:
        return {"projects": [], "total": 0, "version": int(time.time()), "facets": {}}

    # Build global filter from query params
    global_filter = _build_global_filter(filters) if filters else None

    # Global facets for filter sidebar
    type_facets = _facet("type", 20, global_filter)
    lang_facets = _facet("tags.lang", 30, global_filter)
    domain_facets = _facet("tags.domain", 50, global_filter)
    layer_facets = _facet("tags.layer", 20, global_filter)

    # Project facets
    project_facets = _facet("project", 100, global_filter)

    def describe(name: str, count: int) -> dict:
        proj_must = [project_filter(name)]
        if global_filter and global_filter.must:
            proj_must.extend(global_filter.must)
        proj_filter = qm.Filter(must=proj_must)

        type_in_proj = _facet("type", 20, proj_filter)
        domain_in_proj = _facet("tags.domain", 10, proj_filter)
        lang_in_proj = _facet("tags.lang", 5, proj_filter)

        return {
            "id": f"proj_{name}",
            "name": name,
            "count": count,
            "types": {v: c for v, c in type_in_proj if v},
            "color": _project_color(name),
            "topDomains": [v for v, _ in domain_in_proj[:5] if v],
            "topLangs": [v for v, _ in lang_in_proj[:3] if v],
        }

    # Three facets per project: ask Qdrant for several projects at once.
    from concurrent.futures import ThreadPoolExecutor
    named = [(name, count) for name, count in project_facets if name]
    with ThreadPoolExecutor(max_workers=8) as pool:
        projects = list(pool.map(lambda item: describe(*item), named))

    return {
        "projects": sorted(projects, key=lambda p: -p["count"]),
        "total": total,
        "version": int(time.time()),
        "facets": {
            "types": [(v, c) for v, c in type_facets if v],
            "langs": [(v, c) for v, c in lang_facets if v],
            "domains": [(v, c) for v, c in domain_facets if v],
            "layers": [(v, c) for v, c in layer_facets if v],
        },
    }


def build_project_list(workspace: str | None = None) -> dict:
    """Every project with its memory count and colour, largest first, and the
    workspace's total: what the dashboard's project rails, filters and pickers
    need. One facet (two with linked sources) instead of build_overview's
    three per project, so it stays cheap while the workspace is written."""
    client, coll = vs._ensure_collection(workspace)
    try:
        total = client.get_collection(coll).points_count or 0
    except Exception:
        return {"projects": [], "total": 0}
    if total == 0:
        return {"projects": [], "total": 0}
    projects = [{"name": name, "count": count, "color": _project_color(name)}
                for name, count in _facet("project", 100_000, workspace=workspace) if name]
    return {"projects": projects, "total": total}


def _build_global_filter(filters: dict) -> qm.Filter | None:
    """Build Qdrant filter from query param dict."""
    must = []
    if filters.get("type"):
        vals = filters["type"] if isinstance(filters["type"], list) else [filters["type"]]
        must.append(qm.FieldCondition(key="type", match=qm.MatchAny(any=vals)))
    if filters.get("lang"):
        vals = filters["lang"] if isinstance(filters["lang"], list) else [filters["lang"]]
        must.append(qm.FieldCondition(key="tags.lang", match=qm.MatchAny(any=vals)))
    if filters.get("domain"):
        vals = filters["domain"] if isinstance(filters["domain"], list) else [filters["domain"]]
        must.append(qm.FieldCondition(key="tags.domain", match=qm.MatchAny(any=vals)))
    if filters.get("layer"):
        vals = filters["layer"] if isinstance(filters["layer"], list) else [filters["layer"]]
        must.append(qm.FieldCondition(key="tags.layer", match=qm.MatchAny(any=vals)))
    return qm.Filter(must=must) if must else None


def build_project_detail(project_name: str, filters: dict | None = None) -> dict:
    """Type, domain, language and topic breakdown for one project."""
    proj_must = [project_filter(project_name)]
    if filters:
        gf = _build_global_filter(filters)
        if gf and gf.must:
            proj_must.extend(gf.must)
    proj_filter = qm.Filter(must=proj_must)

    type_facets = _facet("type", 20, proj_filter)
    domain_facets = _facet("tags.domain", 30, proj_filter)
    lang_facets = _facet("tags.lang", 20, proj_filter)
    # Every spelling of a topic counts under one name (ADR 0198).
    topic_facets = _topics.merge(_facet("tags.topics", 120, proj_filter))[:40]

    total_count = sum(c for _, c in type_facets)

    return {
        "project": project_name,
        "count": total_count,
        "color": _project_color(project_name),
        "types": [{"name": v, "count": c} for v, c in type_facets if v],
        "domains": [{"name": v, "count": c} for v, c in domain_facets if v],
        "langs": [{"name": v, "count": c} for v, c in lang_facets if v],
        "topics": [{"name": v, "count": c} for v, c in topic_facets if v],
    }


def build_node_page(project: str = "", type_: str = "", domain: str = "",
                    lang: str = "", limit: int = 500, offset_id: str = "") -> dict:
    """Paginated leaf nodes with filters."""
    client, coll = vs._ensure_collection()

    must = []
    if project:
        must.append(project_filter(project))
    if type_:
        must.append(qm.FieldCondition(key="type", match=qm.MatchValue(value=type_)))
    if domain:
        must.append(qm.FieldCondition(key="tags.domain", match=qm.MatchValue(value=domain)))
    if lang:
        must.append(qm.FieldCondition(key="tags.lang", match=qm.MatchValue(value=lang)))

    filt = qm.Filter(must=must) if must else None

    try:
        count_result = client.count(collection_name=coll, count_filter=filt, exact=False)
        total = count_result.count
    except Exception:
        total = 0

    try:
        pts, next_offset = client.scroll(
            collection_name=coll,
            scroll_filter=filt,
            limit=limit,
            offset=offset_id if offset_id else None,
            with_payload=["_mid", "content", "project", "type", "source", "tags", "timestamp"],
            with_vectors=False,
        )
    except Exception:
        pts = []
        next_offset = None

    nodes = []
    for p in pts:
        pl = p.payload or {}
        nodes.append({
            "id": pl.get("_mid", ""),
            "label": _extract_label(pl.get("content", ""), pl.get("source", "")),
            "content": (pl.get("content", "") or "")[:500],
            "type": pl.get("type", ""),
            "project": pl.get("project", ""),
            "source": pl.get("source", ""),
            "tags": pl.get("tags", {}),
        })

    return {
        "nodes": nodes,
        "total": total,
        "hasMore": next_offset is not None,
        "nextOffset": str(next_offset) if next_offset else None,
    }


def search_nodes(query: str, project: str = "", type_: str = "",
                 domain: str = "", limit: int = 20, mode: str = "hybrid", workspace: str | None = None) -> dict:
    """Semantic search wrapper. ``notes`` says when search ran without its
    semantic channel (ADR 0356)."""
    tag_filters = {}
    if domain:
        tag_filters["domain"] = [domain]

    notes: list[str] = []
    results = vs.search(
        query=query,
        limit=limit,
        project=project,
        type=type_,
        tag_filters=tag_filters if tag_filters else None, mode=mode, workspace=workspace, notes=notes,
    )
    for row in results:
        row["label"] = _extract_label(row.get("content", ""), row.get("source", ""))
    return {"nodes": results, "notes": notes}


def get_memory(node_id: str, workspace: str | None = None) -> dict:
    """Get full memory content by ID (no truncation)."""
    client, coll = vs._ensure_collection(workspace)
    try:
        point_id = vs.resolve_point_id(node_id)
    except ValueError:
        return {"error": "not found"}
    # A failing store raises: "not found" would tell the caller the id is wrong.
    points = client.retrieve(coll, ids=[point_id], with_payload=True, with_vectors=False)
    if not points:
        return {"error": "not found"}
    p = points[0]
    pay = p.payload or {}
    from . import origin as write_origin
    from .device import context, provenance
    tags = pay.get("tags", {})
    return {
        "id": node_id,
        "content": pay.get("content", ""),
        "project": pay.get("project", ""),
        "type": pay.get("type", ""),
        "source": pay.get("source", ""),
        "label": _extract_label(pay.get("content", ""), pay.get("source", "")),
        "tags": tags,
        "timestamp": pay.get("timestamp"),
        "source_hash": pay.get("source_hash", ""),
        "source_mtime": pay.get("source_mtime", 0),
        "source_type": pay.get("source_type", ""),
        **write_origin.taken_by(pay),
        "chunk_index": pay.get("chunk_index", 0),
        **{key: pay[key] for key in vs.SPAN_FIELDS if key in pay},
        **({'source_read': {'tool': 'read_source', 'args': {'source': pay['source'],
            'project': pay.get('project', ''), 'version': pay['source_version']}}}
           if pay.get('source_version') else {}),
        **provenance(pay),
        "path_context": context(pay, workspace),
    }


def get_neighbors(node_id: str, k: int = 10, workspace: str | None = None) -> dict:
    """On-demand KNN for a single node."""
    client, coll = vs._ensure_collection(workspace)
    try:
        point_uuid = vs.resolve_point_id(node_id)
    except ValueError:
        return {"source": node_id, "neighbors": []}

    # A failing store raises: "no neighbors" would tell the caller the id is wrong.
    pts = client.retrieve(
        collection_name=coll,
        ids=[point_uuid],
        with_vectors=True,
        with_payload=["_mid"],
    )

    if not pts:
        return {"source": node_id, "neighbors": []}

    vec = pts[0].vector
    if isinstance(vec, dict):
        vec = vec.get(config.QDRANT_VECTOR_NAME)

    hits = client.query_points(
        collection_name=coll,
        query=vec,
        using=config.QDRANT_VECTOR_NAME,
        limit=k + 1,
        with_payload=["_mid", "content", "project", "type", "source", "tags", "doc_metadata.made_by"],
    ).points

    from . import origin as write_origin
    neighbors = []
    for h in hits:
        pl = h.payload or {}
        mid = pl.get("_mid", "")
        if str(h.id) == point_uuid:
            continue
        neighbors.append({
            "id": mid,
            "label": _extract_label(pl.get("content", ""), pl.get("source", "")),
            "similarity": round(max(0.0, float(h.score)), 3),
            "project": pl.get("project", ""),
            "type": pl.get("type", ""),
            "source": pl.get("source", ""),
            "content": (pl.get("content", "") or "")[:300],
            "tags": pl.get("tags", {}),
            **write_origin.taken_by(pl),
        })

    return {"source": node_id, "neighbors": neighbors[:k]}


# ── Statistics ──────────────────────────────────────────────────

def build_stats() -> dict:
    """Build statistics overview."""
    client, coll = vs._ensure_collection()
    try:
        info = client.get_collection(coll)
        total = info.points_count or 0
    except Exception:
        total = 0

    stats = {"total": total, "types": [], "langs": [], "domains": [], "layers": [], "topics": [], "timeline": []}

    try:
        for key, target in [("project", None), ("type", "types"), ("tags.lang", "langs"),
                            ("tags.domain", "domains"), ("tags.layer", "layers"),
                            ("tags.topics", "topics")]:
            facet_result = client.facet(coll, key, limit=60 if key == "tags.topics" else 20)
            items = [(h.value, h.count) for h in facet_result.hits]
            if key == "tags.topics":
                items = _topics.merge(items)[:20]
            if target:
                stats[target] = items
            else:
                stats["projects"] = items
    except Exception:
        pass

    # Timeline histogram — scroll recent 1000 by timestamp, bucket by month
    try:
        points, _ = client.scroll(coll, limit=1000, with_payload=["timestamp"],
                                  order_by=qm.OrderBy(key="timestamp", direction="desc"))
        import datetime
        buckets: dict[str, int] = {}
        for p in points:
            ts = (p.payload or {}).get("timestamp")
            if ts:
                dt = datetime.datetime.fromtimestamp(ts)
                key = dt.strftime("%Y-%m")
                buckets[key] = buckets.get(key, 0) + 1
        stats["timeline"] = sorted(buckets.items())[-12:]  # last 12 months
    except Exception:
        pass

    return stats


# ── Cross-project similarity ──────────────────────────────────────

def build_cross_project_similarity(sample_per_project: int = 5, k: int = 5) -> dict:
    """Sample vectors from each project, find cross-project neighbors."""
    return _cached(("cross-project", sample_per_project, k),
                   lambda: _cross_project_similarity(sample_per_project, k))


def _cross_project_similarity(sample_per_project: int, k: int) -> dict:
    client, coll = vs._ensure_collection()

    # Get projects via facet
    try:
        facet_result = client.facet(coll, "project", limit=50)
        projects = [(h.value, h.count) for h in facet_result.hits]
    except Exception:
        return {"edges": [], "pairs": {}}

    if len(projects) < 2:
        return {"edges": [], "pairs": {}}

    # Sample vectors from each project
    project_vectors: dict[str, list] = {}
    for proj_name, _ in projects:
        try:
            pts, _ = client.scroll(
                coll,
                scroll_filter=qm.Filter(must=[
                    project_filter(proj_name)
                ]),
                limit=sample_per_project,
                with_vectors=True,
                with_payload=True,
            )
            project_vectors[proj_name] = pts
        except Exception:
            continue

    # For each sample, find KNN and count cross-project hits
    edge_counts: dict[tuple, int] = {}
    edge_pairs: dict[str, list] = {}

    for proj_name, pts in project_vectors.items():
        for pt in pts:
            vec = pt.vector
            if isinstance(vec, dict):
                vec = vec.get(config.QDRANT_VECTOR_NAME, list(vec.values())[0] if vec else None)
            if not vec:
                continue
            try:
                results = client.query_points(
                    coll, query=vec, using=config.QDRANT_VECTOR_NAME,
                    limit=k, with_payload=["project", "_mid"],
                )
                for r in results.points:
                    other_proj = (r.payload or {}).get("project", "")
                    if other_proj and other_proj != proj_name:
                        key = tuple(sorted([proj_name, other_proj]))
                        edge_counts[key] = edge_counts.get(key, 0) + 1
                        pair_key = f"{key[0]}||{key[1]}"
                        if pair_key not in edge_pairs:
                            edge_pairs[pair_key] = []
                        if len(edge_pairs[pair_key]) < 3:
                            edge_pairs[pair_key].append({
                                "from_project": proj_name,
                                "to_project": other_proj,
                                "similarity": round(r.score, 3) if hasattr(r, 'score') else 0,
                            })
            except Exception:
                continue

    # Build edge list sorted by weight
    edges = sorted([
        {"source": k[0], "target": k[1], "weight": v}
        for k, v in edge_counts.items()
    ], key=lambda e: e["weight"], reverse=True)[:20]

    return {"edges": edges, "pairs": edge_pairs}


# ── Timeline ──────────────────────────────────────────────────────

def build_timeline(project: str = "", limit: int = 500) -> dict:
    """Build timeline data — memories bucketed by time period."""
    client, coll = vs._ensure_collection()
    filters = []
    if project:
        filters.append(project_filter(project))

    scroll_filter = qm.Filter(must=filters) if filters else None
    points, _next = client.scroll(
        coll,
        scroll_filter=scroll_filter,
        limit=limit,
        with_payload=True,
        order_by=qm.OrderBy(key="timestamp", direction="desc"),
    )

    items = []
    for p in points:
        pay = p.payload or {}
        tags = pay.get("tags", {})
        ts = pay.get("timestamp") or pay.get("source_mtime") or 0
        items.append({
            "id": pay.get("_mid", str(p.id)),
            "timestamp": ts,
            "project": pay.get("project", ""),
            "type": pay.get("type", ""),
            "source": pay.get("source", ""),
            "label": _extract_label(pay.get("content", ""), pay.get("source", "")),
            "content": (pay.get("content") or "")[:500],
            "tags": tags,
        })

    # Bucket by month
    buckets: dict[str, list] = {}
    for item in items:
        if item["timestamp"]:
            import datetime
            dt = datetime.datetime.fromtimestamp(item["timestamp"])
            key = dt.strftime("%Y-%m")
        else:
            key = "unknown"
        buckets.setdefault(key, []).append(item)

    return {"items": items, "buckets": {k: len(v) for k, v in buckets.items()}, "total": len(items)}


# ── Knowledge graph ──────────────────────────────────────────────

PREDICATE_COLORS = {
    "uses": "#60a5fa", "depends_on": "#60a5fa", "imports": "#60a5fa",
    "has": "#4ecdc4", "contains": "#4ecdc4", "defines": "#4ecdc4",
    "is": "#a78bfa", "is_a": "#a78bfa", "type_of": "#a78bfa",
    "created_by": "#f472b6", "authored_by": "#f472b6",
    "relates_to": "#fbbf24", "connected_to": "#fbbf24",
}

def _predicate_color(pred: str) -> str:
    p = pred.lower().replace(" ", "_")
    for k, v in PREDICATE_COLORS.items():
        if k in p:
            return v
    return "#8892b0"


def build_kg_data(subject: str = "", limit: int = 200) -> dict:
    """Build knowledge graph visualization data from facts."""
    facts = kg.query(subject=subject, active_only=False, limit=limit)
    if not facts:
        return {"nodes": [], "edges": [], "total": 0}

    entities: dict[str, dict] = {}
    edges = []

    for f in facts:
        # Add subject entity
        if f["subject"] not in entities:
            entities[f["subject"]] = {"id": f["subject"], "label": f["subject"], "connections": 0}
        entities[f["subject"]]["connections"] += 1

        # Add object entity
        if f["object"] not in entities:
            entities[f["object"]] = {"id": f["object"], "label": f["object"], "connections": 0}
        entities[f["object"]]["connections"] += 1

        edges.append({
            "id": f"kg_e_{f['id']}",
            "source": f["subject"],
            "target": f["object"],
            "label": f["predicate"],
            "color": _predicate_color(f["predicate"]),
            "ended": f["ended"] is not None,
            "timestamp": f["valid_from"],
            "source_ref": f["source"],
        })

    nodes = list(entities.values())
    return {"nodes": nodes, "edges": edges, "total": len(facts)}


# ── Source lineage (chunk siblings) ───────────────────────────────

def build_source_lineage(source_key: str, workspace: str | None = None) -> dict:
    """Return all chunks sharing the same source, ordered by chunk_index."""
    client, coll = vs._ensure_collection(workspace)
    filt = qm.Filter(must=[
        qm.FieldCondition(key="source", match=qm.MatchValue(value=source_key)),
    ])
    # Points scroll in id order, not chunk order: read every page before
    # sorting, or a long source would show a scattered sample of its chunks.
    points, offset = [], None
    while True:
        page, offset = client.scroll(
            coll, scroll_filter=filt, limit=500, offset=offset,
            with_payload=True, with_vectors=False,
        )
        points.extend(page)
        if offset is None:
            break
    chunks = []
    for p in points:
        pay = p.payload or {}
        tags = pay.get("tags", {})
        chunks.append({
            "id": pay.get("_mid", str(p.id)),
            "chunk_index": pay.get("chunk_index", 0),
            "content": (pay.get("content") or "")[:500],
            "label": _extract_label(pay.get("content", ""), pay.get("source", "")),
            "project": pay.get("project", ""),
            "type": pay.get("type", ""),
            "tags": tags,
            "timestamp": pay.get("timestamp", 0),
        })
    chunks.sort(key=lambda c: c["chunk_index"])
    return {
        "source": source_key,
        "total": len(chunks),
        "chunks": chunks,
    }


# ── Topic overview ─────────────────────────────────────────────────

TOPIC_SORTS = ("count", "name")
#: Every topic's count is one facet request; this bounds it far above any
#: workspace seen (thousands of topics), not at the 100 the page once showed.
_TOPIC_FACET_LIMIT = 100_000


def build_topic_overview(filters: dict | None = None, q: str = "", sort: str = "count",
                         offset: int = 0, limit: int = 100) -> dict:
    """One page of the workspace's topics (ADR 0150).

    Every topic is counted from the facet index; ``q`` keeps the names that
    contain it (case-insensitive), ``sort`` orders them by count (largest
    first) or name, and ``offset``/``limit`` cut the page. Only the page's
    topics get their per-topic project and language breakdown. ``matched``
    is how many topics the search kept, ``topic_count`` how many there are.
    """
    client, coll = vs._ensure_collection()
    filt = _build_global_filter(filters) if filters else None
    if sort not in TOPIC_SORTS:
        raise ValueError(f"sort must be one of {', '.join(TOPIC_SORTS)}")
    offset, limit = max(0, int(offset)), max(1, int(limit))

    # Every spelling of a topic counts under one name (ADR 0198).
    every = [(name, count) for name, count in _topics.merge(_facet("tags.topics", _TOPIC_FACET_LIMIT, filt)) if name]
    needle = q.strip().lower()
    matched = [(name, count) for name, count in every if needle in name.lower()] if needle else every
    if sort == "name":
        matched.sort(key=lambda item: (item[0].lower(), item[0]))
    else:
        matched.sort(key=lambda item: (-item[1], item[0].lower()))
    page = {
        "total": sum(count for _, count in matched),
        "matched": len(matched),
        "topic_count": len(every),
        "offset": offset,
        "limit": limit,
        "sort": sort,
        "q": q,
    }
    if not every:
        return {"topics": [], **page, "facets": {}}

    topics = []
    for name, count in matched[offset:offset + limit]:
        # Per-topic sub-facets, for this page only
        topic_must = [_topics.condition(name)]
        if filt and filt.must:
            topic_must.extend(filt.must)
        topic_filter = qm.Filter(must=topic_must)
        proj_facets = _facet("project", 5, topic_filter)
        lang_facets = _facet("tags.lang", 3, topic_filter)
        topics.append({
            "id": f"topic_{name}",
            "name": name,
            "count": count,
            "topProjects": [p for p, _ in proj_facets if p],
            "topLangs": [l for l, _ in lang_facets if l],
            "color": _project_color(name),
        })

    # Global facets
    facets = {
        "projects": _facet("project", 50, filt),
        "langs": _facet("tags.lang", 30, filt),
        "domains": _facet("tags.domain", 50, filt),
    }
    return {"topics": topics, **page, "facets": facets}


_TOPIC_GROUP_PAYLOAD = ["_mid", "project", "source", "source_type", "chunk_index"]
_TOPIC_CHUNK_PAYLOAD = ["_mid", "content", "project", "type", "source", "source_type", "chunk_index", "tags"]


def build_topic_detail(topic_name: str, project: str | None = None, offset: int = 0,
                       limit: int | None = None, q: str = "") -> dict:
    """A topic's memories grouped by the source they came from, largest group
    first, optionally within one project. Conversations are named by their
    first question.

    With ``limit`` only that page of groups carries its passages (ADR 0150):
    the grouping reads ids and source fields alone, then the page's memories
    are fetched. ``q`` keeps the groups whose title or source key contains it.
    ``source_count`` is how many groups matched; ``total`` stays the topic's
    memory count (within ``project``)."""
    from imprint import source_snapshots
    client, coll = vs._ensure_collection()
    must = [_topics.condition(topic_name)]
    if project is not None:
        must.append(project_filter(project))
    filt = qm.Filter(must=must)
    paged = limit is not None
    points, next_offset = [], None
    while True:
        batch, next_offset = client.scroll(
            coll, scroll_filter=filt, limit=256 if not paged else 1024, offset=next_offset,
            with_payload=_TOPIC_GROUP_PAYLOAD if paged else _TOPIC_CHUNK_PAYLOAD,
            with_vectors=False,
        )
        points.extend(batch)
        if next_offset is None:
            break
    titles = source_snapshots.conversation_titles()
    groups: dict[tuple[str, str], dict] = {}
    members: dict[tuple[str, str], list] = {}
    for p in points:
        pay = p.payload or {}
        source = pay.get("source", "")
        key = (pay.get("project", ""), source)
        groups.setdefault(key, {
            "source": source,
            "project": pay.get("project", ""),
            "source_type": pay.get("source_type", ""),
            "title": titles.get(source, ""),
            "chunks": [],
        })
        members.setdefault(key, []).append(p)
    keys = sorted(groups, key=lambda k: (-len(members[k]), k[1], k[0]))
    needle = q.strip().lower()
    if needle:
        keys = [k for k in keys if needle in groups[k]["source"].lower() or needle in groups[k]["title"].lower()]
    shown = keys[max(0, int(offset)):max(0, int(offset)) + max(1, int(limit))] if paged else keys
    if paged:
        wanted = [p.id for k in shown for p in members[k]]
        full = {}
        for start in range(0, len(wanted), 512):
            for record in client.retrieve(coll, ids=wanted[start:start + 512],
                                          with_payload=_TOPIC_CHUNK_PAYLOAD, with_vectors=False):
                full[record.id] = record
        for k in shown:
            members[k] = [full.get(p.id, p) for p in members[k]]
    sources = []
    for k in shown:
        group = groups[k]
        for p in members[k]:
            pay = p.payload or {}
            group["chunks"].append({
                "id": pay.get("_mid", str(p.id)),
                "label": _extract_label(pay.get("content", ""), group["source"]),
                "type": pay.get("type", ""),
                "chunk_index": pay.get("chunk_index", 0),
                "tags": pay.get("tags", {}),
                "content": (pay.get("content") or "")[:300],
            })
        group["chunks"].sort(key=lambda c: c["chunk_index"])
        sources.append(group)
    detail = {
        "topic": topic_name,
        "project": project,
        "total": len(points),
        "projects": _facet("project", 20, filt),
        "sources": sources,
        "source_count": len(keys),
    }
    if paged:
        detail.update(offset=max(0, int(offset)), limit=max(1, int(limit)), q=q)
    return detail


def build_source_read(source: str, project: str | None = None, topic: str = "",
                      workspace: str | None = None) -> dict:
    """A source's full redacted snapshot, ready to read.

    The text arrives in blocks: a conversation's events, or a file cut where
    its chunks end. Each block lists the chunks that cover it and is marked
    when one of them carries ``topic``. A source stored before Imprint kept
    snapshots has none to read (ADR 0081).
    """
    from imprint import source_snapshots
    from imprint.project_associations import resolve
    snapshot = resolve(source, project, workspace)
    if snapshot is None:
        return {"source": source, "project": project, "available": False}
    meta, text = snapshot["metadata"], snapshot["text"]
    manifest = sorted(meta["manifest"], key=lambda row: row["start"])
    tagged: set[int] = set()
    if topic:
        client, coll = vs._ensure_collection(workspace)
        filt = qm.Filter(must=[
            qm.FieldCondition(key="source", match=qm.MatchValue(value=source)),
            qm.FieldCondition(key="project", match=qm.MatchValue(value=meta["project"])),
            _topics.condition(topic, workspace),
        ])
        offset = None
        while True:
            batch, offset = client.scroll(coll, scroll_filter=filt, limit=256, offset=offset,
                                          with_payload=["chunk_index"], with_vectors=False)
            tagged.update((p.payload or {}).get("chunk_index", -1) for p in batch)
            if offset is None:
                break
    title = ""
    if meta["kind"] == "conversation":
        from imprint.conversation_source import read, title as conversation_title
        blocks = read(text)
        title = meta.get('details', {}).get('title', '') if meta.get('details', {}).get('media') == 'audio' else conversation_title(text)
    else:
        blocks, cursor = [], 0
        for row in manifest + [{"end": len(text)}]:
            if row["end"] > cursor:
                blocks.append({"start": cursor, "end": row["end"], "text": text[cursor:row["end"]]})
                cursor = row["end"]
    # Blocks and chunks both advance through the text, so one pass pairs them.
    first = 0
    for block in blocks:
        while first < len(manifest) and manifest[first]["end"] <= block["start"]:
            first += 1
        covering = []
        for row in manifest[first:]:
            if row["start"] >= block["end"]:
                break
            covering.append(row["index"])
        block["chunks"] = covering
        block["match"] = any(index in tagged for index in covering)
    return {
        "source": source,
        "project": meta["project"],
        "kind": meta["kind"],
        "available": True,
        "title": title,
        "topic": topic,
        "total_chars": len(text),
        "chunk_count": len(manifest),
        "updated_at": meta.get("updated_at"),
        "details": meta.get("details", {}),
        "blocks": blocks,
    }


TOPIC_COLOR = "#a78bfa"
SOURCE_COLOR = "#94a3b8"
CHUNK_COLOR = "#64748b"


def _topic_color(name: str) -> str:
    h = int(hashlib.md5(("topic:" + name).encode()).hexdigest(), 16)
    palette = ["#a78bfa", "#f472b6", "#e879f9", "#fb7185", "#c084fc", "#818cf8"]
    return palette[h % len(palette)]


def _source_node(name: str, count: int, titles: dict[str, str], **extra) -> dict:
    """A source in the graph, named by its conversation's first question when it has one."""
    return {
        "id": f"src:{name}",
        "kind": "source",
        "label": titles.get(name) or name.rsplit("/", 1)[-1],
        "fullPath": name,
        "count": count,
        "color": SOURCE_COLOR,
        **extra,
    }


# A project's topic facet reads this many distinct topics. A topic among the
# overview's top 60 that is not in a project's top this-many holds too little
# of the project to rank among the topic's three largest projects.
_PROJECT_TOPIC_LIMIT = 2000


def _project_topic_counts(projects: list[str], topics: set[str], workspace: str | None) -> dict[str, dict[str, int]]:
    """topic -> {project: memories of the project (related members included) with the topic}."""
    from concurrent.futures import ThreadPoolExecutor
    from imprint.project_associations import project_filter

    def one(name: str) -> tuple[str, list[tuple[str, int]]]:
        return name, _topics.merge(_facet("tags.topics", _PROJECT_TOPIC_LIMIT, project_filter(name), workspace=workspace),
                                   workspace)

    out: dict[str, dict[str, int]] = {}
    if not projects or not topics:
        return out
    with ThreadPoolExecutor(max_workers=min(4, len(projects))) as pool:
        for name, facets in pool.map(one, projects):
            for tname, count in facets:
                if tname in topics and count > 0:
                    out.setdefault(tname, {})[name] = count
    return out


GRAPH_LENSES = ("", "topics")


def get_graph_scope(scope: str = "root", depth: int = 1, lens: str = "") -> dict:
    """The active workspace's graph scope, cached against the data fingerprint."""
    scope = scope or "root"
    lens = lens if lens in GRAPH_LENSES else ""
    return _cached(("graph", config.get_active_workspace(), scope, depth, lens),
                   lambda: build_graph_scope(scope, depth, lens=lens) if lens else build_graph_scope(scope, depth))


def build_graph_scope(
    scope: str = "root",
    depth: int = 1,
    workspace: str | None = None,
    lens: str = "",
) -> dict:
    """Obsidian-style unified graph. Returns nodes + edges for a scope.

    scope ∈ {root, project:<name>, topic:<name>, source:<key>, chunk:<mid>}.
    depth currently affects breadth only (top-K per facet). ``lens="topics"``
    draws the root as topics alone, linked to each other and grouped around
    hub topics (ADR 0199); other scopes ignore it.
    """
    scope = scope or "root"
    if lens not in GRAPH_LENSES:
        raise ValueError(f"lens must be one of {GRAPH_LENSES}")
    ws = workspace
    kind, _, val = scope.partition(":")
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    # Kinds listed only up to their cap: the dashboard says more exist.
    more: set[str] = set()

    def capped(kind_: str, items: list, cap: int) -> list:
        if len(items) >= cap:
            more.add(kind_)
        return items

    def add(node_id: str, payload: dict):
        if node_id not in nodes:
            nodes[node_id] = payload
        else:
            nodes[node_id].update({k: v for k, v in payload.items() if v is not None})

    def edge(s: str, t: str, weight: int, ekind: str):
        edges.append({
            "id": f"{ekind}:{s}->{t}",
            "source": s,
            "target": t,
            "weight": max(1, weight),
            "kind": ekind,
        })

    topic_cap = 20 + (depth - 1) * 10
    source_cap = 15 + (depth - 1) * 10
    from imprint import source_snapshots
    titles = source_snapshots.conversation_titles(ws)

    if kind == "root" and lens == "topics":
        # Topics alone, linked when memories carry them together more often
        # than their sizes predict, coloured by their group's hub (ADR 0199).
        cap = 60 + (depth - 1) * 20
        topic_map = _topics.topic_map(cap, ws)
        if topic_map["more"]:
            more.add("topic")
        hubs = topic_map["hubs"]
        per_project = _project_topic_counts(
            [name for name, _ in _facet("project", 50, workspace=ws) if name],
            {name for name, _ in topic_map["topics"]}, ws)
        for tname, tcount in topic_map["topics"]:
            ranked = sorted(per_project.get(tname, {}).items(), key=lambda pc: (-pc[1], pc[0]))[:3]
            add(f"topic:{tname}", {
                "id": f"topic:{tname}",
                "kind": "topic",
                "label": tname,
                "count": tcount,
                "color": _topic_color(hubs[tname]),
                "hub": hubs[tname] == tname,
                "group": f"topic:{hubs[tname]}",
                "projects": [{"name": p, "count": c} for p, c in ranked],
            })
        for (a, b), (strength, together) in sorted(topic_map["links"].items()):
            edge(f"topic:{a}", f"topic:{b}", round(strength * 10), "related")
            edges[-1].update(count=together, strength=round(strength, 3))

    elif kind == "root":
        proj_facets = capped("project", _facet("project", 50, workspace=ws), 50)
        for name, count in proj_facets:
            if not name:
                continue
            add(f"proj:{name}", {
                "id": f"proj:{name}",
                "kind": "project",
                "label": name,
                "count": count,
                "color": _project_color(name),
            })

        # Every spelling of a topic counts under one name (ADR 0198).
        topic_facets = capped("topic", _topics.merge(_facet("tags.topics", 300, workspace=ws), ws), 61)[:60]
        for tname, tcount in topic_facets:
            add(f"topic:{tname}", {
                "id": f"topic:{tname}",
                "kind": "topic",
                "label": tname,
                "count": tcount,
                "color": _topic_color(tname),
            })
        # Each topic links to the (at most) three projects holding most of it.
        # One topic facet per project, over the project's members including
        # related ones, replaces a project count per topic: hundreds of Qdrant
        # requests on a large workspace become one per project.
        per_project = _project_topic_counts(
            [n["label"] for n in nodes.values() if n["kind"] == "project"],
            {t for t, _ in topic_facets}, ws)
        for tname, _ in topic_facets:
            ranked = sorted(((c, p) for p, c in per_project.get(tname, {}).items()), key=lambda cp: (-cp[0], cp[1]))
            for pcount, pname in ranked[:3]:
                edge(f"proj:{pname}", f"topic:{tname}", pcount, "relates")

    elif kind == "project" and val:
        pfilt = qm.Filter(must=[project_filter(val)])
        total = sum(c for _, c in _facet("type", 20, pfilt, workspace=ws))
        add(f"proj:{val}", {
            "id": f"proj:{val}",
            "kind": "project",
            "label": val,
            "count": total,
            "color": _project_color(val),
            "focus": True,
        })
        merged = _topics.merge(_facet("tags.topics", topic_cap * 3, pfilt, workspace=ws), ws)
        for tname, tcount in capped("topic", merged, topic_cap + 1)[:topic_cap]:
            if not tname:
                continue
            add(f"topic:{tname}", {
                "id": f"topic:{tname}",
                "kind": "topic",
                "label": tname,
                "count": tcount,
                "color": _topic_color(tname),
            })
            edge(f"proj:{val}", f"topic:{tname}", tcount, "contains")
        for sname, scount in capped("source", _facet("source", source_cap, pfilt, workspace=ws), source_cap):
            if not sname:
                continue
            add(f"src:{sname}", _source_node(sname, scount, titles, project=val))
            edge(f"proj:{val}", f"src:{sname}", scount, "contains")

    elif kind == "topic" and val:
        # Memberships overlap across projects; the topic still counts points.
        client, coll = vs._ensure_collection(ws)
        # Every spelling of the topic (ADR 0198).
        tfilt = qm.Filter(must=[_topics.condition(val, ws)])
        total = client.count(coll, count_filter=tfilt, exact=True).count
        add(f"topic:{val}", {
            "id": f"topic:{val}",
            "kind": "topic",
            "label": val,
            "count": total,
            "color": _topic_color(val),
            "focus": True,
        })
        for pname, pcount in capped("project", _facet("project", 20, tfilt, workspace=ws), 20):
            if not pname:
                continue
            add(f"proj:{pname}", {
                "id": f"proj:{pname}",
                "kind": "project",
                "label": pname,
                "count": pcount,
                "color": _project_color(pname),
            })
            edge(f"proj:{pname}", f"topic:{val}", pcount, "relates")
        for sname, scount in capped("source", _facet("source", source_cap, tfilt, workspace=ws), source_cap):
            if not sname:
                continue
            add(f"src:{sname}", _source_node(sname, scount, titles))
            edge(f"src:{sname}", f"topic:{val}", scount, "relates")
        # The topics most often found with it, so the map can be walked
        # topic to topic (ADR 0199).
        try:
            related = _topics.related(val, ws)
        except Exception:
            related = []
        for row in related:
            nid = f"topic:{row['name']}"
            add(nid, {"id": nid, "kind": "topic", "label": row["name"], "count": row["count"],
                      "color": _topic_color(row["name"])})
            edge(f"topic:{val}", nid, round(row["strength"] * 10), "related")
            edges[-1].update(count=row["together"], strength=round(row["strength"], 3))

    elif kind == "source" and val:
        lineage = build_source_lineage(val, workspace=ws)
        chunk_cap = 40 + (depth - 1) * 20
        chunks = lineage.get("chunks", [])[:chunk_cap]
        if lineage.get("total", 0) > chunk_cap:
            more.add("chunk")
        proj_of_source = chunks[0]["project"] if chunks else ""
        add(f"src:{val}", _source_node(val, lineage.get("total", 0), titles, project=proj_of_source, focus=True))
        if proj_of_source:
            add(f"proj:{proj_of_source}", {
                "id": f"proj:{proj_of_source}",
                "kind": "project",
                "label": proj_of_source,
                "count": 0,
                "color": _project_color(proj_of_source),
            })
            edge(f"proj:{proj_of_source}", f"src:{val}", len(chunks), "contains")
        prev_id = None
        topic_seen: dict[str, int] = {}
        for c in chunks:
            cid = f"chunk:{c['id']}"
            add(cid, {
                "id": cid,
                "kind": "chunk",
                "label": c.get("label") or f"chunk {c.get('chunk_index', 0)}",
                "count": 1,
                "color": CHUNK_COLOR,
                "chunk_index": c.get("chunk_index", 0),
                "project": c.get("project", ""),
                "content": c.get("content", ""),
            })
            edge(f"src:{val}", cid, 1, "contains")
            if prev_id is not None:
                edge(prev_id, cid, 1, "sequence")
            prev_id = cid
            for t in _topics.canonical((c.get("tags") or {}).get("topics", []) or [], ws):
                if not t:
                    continue
                topic_seen[t] = topic_seen.get(t, 0) + 1
        if len(topic_seen) > 10:
            more.add("topic")
        for tname, tcount in sorted(topic_seen.items(), key=lambda kv: -kv[1])[:10]:
            add(f"topic:{tname}", {
                "id": f"topic:{tname}",
                "kind": "topic",
                "label": tname,
                "count": tcount,
                "color": _topic_color(tname),
            })
            edge(f"src:{val}", f"topic:{tname}", tcount, "relates")

    elif kind == "chunk" and val:
        mem = get_memory(val, workspace=ws)
        if mem:
            add(f"chunk:{val}", {
                "id": f"chunk:{val}",
                "kind": "chunk",
                "label": _extract_label(mem.get("content", ""), mem.get("source", "")),
                "count": 1,
                "color": CHUNK_COLOR,
                "content": (mem.get("content") or "")[:500],
                "project": mem.get("project", ""),
                "focus": True,
            })
            src = mem.get("source", "")
            if src:
                add(f"src:{src}", _source_node(src, 0, titles, project=mem.get("project", "")))
                edge(f"src:{src}", f"chunk:{val}", 1, "contains")
            proj = mem.get("project", "")
            if proj:
                add(f"proj:{proj}", {
                    "id": f"proj:{proj}",
                    "kind": "project",
                    "label": proj,
                    "count": 0,
                    "color": _project_color(proj),
                })
                if src:
                    edge(f"proj:{proj}", f"src:{src}", 1, "contains")
            for t in _topics.canonical((mem.get("tags") or {}).get("topics") or [], ws):
                if not t:
                    continue
                add(f"topic:{t}", {
                    "id": f"topic:{t}",
                    "kind": "topic",
                    "label": t,
                    "count": 1,
                    "color": _topic_color(t),
                })
                edge(f"chunk:{val}", f"topic:{t}", 1, "relates")
        try:
            for nb in (get_neighbors(val, k=8, workspace=ws) or {}).get("neighbors", []):
                nb_id = nb.get("id") or ""
                if not nb_id or nb_id == val:
                    continue
                nid = f"chunk:{nb_id}"
                add(nid, {
                    "id": nid,
                    "kind": "chunk",
                    "label": nb.get("label") or "chunk",
                    "count": 1,
                    "color": CHUNK_COLOR,
                })
                edge(f"chunk:{val}", nid, int(float(nb.get("similarity", 0.1)) * 10) or 1, "similar")
        except Exception:
            pass

    return {
        "scope": scope,
        "nodes": list(nodes.values()),
        "edges": edges,
        "center": _center_id_for_scope(scope),
        "more": sorted(more),
    }


def _center_id_for_scope(scope: str) -> str:
    kind, _, val = (scope or "").partition(":")
    if kind == "project" and val:
        return f"proj:{val}"
    if kind == "topic" and val:
        return f"topic:{val}"
    if kind == "source" and val:
        return f"src:{val}"
    if kind == "chunk" and val:
        return f"chunk:{val}"
    return ""


# ── Freshness + caching ──────────────────────────────────────────
#
# Aggregate views are cached against a fingerprint of the data they were
# built from, and the fingerprint is checked on every read. Writers in any
# process (ingest subprocesses, MCP, sync) append to the workspace WAL or
# change its point count, so a read after a write never returns the view
# from before it. Nothing else has to run for a cache to notice a change.

_CACHE_MAX = 32
_cache: dict[tuple, tuple[tuple, dict]] = {}  # view key -> (fingerprint, data)
_cache_lock = threading.Lock()


def data_fingerprint() -> tuple | None:
    """The active collection with its WAL size and point count, or None
    when the store cannot be read (nothing is cached then)."""
    workspace = config.get_active_workspace()
    try:
        client, coll = vs._ensure_collection(workspace)
        count = client.get_collection(coll).points_count or 0
    except Exception:
        return None
    try:
        size = os.path.getsize(config.wal_path(workspace))
    except OSError:
        size = 0
    return coll, size, count


def _cached(key: tuple, build) -> dict:
    # Fingerprint before building: a write that lands mid-build changes the
    # fingerprint, so the next read rebuilds instead of keeping this result.
    fingerprint = data_fingerprint()
    with _cache_lock:
        hit = _cache.get(key)
    if fingerprint is not None and hit and hit[0] == fingerprint:
        return hit[1]
    data = build()
    if fingerprint is not None:
        with _cache_lock:
            _cache.pop(key, None)
            if len(_cache) >= _CACHE_MAX:
                del _cache[next(iter(_cache))]
            _cache[key] = (fingerprint, data)
    return data


def reset_cache() -> None:
    """Forget cached views, e.g. after a wipe recreated the store."""
    with _cache_lock:
        _cache.clear()


def _get_overview(filters: dict | None = None) -> dict:
    # Filtered requests bypass cache
    if filters:
        return build_overview(filters)
    return _cached(("overview",), build_overview)


def _get_project_list() -> dict:
    return _cached(("projects",), build_project_list)


def _get_project_detail(name: str, filters: dict | None = None) -> dict:
    if filters:
        return build_project_detail(name, filters)
    return _cached(("project", name), lambda: build_project_detail(name))


# ── HTML page ──────────────────────────────────────────────────

HTML_PAGE = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Istaryo Imprint Graph</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
:root {
  --bg-primary: #1a1a2e; --bg-secondary: #16213e; --bg-tertiary: #2a2a4a;
  --border: #2a2a4a; --border-focus: #3a3a5a; --separator: #4a4a6a;
  --text-muted: #5a5a7a; --text-secondary: #8892b0; --text-primary: #dcddde; --text-content: #b0b0c0;
  --accent: #4ecdc4; --accent-bg: #4ecdc422; --accent-semi: #4ecdc444;
  --shadow: #00000066;
}
[data-theme="light"] {
  --bg-primary: #f5f5f7; --bg-secondary: #ffffff; --bg-tertiary: #e8e8ed;
  --border: #d1d1d6; --border-focus: #b0b0b8; --separator: #c0c0c8;
  --text-muted: #8e8e93; --text-secondary: #636366; --text-primary: #1c1c1e; --text-content: #3a3a3c;
  --accent: #0a9b8e; --accent-bg: #0a9b8e18; --accent-semi: #0a9b8e30;
  --shadow: #00000022;
}
html, body { width: 100%; height: 100%; overflow: hidden; }
body { background: var(--bg-primary); color: var(--text-primary); font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; display: flex; }

/* Filter sidebar */
#sidebar {
  width: 250px; min-width: 250px; height: 100vh;
  background: var(--bg-secondary); border-right: 1px solid var(--border);
  overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 12px;
  z-index: 10;
}
#sidebar h2 { font-size: 14px; color: var(--accent); margin-bottom: 4px; text-transform: uppercase; letter-spacing: 1px; }
#workspace-select {
  width: 100%; padding: 5px 8px; font-size: 12px; border-radius: 6px;
  background: var(--bg-tertiary); color: var(--text-primary); border: 1px solid var(--border);
  cursor: pointer; outline: none; margin-bottom: 4px;
}
#workspace-select:focus { border-color: var(--accent); }
.view-btn {
  flex: 1; padding: 5px 4px; font-size: 11px; font-weight: 600; border-radius: 6px;
  background: var(--bg-tertiary); color: var(--text-secondary); border: 1px solid var(--border);
  cursor: pointer; transition: all 0.15s; text-align: center;
}
.view-btn:hover { border-color: var(--accent); color: var(--text-primary); }
.view-btn.active { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }
.filter-section { margin-bottom: 8px; }
.filter-section h3 { font-size: 12px; color: var(--text-secondary); margin-bottom: 6px; cursor: pointer; user-select: none; }
.filter-section h3:hover { color: var(--text-primary); }
.filter-items { display: flex; flex-wrap: wrap; gap: 4px; }
.filter-chip {
  font-size: 11px; padding: 3px 8px; border-radius: 12px;
  background: var(--bg-tertiary); color: var(--text-secondary); cursor: pointer;
  border: 1px solid transparent; transition: all 0.15s; white-space: nowrap;
  user-select: none;
}
.filter-chip:hover { border-color: var(--accent); color: var(--text-primary); }
.filter-chip.active { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }
.filter-chip .count { font-size: 10px; opacity: 0.6; margin-left: 3px; }

/* Main area */
#main { flex: 1; display: flex; flex-direction: column; position: relative; min-width: 0; }

/* Breadcrumb + search bar */
#topbar {
  display: flex; align-items: center; gap: 12px; position: relative;
  padding: 10px 16px; background: var(--bg-secondary); border-bottom: 1px solid var(--border);
  z-index: 10;
}
#breadcrumb { display: flex; align-items: center; gap: 4px; font-size: 13px; flex-shrink: 0; }
.crumb { color: var(--text-secondary); cursor: pointer; padding: 2px 6px; border-radius: 4px; }
.crumb:hover { color: var(--accent); background: var(--bg-tertiary); }
.crumb.current { color: var(--text-primary); cursor: default; }
.crumb.current:hover { background: transparent; }
.crumb-sep { color: var(--separator); font-size: 11px; }
#search-box {
  flex: 1; max-width: 400px; margin-left: auto;
  background: var(--bg-tertiary); border: 1px solid var(--border-focus); border-radius: 6px;
  padding: 6px 12px; color: var(--text-primary); font-size: 13px; outline: none;
}
#search-box:focus { border-color: var(--accent); }
#search-box::placeholder { color: var(--text-muted); }
#search-history {
  position: absolute; top: 100%; right: 0; width: 400px; max-height: 200px;
  background: var(--bg-secondary); border: 1px solid var(--border); border-radius: 6px;
  overflow-y: auto; z-index: 30; display: none; margin-top: 2px;
  box-shadow: 0 4px 12px var(--shadow);
}
#search-history.visible { display: block; }
.search-history-item {
  padding: 6px 12px; font-size: 12px; color: var(--text-secondary); cursor: pointer;
  border-bottom: 1px solid var(--border);
}
.search-history-item:last-child { border-bottom: none; }
.search-history-item:hover { background: var(--bg-tertiary); color: var(--text-primary); }
.search-history-item .sh-time { font-size: 10px; color: var(--text-muted); float: right; }
#stats { font-size: 11px; color: var(--text-muted); margin-left: 8px; white-space: nowrap; }

/* Graph container */
#graph-container { flex: 1; position: relative; overflow: hidden; }

/* Loading overlay */
#loading {
  position: absolute; top: 0; left: 0; right: 0; bottom: 0;
  display: flex; align-items: center; justify-content: center;
  background: color-mix(in srgb, var(--bg-primary) 80%, transparent); z-index: 50; font-size: 14px; color: var(--text-secondary);
}
#loading.hidden { display: none; }
.spinner { width: 24px; height: 24px; border: 2px solid var(--accent-semi); border-top-color: var(--accent); border-radius: 50%; animation: spin 0.8s linear infinite; margin-right: 10px; }
@keyframes spin { to { transform: rotate(360deg); } }

/* Detail panel */
#detail {
  position: absolute; top: 0; right: -400px; width: 400px; height: 100%;
  background: var(--bg-secondary); border-left: 1px solid var(--border);
  overflow-y: auto; padding: 16px; z-index: 20;
  transition: right 0.25s ease;
}
#detail.open { right: 0; }
#detail-close { position: absolute; top: 12px; right: 12px; cursor: pointer; color: var(--text-secondary); font-size: 18px; background: none; border: none; }
#detail-close:hover { color: var(--text-primary); }
#detail h3 { font-size: 15px; color: var(--accent); margin-bottom: 12px; padding-right: 30px; }
.detail-field { margin-bottom: 10px; }
.detail-field label { font-size: 11px; color: var(--text-muted); text-transform: uppercase; display: block; margin-bottom: 2px; }
.detail-field .value { font-size: 13px; color: var(--text-primary); word-break: break-word; }
.detail-content { background: var(--bg-primary); padding: 10px; border-radius: 6px; font-size: 12px; line-height: 1.5; white-space: pre-wrap; max-height: 300px; overflow-y: auto; color: var(--text-content); }
.detail-content pre[class*="language-"] { background: transparent !important; margin: 0 !important; padding: 0 !important; }
.detail-content code[class*="language-"] { font-size: 12px !important; font-family: 'SF Mono', 'Fira Code', monospace; }
.detail-tags { display: flex; flex-wrap: wrap; gap: 4px; }
.detail-tag { font-size: 10px; padding: 2px 6px; background: var(--bg-tertiary); border-radius: 8px; color: var(--text-secondary); }
.neighbor-item { padding: 6px 8px; margin: 4px 0; background: var(--bg-primary); border-radius: 4px; cursor: pointer; font-size: 12px; border-left: 3px solid transparent; }
.neighbor-item:hover { background: var(--bg-tertiary); border-left-color: var(--accent); }
.neighbor-sim { font-size: 10px; color: var(--accent); float: right; }

/* Reset button */
#reset-btn {
  position: absolute; top: 12px; left: 12px; z-index: 15;
  background: var(--accent); color: var(--bg-primary); border: none; border-radius: 6px;
  padding: 6px 14px; font-size: 12px; font-weight: 600; cursor: pointer;
  display: none; transition: opacity 0.2s;
}
#reset-btn:hover { opacity: 0.85; }

/* Empty state */
#empty-state {
  display: none; position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%);
  text-align: center; color: var(--text-muted); z-index: 5;
}
#empty-state h2 { font-size: 20px; margin-bottom: 8px; color: var(--text-secondary); }
#empty-state p { font-size: 14px; }

/* Minimap */
.g6-minimap { position: absolute !important; bottom: 12px; right: 12px; z-index: 15; border: 1px solid var(--border); border-radius: 6px; overflow: hidden; background: color-mix(in srgb, var(--bg-secondary) 80%, transparent); }
.g6-minimap canvas { border-radius: 6px; }

/* Stats bars */
.stat-row { display: flex; align-items: center; gap: 6px; margin-bottom: 4px; font-size: 11px; }
.stat-label { min-width: 70px; color: var(--text-secondary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.stat-bar { flex: 1; height: 12px; background: var(--bg-tertiary); border-radius: 3px; overflow: hidden; }
.stat-bar-fill { height: 100%; border-radius: 3px; transition: width 0.3s; }
.stat-count { min-width: 35px; text-align: right; color: var(--text-muted); font-size: 10px; }
.stat-subtitle { font-size: 11px; color: var(--text-muted); margin: 8px 0 4px; text-transform: uppercase; letter-spacing: 0.5px; }

/* Layout picker */
.layout-btn {
  padding: 3px 8px; font-size: 10px; border-radius: 4px;
  background: var(--bg-tertiary); color: var(--text-muted); border: 1px solid var(--border);
  cursor: pointer; transition: all 0.15s;
}
.layout-btn:hover { border-color: var(--accent); color: var(--text-secondary); }
.layout-btn.active { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }

/* Theme toggle */
#theme-toggle {
  background: var(--bg-tertiary); border: 1px solid var(--border); border-radius: 6px;
  color: var(--text-secondary); cursor: pointer; padding: 4px 10px; font-size: 14px;
  line-height: 1; transition: all 0.15s;
}
#theme-toggle:hover { border-color: var(--accent); color: var(--text-primary); }

/* Chat toggle + panel */
#chat-toggle {
  background: var(--bg-tertiary); border: 1px solid var(--border); border-radius: 6px;
  color: var(--text-secondary); cursor: pointer; padding: 4px 10px; font-size: 13px;
  line-height: 1; transition: all 0.15s; display: none;
}
#chat-toggle:hover { border-color: var(--accent); color: var(--text-primary); }
#chat-toggle.active { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }
#chat-toggle.has-dot::after { content: ''; display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--accent); margin-left: 6px; vertical-align: middle; }

#chat-panel {
  position: absolute; top: 0; right: -560px; width: 560px; height: 100%;
  background: var(--bg-secondary); border-left: 1px solid var(--border);
  z-index: 22; display: flex; flex-direction: row;
  transition: right 0.25s ease;
}
#chat-panel.open { right: 0; }
#chat-sessions {
  width: 160px; min-width: 160px; border-right: 1px solid var(--border);
  background: var(--bg-primary); display: flex; flex-direction: column;
}
#chat-sessions-header {
  padding: 10px; border-bottom: 1px solid var(--border); display: flex; gap: 6px;
}
#chat-new-btn {
  flex: 1; background: var(--accent-bg); color: var(--accent); border: 1px solid var(--accent);
  border-radius: 6px; padding: 5px 8px; font-size: 11px; font-weight: 600; cursor: pointer;
  transition: all 0.15s;
}
#chat-new-btn:hover { background: var(--accent); color: var(--bg-primary); }
#chat-sessions-list { flex: 1; overflow-y: auto; padding: 6px; }
.chat-session-item {
  padding: 7px 9px; border-radius: 5px; cursor: pointer; font-size: 12px;
  color: var(--text-secondary); margin-bottom: 3px; position: relative;
  border: 1px solid transparent; display: flex; align-items: center; gap: 4px;
}
.chat-session-item:hover { background: var(--bg-tertiary); color: var(--text-primary); }
.chat-session-item.active { background: var(--accent-bg); border-color: var(--accent); color: var(--accent); }
.chat-session-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chat-session-del {
  background: none; border: none; color: var(--text-muted); font-size: 14px; cursor: pointer;
  padding: 0 4px; display: none; line-height: 1;
}
.chat-session-item:hover .chat-session-del { display: inline; }
.chat-session-del:hover { color: #ff6b6b; }

#chat-main { flex: 1; display: flex; flex-direction: column; min-width: 0; }
#chat-header {
  padding: 10px 14px; border-bottom: 1px solid var(--border);
  display: flex; align-items: center; gap: 10px;
}
#chat-title {
  flex: 1; font-size: 13px; color: var(--text-primary); font-weight: 600;
  cursor: text; padding: 2px 4px; border-radius: 4px; outline: none;
}
#chat-title:focus { background: var(--bg-tertiary); }
#chat-workspace-badge {
  font-size: 10px; padding: 2px 7px; background: var(--bg-tertiary); border-radius: 8px;
  color: var(--text-secondary);
}
#chat-close {
  background: none; border: none; color: var(--text-secondary); cursor: pointer;
  font-size: 18px; line-height: 1;
}
#chat-close:hover { color: var(--text-primary); }

#chat-messages {
  flex: 1; overflow-y: auto; padding: 12px; display: flex; flex-direction: column; gap: 10px;
}
.chat-msg { display: flex; flex-direction: column; gap: 3px; max-width: 100%; }
.chat-msg-role { font-size: 10px; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.5px; }
.chat-msg-body {
  padding: 9px 12px; border-radius: 10px; font-size: 13px; line-height: 1.5;
  color: var(--text-primary); white-space: pre-wrap; word-wrap: break-word;
}
.chat-msg.user .chat-msg-body { background: var(--accent-bg); border: 1px solid var(--accent-semi); align-self: flex-end; max-width: 85%; }
.chat-msg.assistant .chat-msg-body { background: var(--bg-primary); border: 1px solid var(--border); }
.chat-msg.tool { opacity: 0.88; }
.chat-tool-head {
  font-size: 11px; color: var(--text-secondary); background: var(--bg-tertiary);
  padding: 5px 10px; border-radius: 6px; cursor: pointer; font-family: 'SF Mono', 'Fira Code', monospace;
  border: 1px solid var(--border);
}
.chat-tool-head:hover { border-color: var(--accent); color: var(--text-primary); }
.chat-tool-head::before { content: '▸ '; color: var(--accent); }
.chat-tool-head.open::before { content: '▾ '; }
.chat-tool-body {
  display: none; margin-top: 4px; padding: 8px 10px; background: var(--bg-primary);
  border: 1px solid var(--border); border-radius: 6px; font-size: 11px;
  font-family: 'SF Mono', 'Fira Code', monospace; white-space: pre-wrap;
  color: var(--text-content); max-height: 220px; overflow-y: auto;
}
.chat-tool-head.open + .chat-tool-body { display: block; }

#chat-input-row {
  display: flex; gap: 6px; padding: 10px; border-top: 1px solid var(--border);
}
#chat-input {
  flex: 1; background: var(--bg-tertiary); border: 1px solid var(--border-focus); border-radius: 6px;
  padding: 7px 10px; color: var(--text-primary); font-size: 13px; outline: none;
  resize: none; font-family: inherit; min-height: 36px; max-height: 120px;
}
#chat-input:focus { border-color: var(--accent); }
#chat-send {
  background: var(--accent); color: var(--bg-primary); border: none; border-radius: 6px;
  padding: 0 14px; font-size: 12px; font-weight: 600; cursor: pointer;
}
#chat-send:disabled { opacity: 0.5; cursor: not-allowed; }
#chat-status {
  font-size: 10px; color: var(--text-muted); padding: 4px 12px 8px;
  display: flex; align-items: center; gap: 6px; min-height: 18px;
}
.chat-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--accent); animation: pulse 1.2s infinite; }
@keyframes pulse { 0%,100% { opacity: 0.4; } 50% { opacity: 1; } }

#chat-empty {
  text-align: center; color: var(--text-muted); padding: 32px 16px; font-size: 13px;
}
#chat-empty h3 { color: var(--text-secondary); font-size: 14px; margin-bottom: 8px; }
#chat-empty code { background: var(--bg-tertiary); padding: 2px 6px; border-radius: 4px; font-size: 11px; }

/* Tooltip */
.g6-tooltip {
  background: color-mix(in srgb, var(--bg-secondary) 93%, transparent) !important; border: 1px solid var(--accent) !important;
  border-radius: 6px !important; padding: 8px 12px !important;
  color: var(--text-primary) !important; font-size: 12px !important;
  max-width: 300px !important; box-shadow: 0 4px 12px var(--shadow) !important;
}

/* Sidebar toggle (mobile) */
#sidebar-toggle {
  display: none; position: absolute; top: 10px; left: 10px; z-index: 25;
  background: var(--bg-secondary); border: 1px solid var(--border); border-radius: 6px;
  color: var(--text-primary); cursor: pointer; padding: 6px 10px; font-size: 16px;
}
#sidebar-toggle:hover { border-color: var(--accent); }

/* Responsive */
@media (max-width: 768px) {
  #sidebar {
    position: absolute; left: -260px; z-index: 30; height: 100vh;
    transition: left 0.25s ease; box-shadow: 4px 0 12px var(--shadow);
  }
  #sidebar.open { left: 0; }
  #sidebar-toggle { display: block; }
  #detail { width: 100%; right: -100%; }
  #detail.open { right: 0; }
  #topbar { flex-wrap: wrap; }
  #search-box { max-width: 100%; order: 10; flex-basis: 100%; margin: 6px 0 0; }
  #layout-picker { display: none; }
}
</style>
</head>
<body>
<button id="sidebar-toggle">&#9776;</button>
<div id="sidebar">
  <h2>Istaryo Imprint Graph</h2>
  <select id="workspace-select" title="Switch workspace"></select>
  <div style="display:flex;gap:6px;margin-bottom:4px">
    <button class="view-btn active" id="btn-memories" title="Memory graph">Memories</button>
    <button class="view-btn" id="btn-kg" title="Knowledge graph">KG</button>
    <button class="view-btn" id="btn-timeline" title="Timeline view">Timeline</button>
  </div>
  <div id="filter-projects" class="filter-section"><h3>Projects</h3><div class="filter-items" id="fp-items"></div></div>
  <div id="filter-types" class="filter-section"><h3>Types</h3><div class="filter-items" id="ft-items"></div></div>
  <div id="filter-langs" class="filter-section"><h3>Languages</h3><div class="filter-items" id="fl-items"></div></div>
  <div id="filter-domains" class="filter-section"><h3>Domains</h3><div class="filter-items" id="fd-items"></div></div>
  <div id="stats-section" style="display:none;border-top:1px solid var(--border);padding-top:8px">
    <h3 style="font-size:12px;color:var(--text-secondary);margin-bottom:8px;cursor:pointer" id="stats-toggle">Statistics</h3>
    <div id="stats-body"></div>
  </div>
</div>

<div id="main">
  <div id="topbar">
    <div id="breadcrumb"><span class="crumb current" data-level="overview">Overview</span></div>
    <input id="search-box" type="text" placeholder="Search memories... (press /)" autocomplete="off" />
    <div id="search-history"></div>
    <span id="stats"></span>
    <span id="layout-picker" style="display:flex;gap:2px">
      <button class="layout-btn active" data-layout="force" title="Force layout">Force</button>
      <button class="layout-btn" data-layout="radial" title="Radial layout">Radial</button>
      <button class="layout-btn" data-layout="grid" title="Grid layout">Grid</button>
    </span>
    <button id="chat-toggle" title="Toggle chat (Ctrl+K)">&#128172; Chat</button>
    <button id="theme-toggle" title="Toggle theme">&#9790;</button>
  </div>
  <div id="graph-container">
    <button id="reset-btn">&larr; Back to Overview</button>
    <div id="loading"><div class="spinner"></div>Loading graph...</div>
    <div id="empty-state"><h2>No memories yet</h2><p>Ingest some files to get started:<br><code>istaryo ingest &lt;dir&gt;</code></p></div>
    <div id="detail">
      <button id="detail-close">&times;</button>
      <div id="detail-body"></div>
    </div>
    <div id="chat-panel">
      <div id="chat-sessions">
        <div id="chat-sessions-header">
          <button id="chat-new-btn" title="New chat (Ctrl+Shift+O)">+ New</button>
        </div>
        <div id="chat-sessions-list"></div>
      </div>
      <div id="chat-main">
        <div id="chat-header">
          <div id="chat-title" contenteditable="true" spellcheck="false">New chat</div>
          <span id="chat-workspace-badge">default</span>
          <button id="chat-close" title="Close (Esc)">&times;</button>
        </div>
        <div id="chat-messages">
          <div id="chat-empty">
            <h3>Ask your memory anything</h3>
            <p>Runs <code>Qwen3.5-4B</code> locally. Has access to <code>search</code>, <code>kg_query</code>, <code>status</code>, <code>wake_up</code>.</p>
          </div>
        </div>
        <div id="chat-input-row">
          <textarea id="chat-input" placeholder="Ask about your memory..." rows="1"></textarea>
          <button id="chat-send">Send</button>
        </div>
        <div id="chat-status"></div>
      </div>
    </div>
  </div>
</div>

<script src="https://unpkg.com/@antv/g6@5/dist/g6.min.js"></script>
<link rel="stylesheet" href="https://unpkg.com/prismjs@1/themes/prism-tomorrow.min.css" />
<script src="https://unpkg.com/prismjs@1/prism.min.js"></script>
<script src="https://unpkg.com/prismjs@1/plugins/autoloader/prism-autoloader.min.js"></script>
<script>
(function() {
'use strict';

// ── State ──
let DATA = null;         // current overview data
let graph = null;
let currentLevel = 'overview';   // overview | project | type
let currentProject = null;
let currentType = null;
let activeFilters = {};  // {type: [...], lang: [...], domain: [...]}
let searchTimeout = null;
let detailOpen = false;
let neighborEdges = [];
let detailStack = []; // navigation stack for detail panel

const TYPE_COLORS = {
  decision: '#ff6b6b', pattern: '#4ecdc4', bug: '#ff8c42',
  preference: '#a78bfa', architecture: '#60a5fa', milestone: '#34d399',
  finding: '#fbbf24', conversation: '#f472b6',
};

// ── Helpers ──
function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
function show(el) { el.classList.remove('hidden'); el.style.display = ''; }
function hide(el) { el.classList.add('hidden'); el.style.display = 'none'; }

function filterParams() {
  const p = new URLSearchParams();
  for (const [k, vals] of Object.entries(activeFilters)) {
    if (vals && vals.length) vals.forEach(v => p.append(k, v));
  }
  return p.toString();
}

async function api(path) {
  const sep = path.includes('?') ? '&' : '?';
  const fp = filterParams();
  const url = fp ? path + sep + fp : path;
  const r = await fetch(url);
  return r.json();
}

// ── Graph init ──
function initGraph() {
  const container = document.getElementById('graph-container');
  const w = container.clientWidth;
  const h = container.clientHeight;

  graph = new G6.Graph({
    container: 'graph-container',
    width: w,
    height: h,
    autoFit: 'view',
    padding: [60, 60, 60, 60],
    animation: true,
    behaviors: [
      'drag-canvas',
      'zoom-canvas',
      'drag-element',
    ],
    node: {
      style: {
        labelText: d => d.data?.label || d.id,
        labelFill: d => cssVar('--text-primary'),
        labelFontSize: d => {
          if (d.data?.level === 'leaf') return 9;
          const sz = d.style?.size || 40;
          return Math.max(9, Math.min(14, sz / 6));
        },
        labelPlacement: 'center',
        labelMaxWidth: d => (d.style?.size || 40) * 1.4,
        labelWordWrap: true,
        labelMaxLines: 3,
        labelTextOverflow: 'ellipsis',
        cursor: 'pointer',
        lineWidth: 2,
        stroke: d => d.data?.borderColor || cssVar('--border'),
      },
    },
    edge: {
      style: {
        stroke: d => cssVar('--accent'),
        lineWidth: 1,
        lineDash: [4, 4],
        endArrow: false,
      },
    },
    combo: {
      type: 'circle',
      style: {
        fillOpacity: 0.06,
        stroke: d => d.data?.color || '#4ecdc444',
        lineWidth: 1,
        labelText: d => d.data?.label || '',
        labelFill: d => cssVar('--text-secondary'),
        labelFontSize: 13,
        labelPlacement: 'top',
        cursor: 'pointer',
        collapsedSize: d => d.data?.collapsedSize || 40,
      },
    },
    plugins: [{
      type: 'minimap',
      key: 'minimap',
      size: [160, 110],
      className: 'g6-minimap',
    }, {
      type: 'tooltip',
      getContent: (e, items) => {
        if (!items || !items.length) return '';
        const d = items[0];
        if (!d || !d.data) return '';
        const dd = d.data;
        if (dd.level === 'project') {
          const types = dd.types || {};
          const typesStr = Object.entries(types).map(([t, c]) => `${t}: ${c}`).join(', ');
          return `<div class="g6-tooltip"><b>${dd.name}</b><br>${dd.count} memories<br>${typesStr || ''}</div>`;
        }
        if (dd.level === 'type-cluster') {
          return `<div class="g6-tooltip"><b>${dd.typeName}</b><br>${dd.count} memories in ${dd.project}</div>`;
        }
        if (dd.level === 'leaf') {
          return `<div class="g6-tooltip"><b>${dd.source || dd.label}</b><br>Type: ${dd.memType || ''}<br>${(dd.content || '').substring(0, 150)}...</div>`;
        }
        return '';
      },
    }],
    background: getComputedStyle(document.documentElement).getPropertyValue('--bg-primary').trim(),
  });

  graph.on('node:click', onNodeClick);

  return graph;
}

// ── Overview rendering ──
async function loadOverview() {
  showLoading();
  currentLevel = 'overview';
  currentProject = null;
  currentType = null;
  updateBreadcrumb();

  DATA = await api('/api/overview');

  if (!DATA.projects || DATA.projects.length === 0) {
    hideLoading();
    document.getElementById('empty-state').style.display = 'block';
    if (graph) graph.clear();
    return;
  }
  document.getElementById('empty-state').style.display = 'none';

  buildFilterSidebar(DATA.facets, DATA.projects);
  updateStats(DATA.total, DATA.projects.length);

  const nodes = DATA.projects.map(p => ({
    id: p.id,
    data: {
      level: 'project',
      name: p.name,
      count: p.count,
      types: p.types,
      color: p.color,
      topDomains: p.topDomains,
      topLangs: p.topLangs,
      label: `${p.name}\n(${fmtNum(p.count)})`,
      borderColor: p.color,
    },
    style: {
      size: clampSize(p.count, 40, 120),
      fill: p.color + '33',
      stroke: p.color,
      lineWidth: 2,
      labelText: `${p.name}\n(${fmtNum(p.count)})`,
    },
  }));

  // Fetch cross-project similarity edges (async, non-blocking render)
  const edges = [];
  graph.setData({ nodes, edges, combos: [] });
  graph.setLayout({
    type: 'force',
    preventOverlap: true,
    nodeSize: d => clampSize(d.data?.count || 1, 40, 120) + 80,
    nodeSpacing: 80,
    linkDistance: 350,
    nodeStrength: -3000,
    animated: true,
    maxSpeed: 200,
  });
  await graph.render();
  hideLoading();
  pushState();

  // Load cross-project edges after initial render (don't block)
  if (DATA.projects.length > 1) {
    fetch('/api/cross-project').then(r => r.json()).then(cp => {
      if (cp.edges && cp.edges.length && currentLevel === 'overview') {
        const projIds = new Set(DATA.projects.map(p => p.id));
        const newEdges = [];
        for (const e of cp.edges) {
          const srcId = DATA.projects.find(p => p.name === e.source)?.id;
          const tgtId = DATA.projects.find(p => p.name === e.target)?.id;
          if (srcId && tgtId && projIds.has(srcId) && projIds.has(tgtId)) {
            const opacity = Math.min(0.6, 0.1 + e.weight * 0.05);
            const width = Math.min(3, 0.5 + e.weight * 0.3);
            newEdges.push({
              id: `cp_${e.source}_${e.target}`,
              source: srcId, target: tgtId,
              data: { level: 'cross-project', weight: e.weight },
              style: {
                stroke: cssVar('--accent'),
                lineWidth: width,
                opacity: opacity,
                lineDash: [6, 4],
              },
            });
          }
        }
        if (newEdges.length) {
          try { graph.addEdgeData(newEdges); graph.draw(); } catch (e) {}
        }
      }
    }).catch(() => {});
  }
}

// ── Project drill-in ──
async function drillIntoProject(projectName) {
  showLoading();
  currentLevel = 'project';
  currentProject = projectName;
  currentType = null;
  updateBreadcrumb();

  const detail = await api(`/api/project/${encodeURIComponent(projectName)}`);

  const nodes = [];
  const combos = [];
  const comboId = `combo_${projectName}`;

  // Project combo
  combos.push({
    id: comboId,
    data: { label: projectName, color: detail.color },
  });

  // Type cluster nodes only — no peripheral projects
  for (const t of detail.types) {
    if (!t.name) continue;
    const nodeId = `type_${projectName}_${t.name}`;
    const sz = clampSize(t.count, 40, 90);
    nodes.push({
      id: nodeId,
      combo: comboId,
      data: {
        level: 'type-cluster',
        typeName: t.name,
        project: projectName,
        count: t.count,
        color: TYPE_COLORS[t.name] || '#60a5fa',
        label: `${t.name}\n(${fmtNum(t.count)})`,
        borderColor: TYPE_COLORS[t.name] || '#60a5fa',
      },
      style: {
        size: sz,
        fill: (TYPE_COLORS[t.name] || '#60a5fa') + '33',
        stroke: TYPE_COLORS[t.name] || '#60a5fa',
        lineWidth: 2,
        labelText: `${t.name}\n(${fmtNum(t.count)})`,
      },
    });
  }

  graph.setData({ nodes, edges: [], combos });
  graph.setLayout({
    type: 'force',
    preventOverlap: true,
    nodeSize: d => clampSize(d.data?.count || 1, 40, 90) + 60,
    nodeSpacing: 60,
    linkDistance: 250,
    nodeStrength: -1500,
    animated: true,
  });
  await graph.render();
  hideLoading();
  pushState();
}

// ── Type drill-in (show leaf nodes) ──
async function drillIntoType(projectName, typeName) {
  showLoading();
  currentLevel = 'type';
  currentProject = projectName;
  currentType = typeName;
  updateBreadcrumb();

  const data = await api(`/api/nodes?project=${encodeURIComponent(projectName)}&type=${encodeURIComponent(typeName)}&limit=300`);

  const nodes = [];
  const edges = [];
  const typeColor = TYPE_COLORS[typeName] || '#60a5fa';

  // Central type hub node
  const hubId = `hub_${projectName}_${typeName}`;
  nodes.push({
    id: hubId,
    data: {
      level: 'hub',
      label: `${typeName} (${fmtNum(data.total)})`,
      color: typeColor,
    },
    style: {
      size: 50,
      fill: typeColor + '33',
      stroke: typeColor,
      lineWidth: 3,
      labelText: `${typeName}\n${fmtNum(data.total)} memories`,
      labelFontSize: 13,
    },
  });

  for (const n of data.nodes) {
    const nid = `leaf_${n.id}`;
    nodes.push({
      id: nid,
      data: {
        level: 'leaf',
        memId: n.id,
        memType: n.type,
        project: projectName,
        source: n.source,
        content: n.content,
        tags: n.tags,
        label: n.label,
        borderColor: typeColor + '88',
      },
      style: {
        size: 12,
        fill: typeColor + '44',
        stroke: typeColor + '66',
        lineWidth: 1,
        labelText: n.label,
        labelFontSize: 9,
        labelFill: cssVar('--text-secondary'),
      },
    });

    edges.push({
      id: `e_${hubId}_${nid}`,
      source: hubId,
      target: nid,
      style: { stroke: typeColor + '22', lineWidth: 0.5, lineDash: 0 },
    });
  }

  if (data.hasMore) {
    const remaining = data.total - data.nodes.length;
    const moreId = 'load_more';
    nodes.push({
      id: moreId,
      data: {
        level: 'load-more',
        label: `+ ${remaining} more...`,
        nextOffset: data.nextOffset,
        project: projectName,
        typeName: typeName,
        hubId: hubId,
        loaded: data.nodes.length,
        total: data.total,
      },
      style: {
        size: 30,
        fill: '#2a2a4a',
        stroke: '#4ecdc4',
        lineWidth: 1,
        labelText: `+${fmtNum(remaining)} more`,
        labelFontSize: 10,
        cursor: 'pointer',
      },
    });
    edges.push({
      id: `e_${hubId}_${moreId}`,
      source: hubId, target: moreId,
      style: { stroke: '#4ecdc422', lineWidth: 0.5, lineDash: [4, 4] },
    });
  }

  graph.setData({ nodes, edges, combos: [] });
  graph.setLayout({
    type: 'force',
    preventOverlap: true,
    nodeSize: d => (d.id === hubId ? 70 : 30),
    nodeSpacing: 40,
    linkDistance: d => d.source === hubId || d.target === hubId ? 180 : 100,
    nodeStrength: -600,
    animated: true,
    maxSpeed: 200,
  });
  await graph.render();
  hideLoading();
  pushState();
}

// ── Load more nodes (pagination) ──
async function loadMoreNodes(d) {
  const typeColor = TYPE_COLORS[d.typeName] || '#60a5fa';
  const url = `/api/nodes?project=${encodeURIComponent(d.project)}&type=${encodeURIComponent(d.typeName)}&limit=300&offset=${encodeURIComponent(d.nextOffset)}`;
  const data = await api(url);

  // Remove the load-more node and its edge
  try { graph.removeEdgeData([`e_${d.hubId}_load_more`]); } catch (e) {}
  try { graph.removeNodeData(['load_more']); } catch (e) {}

  // Add new leaf nodes
  const newNodes = [];
  const newEdges = [];
  for (const n of data.nodes) {
    const nid = `leaf_${n.id}`;
    newNodes.push({
      id: nid,
      data: {
        level: 'leaf',
        memId: n.id,
        memType: n.type,
        project: d.project,
        source: n.source,
        content: n.content,
        tags: n.tags,
        label: n.label,
        borderColor: typeColor + '88',
      },
      style: {
        size: 12,
        fill: typeColor + '44',
        stroke: typeColor + '66',
        lineWidth: 1,
        labelText: n.label,
        labelFontSize: 9,
        labelFill: cssVar('--text-secondary'),
      },
    });
    newEdges.push({
      id: `e_${d.hubId}_${nid}`,
      source: d.hubId,
      target: nid,
      style: { stroke: typeColor + '22', lineWidth: 0.5, lineDash: 0 },
    });
  }

  graph.addNodeData(newNodes);
  graph.addEdgeData(newEdges);

  // Add new load-more node if still more
  const loaded = d.loaded + data.nodes.length;
  if (data.hasMore) {
    const remaining = d.total - loaded;
    graph.addNodeData([{
      id: 'load_more',
      data: {
        level: 'load-more',
        label: `+ ${remaining} more...`,
        nextOffset: data.nextOffset,
        project: d.project,
        typeName: d.typeName,
        hubId: d.hubId,
        loaded: loaded,
        total: d.total,
      },
      style: {
        size: 30, fill: '#2a2a4a', stroke: '#4ecdc4', lineWidth: 1,
        labelText: `+${fmtNum(remaining)} more`, labelFontSize: 10, cursor: 'pointer',
      },
    }]);
    graph.addEdgeData([{
      id: `e_${d.hubId}_load_more`,
      source: d.hubId, target: 'load_more',
      style: { stroke: '#4ecdc422', lineWidth: 0.5, lineDash: [4, 4] },
    }]);
  }

  graph.draw();
}

// ── Node click handler ──
async function onNodeClick(e) {
  const nodeId = e.target?.id;
  if (!nodeId) return;
  const nodeData = graph.getNodeData(nodeId);
  if (!nodeData || !nodeData.data) return;
  const d = nodeData.data;

  if (d.level === 'project') {
    closeDetail();
    await drillIntoProject(d.name);
  } else if (d.level === 'type-cluster') {
    closeDetail();
    await drillIntoType(d.project, d.typeName);
  } else if (d.level === 'leaf') {
    await showNodeDetail(d);
  } else if (d.level === 'load-more') {
    await loadMoreNodes(d);
  } else if (d.level === 'kg-entity') {
    await loadKnowledgeGraph(d.label);
  }
}

// ── Detail panel ──
async function showNodeDetail(d, pushToStack) {
  if (pushToStack !== false && d.memId) detailStack.push(d);
  const body = document.getElementById('detail-body');
  const tags = d.tags || {};

  // Load full content if we have a memId
  let content = d.content || '';
  if (d.memId) {
    try {
      const full = await fetch(`/api/memory/${encodeURIComponent(d.memId)}`).then(r => r.json());
      if (full && !full.error) content = full.content || content;
    } catch (e) {}
  }

  const domains = (tags.domain || []).map(t => `<span class="detail-tag">${t}</span>`).join('');
  const topics = (tags.topics || []).map(t => `<span class="detail-tag">${t}</span>`).join('');
  const hasBack = detailStack.length > 1;
  const nodeInGraph = d.memId && (() => { try { return !!graph.getNodeData(`leaf_${d.memId}`); } catch { return false; } })();

  body.innerHTML = `
    <div style="display:flex;align-items:center;gap:6px;margin-bottom:8px">
      ${hasBack ? `<button id="detail-back" style="background:var(--bg-tertiary);border:1px solid var(--border);border-radius:4px;color:var(--text-secondary);cursor:pointer;padding:2px 8px;font-size:11px">&larr; Back</button>` : ''}
      ${nodeInGraph ? `<button id="detail-find" style="background:var(--bg-tertiary);border:1px solid var(--border);border-radius:4px;color:var(--text-secondary);cursor:pointer;padding:2px 8px;font-size:11px">Find in graph</button>` : ''}
    </div>
    <h3>${escHtml(d.label || 'Memory')}</h3>
    <div class="detail-field"><label>Source</label><div class="value">${escHtml(d.source || '—')}</div></div>
    <div class="detail-field"><label>Type</label><div class="value">${escHtml(d.memType || '—')}</div></div>
    <div class="detail-field"><label>Project</label><div class="value">${escHtml(d.project || '—')}</div></div>
    ${tags.lang ? `<div class="detail-field"><label>Language</label><div class="value">${escHtml(tags.lang)}</div></div>` : ''}
    ${tags.layer ? `<div class="detail-field"><label>Layer</label><div class="value">${escHtml(tags.layer)}</div></div>` : ''}
    ${domains ? `<div class="detail-field"><label>Domains</label><div class="detail-tags">${domains}</div></div>` : ''}
    ${topics ? `<div class="detail-field"><label>Topics</label><div class="detail-tags">${topics}</div></div>` : ''}
    <div class="detail-field"><label>Content</label><div class="detail-content">${tags.lang ? `<pre style="margin:0;background:transparent"><code class="language-${escHtml(tags.lang)}">${escHtml(content)}</code></pre>` : escHtml(content)}</div></div>
    <div class="detail-field"><label>Neighbors</label><div id="neighbors-list"><i style="color:var(--text-muted);font-size:12px">Loading...</i></div></div>
  `;

  // Wire back button
  const backBtn = document.getElementById('detail-back');
  if (backBtn) backBtn.addEventListener('click', () => {
    detailStack.pop(); // remove current
    const prev = detailStack.pop(); // get previous (will be re-pushed by showNodeDetail)
    if (prev) showNodeDetail(prev);
  });

  // Wire find-in-graph button
  const findBtn = document.getElementById('detail-find');
  if (findBtn && d.memId) findBtn.addEventListener('click', () => {
    try { graph.focusElement(`leaf_${d.memId}`); } catch (e) {}
  });

  document.getElementById('detail').classList.add('open');
  detailOpen = true;

  // Syntax highlight code content
  if (tags.lang && typeof Prism !== 'undefined') {
    const codeEl = body.querySelector('code[class*="language-"]');
    if (codeEl) Prism.highlightElement(codeEl);
  }

  // Load neighbors
  if (d.memId) {
    const nb = await api(`/api/neighbors?id=${encodeURIComponent(d.memId)}&k=8`);
    const list = document.getElementById('neighbors-list');
    if (nb.neighbors && nb.neighbors.length) {
      list.innerHTML = nb.neighbors.map(n => `
        <div class="neighbor-item" data-project="${escHtml(n.project)}" data-type="${escHtml(n.type)}" data-id="${escHtml(n.id)}">
          <span class="neighbor-sim">${(n.similarity * 100).toFixed(0)}%</span>
          <div style="font-size:12px;color:var(--text-primary)">${escHtml(n.label)}</div>
          <div style="font-size:10px;color:var(--text-muted)">${escHtml(n.project)} / ${escHtml(n.type)}</div>
        </div>
      `).join('');

      // Make neighbors clickable — navigate to their detail
      list.querySelectorAll('.neighbor-item').forEach(item => {
        item.addEventListener('click', async () => {
          const nId = item.dataset.id;
          try {
            const full = await fetch(`/api/memory/${encodeURIComponent(nId)}`).then(r => r.json());
            if (full && !full.error) {
              showNodeDetail({
                memId: nId,
                memType: full.type,
                project: full.project,
                source: full.source,
                content: full.content,
                tags: full.tags,
                label: full.label,
              });
            }
          } catch (e) {}
        });
      });

      // Draw neighbor edges on graph
      clearNeighborEdges();
      const sourceNodeId = `leaf_${d.memId}`;
      for (const n of nb.neighbors) {
        const targetId = `leaf_${n.id}`;
        try {
          const targetNode = graph.getNodeData(targetId);
          if (targetNode) {
            const edgeId = `nb_${d.memId}_${n.id}`;
            neighborEdges.push(edgeId);
            graph.addEdgeData([{
              id: edgeId,
              source: sourceNodeId,
              target: targetId,
              style: {
                stroke: cssVar('--accent'),
                lineWidth: Math.max(0.5, n.similarity * 2),
                opacity: Math.max(0.2, n.similarity * 0.8),
                lineDash: 0,
              },
            }]);
          }
        } catch (e) {}
      }
      if (neighborEdges.length) graph.draw();
    } else {
      list.innerHTML = '<i style="color:var(--text-muted);font-size:12px">No similar memories found</i>';
    }
  }
}

function clearNeighborEdges() {
  if (neighborEdges.length) {
    try { graph.removeEdgeData(neighborEdges); } catch (e) {}
    neighborEdges = [];
  }
}

function closeDetail() {
  document.getElementById('detail').classList.remove('open');
  detailOpen = false;
  detailStack = [];
  clearNeighborEdges();
}

// ── Search ──
async function doSearch(query) {
  if (!query || query.length < 2) {
    // Reload current view
    if (currentLevel === 'overview') await loadOverview();
    else if (currentLevel === 'project' && currentProject) await drillIntoProject(currentProject);
    return;
  }

  addSearchHistory(query);
  showLoading();
  const results = await api(`/api/search?q=${encodeURIComponent(query)}&limit=30`);
  hideLoading();

  if (!results.nodes || results.nodes.length === 0) return;

  // Show search results as a star layout
  currentLevel = 'search';
  updateBreadcrumb();

  const nodes = [];
  const edges = [];
  const hubId = 'search_hub';

  nodes.push({
    id: hubId,
    data: { level: 'hub', label: `"${query}"`, color: '#4ecdc4' },
    style: {
      size: 40, fill: '#4ecdc433', stroke: '#4ecdc4', lineWidth: 2,
      labelText: `"${query}"\n${results.nodes.length} results`,
      labelFontSize: 12,
    },
  });

  for (const n of results.nodes) {
    const nid = `search_${n.id}`;
    const typeColor = TYPE_COLORS[n.type] || '#60a5fa';
    nodes.push({
      id: nid,
      data: {
        level: 'leaf',
        memId: n.id,
        memType: n.type,
        project: n.project,
        source: n.source,
        content: n.content,
        tags: n.tags,
        label: n.label || _extract(n.content),
        borderColor: typeColor,
      },
      style: {
        size: 10 + (n.similarity || 0) * 15,
        fill: typeColor + '44',
        stroke: typeColor,
        lineWidth: 1,
        labelText: n.label || _extract(n.content),
        labelFontSize: 9,
        labelFill: cssVar('--text-secondary'),
      },
    });
    edges.push({
      id: `se_${hubId}_${nid}`,
      source: hubId, target: nid,
      style: {
        stroke: '#4ecdc4' + Math.round((n.similarity || 0.5) * 99).toString(16).padStart(2, '0'),
        lineWidth: Math.max(0.5, (n.similarity || 0.5) * 2),
        lineDash: 0,
      },
    });
  }

  graph.setData({ nodes, edges, combos: [] });
  graph.setLayout({
    type: 'force',
    preventOverlap: true,
    nodeSize: 40,
    nodeSpacing: 40,
    linkDistance: 200,
    nodeStrength: -800,
    animated: true,
  });
  await graph.render();
  pushState();
}

function _extract(content) {
  if (!content) return 'memory';
  const lines = content.split('\n');
  for (const l of lines) {
    const t = l.trim();
    if (t.length > 10) return t.substring(0, 80);
  }
  return content.substring(0, 80);
}

// ── Search history ──
function getSearchHistory() {
  try { return JSON.parse(localStorage.getItem('imprint_search_history') || '[]'); } catch { return []; }
}
function addSearchHistory(query) {
  if (!query || query.length < 2) return;
  let history = getSearchHistory().filter(h => h.q !== query);
  history.unshift({ q: query, t: Date.now() });
  if (history.length > 10) history = history.slice(0, 10);
  localStorage.setItem('imprint_search_history', JSON.stringify(history));
}
function showSearchHistory() {
  const el = document.getElementById('search-history');
  const history = getSearchHistory();
  if (!history.length) { el.classList.remove('visible'); return; }
  const now = Date.now();
  el.innerHTML = history.map(h => {
    const ago = Math.round((now - h.t) / 60000);
    const timeStr = ago < 60 ? `${ago}m ago` : ago < 1440 ? `${Math.round(ago / 60)}h ago` : `${Math.round(ago / 1440)}d ago`;
    return `<div class="search-history-item" data-query="${escHtml(h.q)}"><span class="sh-time">${timeStr}</span>${escHtml(h.q)}</div>`;
  }).join('');
  el.classList.add('visible');
  el.querySelectorAll('.search-history-item').forEach(item => {
    item.addEventListener('mousedown', (e) => {
      e.preventDefault();
      const q = item.dataset.query;
      document.getElementById('search-box').value = q;
      el.classList.remove('visible');
      doSearch(q);
    });
  });
}
function hideSearchHistory() { document.getElementById('search-history').classList.remove('visible'); }

// ── Knowledge graph view ──
async function loadKnowledgeGraph(subject) {
  showLoading();
  currentLevel = 'kg';
  updateBreadcrumb();

  const url = subject ? `/api/kg/entity/${encodeURIComponent(subject)}` : '/api/kg';
  const data = await fetch(url).then(r => r.json());
  hideLoading();

  if (!data.nodes || !data.nodes.length) {
    if (graph) graph.clear();
    document.getElementById('empty-state').style.display = 'block';
    document.getElementById('empty-state').querySelector('h2').textContent = 'No knowledge graph facts yet';
    document.getElementById('empty-state').querySelector('p').innerHTML = 'Add facts via <code>mcp__imprint__kg_add</code>';
    return;
  }
  document.getElementById('empty-state').style.display = 'none';
  updateStats(data.total, data.nodes.length + ' entities');

  const nodes = data.nodes.map(n => ({
    id: n.id,
    data: {
      level: 'kg-entity',
      label: n.label,
      connections: n.connections,
    },
    style: {
      size: Math.max(20, Math.min(60, 15 + n.connections * 5)),
      fill: cssVar('--accent') + '33',
      stroke: cssVar('--accent'),
      lineWidth: 2,
      labelText: n.label.length > 30 ? n.label.substring(0, 27) + '...' : n.label,
      labelFontSize: 11,
    },
  }));

  const edges = data.edges.map(e => ({
    id: e.id,
    source: e.source,
    target: e.target,
    data: { label: e.label, ended: e.ended },
    style: {
      stroke: e.ended ? (e.color + '44') : e.color,
      lineWidth: e.ended ? 0.5 : 1.5,
      lineDash: e.ended ? [4, 4] : 0,
      endArrow: true,
      endArrowSize: 6,
      labelText: e.label,
      labelFontSize: 9,
      labelFill: cssVar('--text-muted'),
      labelBackground: true,
      labelBackgroundFill: cssVar('--bg-primary'),
      labelBackgroundRadius: 3,
      labelBackgroundPadding: [2, 4, 2, 4],
    },
  }));

  graph.setData({ nodes, edges, combos: [] });
  graph.setLayout({
    type: 'force',
    preventOverlap: true,
    nodeSize: 40,
    nodeSpacing: 60,
    linkDistance: 200,
    nodeStrength: -1500,
    animated: true,
  });
  await graph.render();
  pushState();
}

// ── Timeline view ──
async function loadTimeline(project) {
  showLoading();
  currentLevel = 'timeline';
  updateBreadcrumb();

  const url = project ? `/api/timeline?project=${encodeURIComponent(project)}&limit=300` : '/api/timeline?limit=300';
  const data = await fetch(url).then(r => r.json());
  hideLoading();

  if (!data.items || !data.items.length) {
    if (graph) graph.clear();
    return;
  }
  updateStats(data.total, Object.keys(data.buckets).length + ' months');

  // Group items by month, position chronologically
  const months = Object.keys(data.buckets).sort();
  const projectSet = [...new Set(data.items.map(i => i.project))];
  const projIndex = {};
  projectSet.forEach((p, i) => projIndex[p] = i);

  const nodes = [];
  const edges = [];

  // Month header nodes
  months.forEach((m, i) => {
    nodes.push({
      id: `month_${m}`,
      data: { level: 'timeline-month', label: m },
      style: {
        x: 150 + i * 200,
        y: 30,
        size: 10,
        fill: cssVar('--accent') + '44',
        stroke: cssVar('--accent'),
        lineWidth: 1,
        labelText: m,
        labelFontSize: 11,
        labelFill: cssVar('--text-secondary'),
        labelPlacement: 'top',
      },
    });
  });

  // Memory nodes positioned by month (x) and project (y)
  const monthItems = {};
  data.items.forEach(item => {
    let mKey = 'unknown';
    if (item.timestamp) {
      const d = new Date(item.timestamp * 1000);
      mKey = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0');
    }
    if (!monthItems[mKey]) monthItems[mKey] = [];
    monthItems[mKey].push(item);
  });

  const typeColors = TYPE_COLORS;
  let nodeCount = 0;
  months.forEach((m, mi) => {
    const items = monthItems[m] || [];
    items.slice(0, 50).forEach((item, ii) => {
      const nid = `tl_${item.id}`;
      const tc = typeColors[item.type] || '#60a5fa';
      const yBase = 80 + (projIndex[item.project] || 0) * 60;
      const yOffset = (ii % 5) * 12;
      nodes.push({
        id: nid,
        data: {
          level: 'leaf',
          memId: item.id,
          memType: item.type,
          project: item.project,
          source: item.source,
          content: item.content,
          tags: item.tags,
          label: item.label,
          borderColor: tc,
        },
        style: {
          x: 150 + mi * 200 + (ii % 10) * 15 - 60,
          y: yBase + yOffset,
          size: 10,
          fill: tc + '44',
          stroke: tc + '88',
          lineWidth: 1,
          labelText: '',
        },
      });
      nodeCount++;
      if (nodeCount > 500) return;
    });
  });

  // Project legend nodes on the left
  projectSet.forEach((p, i) => {
    nodes.push({
      id: `proj_label_${i}`,
      data: { level: 'label' },
      style: {
        x: 50,
        y: 80 + i * 60,
        size: 8,
        fill: _project_color_js(p) + '44',
        stroke: _project_color_js(p),
        lineWidth: 1,
        labelText: p,
        labelFontSize: 10,
        labelFill: cssVar('--text-secondary'),
        labelPlacement: 'right',
      },
    });
  });

  graph.setData({ nodes, edges: [], combos: [] });
  // Use fixed positions, no force layout
  graph.setLayout({ type: 'preset' });
  await graph.render();
  pushState();
}

function _project_color_js(name) {
  const PROJECT_COLORS = ['#ff6b6b','#4ecdc4','#60a5fa','#a78bfa','#fbbf24','#f472b6','#34d399','#ff8c42','#818cf8','#fb923c','#2dd4bf','#e879f9','#facc15','#38bdf8','#a3e635'];
  let h = 0;
  for (let i = 0; i < name.length; i++) h = ((h << 5) - h + name.charCodeAt(i)) | 0;
  return PROJECT_COLORS[Math.abs(h) % PROJECT_COLORS.length];
}

// ── View switching ──
let currentView = 'memories';
function setView(view) {
  currentView = view;
  document.querySelectorAll('.view-btn').forEach(b => b.classList.remove('active'));
  document.getElementById(`btn-${view}`).classList.add('active');
  // Show/hide filter sidebar sections based on view
  const filterSections = document.querySelectorAll('.filter-section');
  filterSections.forEach(s => s.style.display = view === 'memories' ? '' : 'none');
}
document.getElementById('btn-memories').addEventListener('click', () => { setView('memories'); loadOverview(); });
document.getElementById('btn-kg').addEventListener('click', () => { setView('kg'); loadKnowledgeGraph(); });
document.getElementById('btn-timeline').addEventListener('click', () => { setView('timeline'); loadTimeline(); });

// ── Filter sidebar ──
function buildFilterSidebar(facets, projects) {
  // Projects
  renderChips('fp-items', projects.map(p => ({ key: p.name, label: p.name, count: p.count, filterKey: 'project' })));
  // Types
  renderChips('ft-items', (facets.types || []).map(([v, c]) => ({ key: v, label: v, count: c, filterKey: 'type' })));
  // Languages
  renderChips('fl-items', (facets.langs || []).map(([v, c]) => ({ key: v, label: v, count: c, filterKey: 'lang' })));
  // Domains
  renderChips('fd-items', (facets.domains || []).map(([v, c]) => ({ key: v, label: v, count: c, filterKey: 'domain' })));
}

function renderChips(containerId, items) {
  const el = document.getElementById(containerId);
  if (!el) return;
  el.innerHTML = items.map(item => {
    const active = (activeFilters[item.filterKey] || []).includes(item.key);
    return `<span class="filter-chip ${active ? 'active' : ''}" data-key="${escHtml(item.filterKey)}" data-value="${escHtml(item.key)}">${escHtml(item.label)}<span class="count">${fmtNum(item.count)}</span></span>`;
  }).join('');

  el.querySelectorAll('.filter-chip').forEach(chip => {
    chip.addEventListener('click', () => {
      const key = chip.dataset.key;
      const val = chip.dataset.value;
      if (!activeFilters[key]) activeFilters[key] = [];
      const idx = activeFilters[key].indexOf(val);
      if (idx >= 0) {
        activeFilters[key].splice(idx, 1);
        if (!activeFilters[key].length) delete activeFilters[key];
      } else {
        activeFilters[key].push(val);
      }
      chip.classList.toggle('active');
      loadOverview(); // Re-fetch with filters
    });
  });
}

// ── Breadcrumb ──
function updateResetBtn() {
  const btn = document.getElementById('reset-btn');
  if (currentLevel === 'overview') {
    btn.style.display = 'none';
  } else {
    btn.style.display = 'block';
    btn.textContent = currentLevel === 'type' ? '\u2190 Back to ' + currentProject : '\u2190 Back to Overview';
  }
}

function updateBreadcrumb() {
  const bc = document.getElementById('breadcrumb');
  let html = '';

  if (currentLevel === 'overview') {
    html = '<span class="crumb current">Overview</span>';
  } else if (currentLevel === 'project') {
    html = '<span class="crumb" data-action="overview">Overview</span><span class="crumb-sep">&rsaquo;</span>';
    html += `<span class="crumb current">${escHtml(currentProject)}</span>`;
  } else if (currentLevel === 'type') {
    html = '<span class="crumb" data-action="overview">Overview</span><span class="crumb-sep">&rsaquo;</span>';
    html += `<span class="crumb" data-action="project" data-name="${escHtml(currentProject)}">${escHtml(currentProject)}</span><span class="crumb-sep">&rsaquo;</span>`;
    html += `<span class="crumb current">${escHtml(currentType)}</span>`;
  } else if (currentLevel === 'search') {
    html = '<span class="crumb" data-action="overview">Overview</span><span class="crumb-sep">&rsaquo;</span>';
    html += '<span class="crumb current">Search Results</span>';
  } else if (currentLevel === 'kg') {
    html = '<span class="crumb current">Knowledge Graph</span>';
  } else if (currentLevel === 'timeline') {
    html = '<span class="crumb current">Timeline</span>';
  }

  bc.innerHTML = html;
  bc.querySelectorAll('.crumb[data-action]').forEach(c => {
    c.addEventListener('click', () => {
      closeDetail();
      if (c.dataset.action === 'overview') loadOverview();
      else if (c.dataset.action === 'project') drillIntoProject(c.dataset.name);
    });
  });
  updateResetBtn();
}

// ── UI helpers ──
function showLoading() { document.getElementById('loading').classList.remove('hidden'); document.getElementById('loading').style.display = 'flex'; }
function hideLoading() { document.getElementById('loading').classList.add('hidden'); document.getElementById('loading').style.display = 'none'; }
function updateStats(total, projects) { document.getElementById('stats').textContent = `${fmtNum(total)} memories \u00b7 ${projects} projects`; }

function fmtNum(n) {
  if (n >= 1000000) return (n / 1000000).toFixed(1) + 'M';
  if (n >= 1000) return (n / 1000).toFixed(1) + 'k';
  return String(n);
}

function clampSize(count, min, max) {
  const s = Math.sqrt(count) * 3;
  return Math.max(min, Math.min(max, s));
}

function escHtml(s) {
  if (!s) return '';
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// ── SSE live updates ──
function connectSSE() {
  const es = new EventSource('/api/stream');
  es.addEventListener('update', async (e) => {
    try {
      const msg = JSON.parse(e.data);
      if (currentLevel === 'overview') {
        DATA = await api('/api/overview');
        if (DATA.projects && DATA.projects.length) {
          buildFilterSidebar(DATA.facets, DATA.projects);
          updateStats(DATA.total, DATA.projects.length);
          // Soft update: just resize nodes
          for (const p of DATA.projects) {
            try {
              graph.updateNodeData([{
                id: p.id,
                data: { count: p.count, label: `${p.name}\n(${fmtNum(p.count)})` },
                style: { size: clampSize(p.count, 40, 120), labelText: `${p.name}\n(${fmtNum(p.count)})` },
              }]);
            } catch (e) {}
          }
          graph.draw();
        }
      }
    } catch (err) {}
  });
  es.onerror = () => { es.close(); setTimeout(connectSSE, 3000); };
}

// ── Keyboard shortcuts ──
document.addEventListener('keydown', (e) => {
  if (e.key === '/' && document.activeElement !== document.getElementById('search-box')) {
    e.preventDefault();
    document.getElementById('search-box').focus();
  }
  if (e.key === 'Escape') {
    if (detailOpen) { closeDetail(); return; }
    const sb = document.getElementById('search-box');
    if (document.activeElement === sb) { sb.blur(); sb.value = ''; loadOverview(); return; }
    if (currentLevel === 'type' && currentProject) { drillIntoProject(currentProject); return; }
    if (currentLevel === 'project' || currentLevel === 'search') { loadOverview(); return; }
  }
});

// Search input
const searchBox = document.getElementById('search-box');
searchBox.addEventListener('input', (e) => {
  clearTimeout(searchTimeout);
  hideSearchHistory();
  searchTimeout = setTimeout(() => doSearch(e.target.value.trim()), 300);
});
searchBox.addEventListener('focus', () => { if (!searchBox.value.trim()) showSearchHistory(); });
searchBox.addEventListener('blur', () => { setTimeout(hideSearchHistory, 150); });

// Detail close button
document.getElementById('detail-close').addEventListener('click', closeDetail);

// Reset / back button
document.getElementById('reset-btn').addEventListener('click', () => {
  closeDetail();
  if (currentLevel === 'type' && currentProject) drillIntoProject(currentProject);
  else loadOverview();
});

// Sidebar toggle (mobile)
document.getElementById('sidebar-toggle').addEventListener('click', () => {
  document.getElementById('sidebar').classList.toggle('open');
});

// Resize handling
window.addEventListener('resize', () => {
  if (graph) {
    const c = document.getElementById('graph-container');
    graph.resize(c.clientWidth, c.clientHeight);
  }
});

// ── Layout picker ──
let currentLayoutType = 'force';
function getLayoutConfig(type, context) {
  if (type === 'radial') {
    return {
      type: 'radial',
      preventOverlap: true,
      nodeSize: 50,
      nodeSpacing: 30,
      unitRadius: context === 'overview' ? 200 : 150,
      animated: true,
    };
  }
  if (type === 'grid') {
    return {
      type: 'grid',
      preventOverlap: true,
      nodeSize: 50,
      sortBy: 'data.count',
      animated: true,
    };
  }
  // Default: force (return null to use view-specific force config)
  return null;
}
document.getElementById('layout-picker').addEventListener('click', async (e) => {
  const btn = e.target.closest('.layout-btn');
  if (!btn) return;
  currentLayoutType = btn.dataset.layout;
  document.querySelectorAll('.layout-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  // Re-layout without re-fetching data
  const cfg = getLayoutConfig(currentLayoutType, currentLevel);
  if (cfg) {
    graph.setLayout(cfg);
    await graph.layout();
  } else {
    // Re-render current view to get its native force config
    if (currentLevel === 'overview') await loadOverview();
    else if (currentLevel === 'project' && currentProject) await drillIntoProject(currentProject);
    else if (currentLevel === 'type' && currentProject && currentType) await drillIntoType(currentProject, currentType);
  }
});

// ── URL state ──
function pushState() {
  let hash = '#/';
  if (currentLevel === 'project' && currentProject) hash = `#/project/${encodeURIComponent(currentProject)}`;
  else if (currentLevel === 'type' && currentProject && currentType) hash = `#/project/${encodeURIComponent(currentProject)}/type/${encodeURIComponent(currentType)}`;
  else if (currentLevel === 'search') {
    const q = document.getElementById('search-box').value.trim();
    if (q) hash = `#/search/${encodeURIComponent(q)}`;
  }
  const fp = filterParams();
  if (fp) hash += (hash.includes('?') ? '&' : '?') + fp;
  if (location.hash !== hash) history.pushState(null, '', hash);
}
async function restoreFromHash() {
  const hash = decodeURIComponent(location.hash || '');
  if (!hash || hash === '#/') { await loadOverview(); return; }
  const m = hash.match(/^#\/project\/([^/]+)\/type\/([^?]+)/);
  if (m) { await loadOverview(); await drillIntoProject(decodeURIComponent(m[1])); await drillIntoType(decodeURIComponent(m[1]), decodeURIComponent(m[2])); return; }
  const mp = hash.match(/^#\/project\/([^/?]+)/);
  if (mp) { await loadOverview(); await drillIntoProject(decodeURIComponent(mp[1])); return; }
  const ms = hash.match(/^#\/search\/([^?]+)/);
  if (ms) { const q = decodeURIComponent(ms[1]); document.getElementById('search-box').value = q; await loadOverview(); await doSearch(q); return; }
  await loadOverview();
}
window.addEventListener('popstate', () => restoreFromHash());

// ── Theme toggle ──
function initTheme() {
  const saved = localStorage.getItem('imprint_theme');
  if (saved) document.documentElement.dataset.theme = saved;
  updateThemeIcon();
}
function toggleTheme() {
  const isDark = document.documentElement.dataset.theme !== 'light';
  document.documentElement.dataset.theme = isDark ? 'light' : '';
  localStorage.setItem('imprint_theme', isDark ? 'light' : 'dark');
  updateThemeIcon();
  // Update G6 graph background
  if (graph) {
    const canvas = document.querySelector('#graph-container canvas');
    if (canvas) canvas.style.background = getComputedStyle(document.documentElement).getPropertyValue('--bg-primary').trim();
  }
}
function updateThemeIcon() {
  const btn = document.getElementById('theme-toggle');
  if (btn) btn.innerHTML = document.documentElement.dataset.theme === 'light' ? '&#9728;' : '&#9790;';
}
document.getElementById('theme-toggle').addEventListener('click', toggleTheme);

// ── Statistics panel ──
async function loadStats() {
  const section = document.getElementById('stats-section');
  section.style.display = 'block';
  const body = document.getElementById('stats-body');
  body.innerHTML = '<i style="color:var(--text-muted);font-size:11px">Loading...</i>';

  const data = await fetch('/api/stats').then(r => r.json());
  function bars(items, color) {
    if (!items || !items.length) return '<i style="color:var(--text-muted);font-size:10px">None</i>';
    const max = Math.max(...items.map(([,c]) => c));
    return items.slice(0, 8).map(([name, count]) =>
      `<div class="stat-row"><span class="stat-label" title="${escHtml(name)}">${escHtml(name)}</span><div class="stat-bar"><div class="stat-bar-fill" style="width:${(count/max*100).toFixed(0)}%;background:${color}"></div></div><span class="stat-count">${fmtNum(count)}</span></div>`
    ).join('');
  }

  let html = `<div style="font-size:18px;color:var(--text-primary);margin-bottom:8px">${fmtNum(data.total)} <span style="font-size:11px;color:var(--text-muted)">memories</span></div>`;
  html += `<div class="stat-subtitle">By Type</div>${bars(data.types, '#4ecdc4')}`;
  html += `<div class="stat-subtitle">By Language</div>${bars(data.langs, '#60a5fa')}`;
  html += `<div class="stat-subtitle">By Domain</div>${bars(data.domains, '#fbbf24')}`;

  if (data.timeline && data.timeline.length) {
    const maxT = Math.max(...data.timeline.map(([,c]) => c));
    html += '<div class="stat-subtitle">Activity (monthly)</div>';
    html += '<div style="display:flex;align-items:end;gap:2px;height:50px">';
    for (const [month, count] of data.timeline) {
      const h = Math.max(2, (count / maxT) * 48);
      html += `<div title="${month}: ${count}" style="flex:1;height:${h}px;background:var(--accent);border-radius:2px 2px 0 0;opacity:0.7"></div>`;
    }
    html += '</div>';
    const first = data.timeline[0][0];
    const last = data.timeline[data.timeline.length - 1][0];
    html += `<div style="display:flex;justify-content:space-between;font-size:9px;color:var(--text-muted)"><span>${first}</span><span>${last}</span></div>`;
  }

  body.innerHTML = html;
}

// ── Workspace switcher ──
async function loadWorkspaces() {
  const data = await fetch('/api/workspaces').then(r => r.json());
  const sel = document.getElementById('workspace-select');
  sel.innerHTML = data.workspaces.map(w =>
    `<option value="${escHtml(w)}" ${w === data.active ? 'selected' : ''}>${escHtml(w)}</option>`
  ).join('');
}
document.getElementById('workspace-select').addEventListener('change', async (e) => {
  const ws = e.target.value;
  await fetch('/api/workspace/switch', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workspace: ws }),
  });
  activeFilters = {};
  await loadOverview();
});

// ── Chat panel ──
const chatState = {
  available: false,
  modelReady: false,
  sessionId: null,
  sessions: [],
  streaming: false,
  pendingAssistant: '',
  pendingToolCall: null,
};

async function chatFetchStatus() {
  try {
    const s = await fetch('/api/chat/status').then(r => r.json());
    chatState.available = true;
    chatState.installed = !!s.installed;
    chatState.modelReady = !!s.model_ready;
    chatState.statusRaw = s;
    // Chat is always on; the button waits only for the API to answer.
    document.getElementById('chat-toggle').style.display = 'inline-block';
    return s;
  } catch (_) { return null; }
}

async function chatLoadSessions() {
  const r = await fetch('/api/chat/sessions').then(x => x.json()).catch(() => ({sessions:[]}));
  chatState.sessions = r.sessions || [];
  chatRenderSessions();
}

function chatRenderSessions() {
  const list = document.getElementById('chat-sessions-list');
  if (!chatState.sessions.length) {
    list.innerHTML = '<div style="padding:10px;color:var(--text-muted);font-size:11px">No chats yet</div>';
    return;
  }
  list.innerHTML = chatState.sessions.map(s => `
    <div class="chat-session-item ${s.id === chatState.sessionId ? 'active' : ''}" data-id="${escHtml(s.id)}">
      <span class="chat-session-title" title="${escHtml(s.title)}">${escHtml(s.title)}</span>
      <button class="chat-session-del" title="Delete" data-del="${escHtml(s.id)}">&times;</button>
    </div>
  `).join('');
  list.querySelectorAll('.chat-session-item').forEach(el => {
    el.addEventListener('click', (e) => {
      if (e.target.classList.contains('chat-session-del')) return;
      chatSelectSession(el.dataset.id);
    });
  });
  list.querySelectorAll('.chat-session-del').forEach(el => {
    el.addEventListener('click', async (e) => {
      e.stopPropagation();
      if (!confirm('Delete this chat?')) return;
      await fetch(`/api/chat/sessions/${encodeURIComponent(el.dataset.del)}`, {method: 'DELETE'});
      if (chatState.sessionId === el.dataset.del) {
        chatState.sessionId = null;
        document.getElementById('chat-messages').innerHTML = '<div id="chat-empty"><h3>Ask your memory anything</h3></div>';
        document.getElementById('chat-title').textContent = 'New chat';
      }
      chatLoadSessions();
    });
  });
}

async function chatNewSession() {
  const r = await fetch('/api/chat/sessions', {method: 'POST'}).then(x => x.json());
  if (!r || !r.id) return;
  await chatLoadSessions();
  chatSelectSession(r.id);
}

async function chatSelectSession(id) {
  chatState.sessionId = id;
  const r = await fetch(`/api/chat/sessions/${encodeURIComponent(id)}`).then(x => x.json()).catch(() => null);
  if (!r) return;
  document.getElementById('chat-title').textContent = r.title || 'New chat';
  const box = document.getElementById('chat-messages');
  box.innerHTML = '';
  for (const m of (r.messages || [])) chatAppendSavedMessage(m);
  box.scrollTop = box.scrollHeight;
  chatRenderSessions();
}

function chatAppendSavedMessage(m) {
  if (m.role === 'user') chatAppendUserBubble(m.content);
  else if (m.role === 'assistant') chatAppendAssistantBubble(m.content);
  else if (m.role === 'tool') {
    const argsStr = m.tool_args ? JSON.stringify(m.tool_args) : '';
    chatAppendToolBubble(m.tool_name || 'tool', argsStr, m.content || '');
  }
}

function chatAppendUserBubble(text) {
  const box = document.getElementById('chat-messages');
  const empty = document.getElementById('chat-empty');
  if (empty) empty.remove();
  const el = document.createElement('div');
  el.className = 'chat-msg user';
  el.innerHTML = `<span class="chat-msg-role">You</span><div class="chat-msg-body"></div>`;
  el.querySelector('.chat-msg-body').textContent = text;
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
}

function chatAppendAssistantBubble(text) {
  const box = document.getElementById('chat-messages');
  const empty = document.getElementById('chat-empty');
  if (empty) empty.remove();
  const el = document.createElement('div');
  el.className = 'chat-msg assistant';
  el.innerHTML = `<span class="chat-msg-role">Istaryo Echo</span><div class="chat-msg-body"></div>`;
  el.querySelector('.chat-msg-body').textContent = text;
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return el.querySelector('.chat-msg-body');
}

function chatAppendToolBubble(name, argsStr, resultText) {
  const box = document.getElementById('chat-messages');
  const el = document.createElement('div');
  el.className = 'chat-msg tool';
  const head = document.createElement('div');
  head.className = 'chat-tool-head';
  head.textContent = `${name}(${argsStr || ''})`;
  const body = document.createElement('div');
  body.className = 'chat-tool-body';
  body.textContent = resultText || '…';
  head.addEventListener('click', () => head.classList.toggle('open'));
  el.appendChild(head);
  el.appendChild(body);
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return body;
}

function chatSetStatus(text, spinning = false) {
  const s = document.getElementById('chat-status');
  s.innerHTML = (spinning ? '<span class="chat-dot"></span>' : '') + escHtml(text || '');
}

async function chatSend() {
  if (chatState.streaming) return;
  const input = document.getElementById('chat-input');
  const text = input.value.trim();
  if (!text) return;

  if (!chatState.sessionId) {
    const r = await fetch('/api/chat/sessions', {method: 'POST'}).then(x => x.json());
    chatState.sessionId = r.id;
    await chatLoadSessions();
  }

  chatAppendUserBubble(text);
  input.value = '';
  input.style.height = 'auto';
  chatState.streaming = true;
  chatState.pendingAssistant = '';
  chatState.pendingToolCall = null;
  document.getElementById('chat-send').disabled = true;
  chatSetStatus('Thinking…', true);

  let liveBubble = null;

  try {
    const resp = await fetch('/api/chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({session_id: chatState.sessionId, message: text}),
    });
    if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`);

    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    let streamDone = false;
    while (!streamDone) {
      const {done, value} = await reader.read();
      if (done) break;
      buf += dec.decode(value, {stream: true});
      let sep;
      while ((sep = buf.indexOf('\n\n')) >= 0) {
        const frame = buf.slice(0, sep);
        buf = buf.slice(sep + 2);
        for (const line of frame.split('\n')) {
          if (!line.startsWith('data:')) continue;
          const json = line.slice(5).trim();
          if (!json) continue;
          let ev;
          try { ev = JSON.parse(json); } catch { continue; }
          chatHandleEvent(ev, (b) => { liveBubble = b; }, () => liveBubble);
          if (ev.type === 'done') streamDone = true;
        }
      }
    }
    try { await reader.cancel(); } catch (_) {}
  } catch (e) {
    chatSetStatus(`Error: ${e.message || e}`);
  } finally {
    chatState.streaming = false;
    document.getElementById('chat-send').disabled = false;
    chatLoadSessions();
  }
}

function chatFmtBytes(n) {
  if (!n || n < 0) return '';
  if (n < 1024) return n + ' B';
  if (n < 1024*1024) return (n/1024).toFixed(1) + ' KB';
  if (n < 1024*1024*1024) return (n/1024/1024).toFixed(1) + ' MB';
  return (n/1024/1024/1024).toFixed(2) + ' GB';
}

function chatEnsureDownloadBubble() {
  let el = document.getElementById('chat-download-bubble');
  if (el) return el;
  const box = document.getElementById('chat-messages');
  const empty = document.getElementById('chat-empty');
  if (empty) empty.remove();
  el = document.createElement('div');
  el.id = 'chat-download-bubble';
  el.className = 'chat-msg assistant';
  el.innerHTML = `
    <span class="chat-msg-role">Istaryo Echo</span>
    <div class="chat-msg-body">
      <div id="chat-dl-title" style="margin-bottom:8px;font-size:12px;color:var(--text-secondary)">Preparing model…</div>
      <div style="background:var(--bg-tertiary);border-radius:6px;height:8px;overflow:hidden">
        <div id="chat-dl-bar" style="background:var(--accent);height:100%;width:0%;transition:width 0.2s"></div>
      </div>
      <div id="chat-dl-meta" style="margin-top:6px;font-size:11px;color:var(--text-muted);font-family:'SF Mono','Fira Code',monospace"></div>
    </div>`;
  box.appendChild(el);
  box.scrollTop = box.scrollHeight;
  return el;
}

function chatRemoveDownloadBubble() {
  const el = document.getElementById('chat-download-bubble');
  if (el) el.remove();
}

function chatHandleEvent(ev, setLive, getLive) {
  if (ev.type === 'download_start') {
    chatEnsureDownloadBubble();
    document.getElementById('chat-dl-title').textContent =
      `Downloading ${ev.file || 'model'} from ${ev.repo || 'Hugging Face'}…`;
    chatSetStatus('Downloading model…', true);
    return;
  } else if (ev.type === 'download_progress') {
    chatEnsureDownloadBubble();
    const pct = ev.total ? (ev.downloaded / ev.total * 100) : 0;
    document.getElementById('chat-dl-bar').style.width = pct.toFixed(1) + '%';
    const meta = ev.total
      ? `${chatFmtBytes(ev.downloaded)} / ${chatFmtBytes(ev.total)}  (${pct.toFixed(1)}%)`
      : `${chatFmtBytes(ev.downloaded)} downloaded`;
    document.getElementById('chat-dl-meta').textContent = meta;
    return;
  } else if (ev.type === 'download_complete') {
    chatRemoveDownloadBubble();
    chatSetStatus('Loading model…', true);
    return;
  }
  if (ev.type === 'token') {
    if (chatState.pendingToolCall) return;  // swallow tokens inside tool-call
    chatState.pendingAssistant += ev.text;
    let bubble = getLive();
    if (!bubble) { bubble = chatAppendAssistantBubble(''); setLive(bubble); }
    // Avoid showing raw <tool_call> markup mid-stream
    const safe = chatState.pendingAssistant.split('<tool_call>')[0];
    bubble.textContent = safe;
    const box = document.getElementById('chat-messages');
    box.scrollTop = box.scrollHeight;
  } else if (ev.type === 'tool_call') {
    // Finalize any prose that came before
    const live = getLive();
    if (live) {
      const safe = chatState.pendingAssistant.split('<tool_call>')[0].trim();
      live.textContent = safe;
      if (!safe) live.parentElement.remove();
    }
    setLive(null);
    chatState.pendingAssistant = '';
    chatState.pendingToolCall = ev;
    const argsStr = JSON.stringify(ev.args || {});
    const body = chatAppendToolBubble(ev.name, argsStr, 'running…');
    chatState.pendingToolCall._bodyEl = body;
    chatSetStatus(`Calling ${ev.name}…`, true);
  } else if (ev.type === 'tool_result') {
    if (chatState.pendingToolCall && chatState.pendingToolCall._bodyEl) {
      chatState.pendingToolCall._bodyEl.textContent = ev.result || '';
    }
    chatState.pendingToolCall = null;
    chatSetStatus('Thinking…', true);
  } else if (ev.type === 'assistant_message') {
    // Final cleaned assistant text from backend — replace any live bubble
    const live = getLive();
    if (live) live.textContent = ev.text;
    else chatAppendAssistantBubble(ev.text);
    setLive(null);
    chatState.pendingAssistant = '';
  } else if (ev.type === 'error') {
    chatAppendAssistantBubble(`[error] ${ev.error || 'unknown error'}`);
    setLive(null);
  } else if (ev.type === 'done') {
    chatSetStatus('');
  }
}

function chatToggle() {
  const panel = document.getElementById('chat-panel');
  const btn = document.getElementById('chat-toggle');
  const open = panel.classList.toggle('open');
  btn.classList.toggle('active', open);
  if (open) {
    chatLoadSessions();
    document.getElementById('chat-workspace-badge').textContent = document.getElementById('workspace-select').value || 'default';
    setTimeout(() => document.getElementById('chat-input').focus(), 260);
  }
}

async function initChat() {
  const s = await chatFetchStatus();
  if (!s) return;

  document.getElementById('chat-toggle').addEventListener('click', chatToggle);
  document.getElementById('chat-close').addEventListener('click', chatToggle);
  document.getElementById('chat-new-btn').addEventListener('click', chatNewSession);
  document.getElementById('chat-send').addEventListener('click', chatSend);

  const input = document.getElementById('chat-input');
  input.addEventListener('input', () => {
    input.style.height = 'auto';
    input.style.height = Math.min(120, input.scrollHeight) + 'px';
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); chatSend(); }
  });

  const title = document.getElementById('chat-title');
  title.addEventListener('blur', async () => {
    if (!chatState.sessionId) return;
    const newTitle = title.textContent.trim() || 'New chat';
    await fetch(`/api/chat/sessions/${encodeURIComponent(chatState.sessionId)}/rename`, {
      method: 'POST', headers: {'Content-Type':'application/json'},
      body: JSON.stringify({title: newTitle}),
    });
    chatLoadSessions();
  });
  title.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); title.blur(); }
  });

  document.addEventListener('keydown', (e) => {
    const ctrl = e.ctrlKey || e.metaKey;
    if (ctrl && e.key.toLowerCase() === 'k') {
      e.preventDefault(); chatToggle();
    } else if (ctrl && e.shiftKey && e.key.toLowerCase() === 'o') {
      e.preventDefault();
      if (document.getElementById('chat-panel').classList.contains('open')) chatNewSession();
    } else if (e.key === 'Escape' && document.getElementById('chat-panel').classList.contains('open')) {
      if (document.activeElement === document.getElementById('chat-input')) return;
      chatToggle();
    }
  });

  if (!s.installed) {
    const box = document.getElementById('chat-messages');
    box.innerHTML = `<div id="chat-empty">
      <h3>llama-cpp-python not installed</h3>
      <p style="margin-bottom:6px">Re-run <code>istaryo setup</code>, or:</p>
      <p><code>pip install llama-cpp-python</code></p>
      <p style="margin-top:8px;color:var(--text-muted);font-size:11px">${escHtml(s.error || '')}</p>
    </div>`;
    document.getElementById('chat-input').disabled = true;
    document.getElementById('chat-send').disabled = true;
  } else if (!s.model_ready) {
    const box = document.getElementById('chat-messages');
    box.innerHTML = `<div id="chat-empty">
      <h3>Model not cached yet</h3>
      <p>First send will auto-download <code>${escHtml(s.model_file || 'the GGUF')}</code> from <code>${escHtml(s.model_repo || '')}</code>.</p>
      <p style="margin-top:8px;color:var(--text-muted);font-size:11px">Or set <code>chat.model_path</code> via <code>istaryo config set</code>.</p>
    </div>`;
  }
}

// Refresh workspace badge + sessions when workspace switches
const _origWsChange = document.getElementById('workspace-select');
_origWsChange.addEventListener('change', () => {
  chatState.sessionId = null;
  document.getElementById('chat-workspace-badge').textContent = _origWsChange.value || 'default';
  if (chatState.available) chatLoadSessions();
});

// ── Boot ──
async function boot() {
  initTheme();
  initGraph();
  loadWorkspaces();
  loadStats();
  await restoreFromHash();
  connectSSE();
  initChat();
}

boot();

})();
</script>
</body>
</html>"""


# ── HTTP handler ──────────────────────────────────────────────

class VizHandler(http.server.BaseHTTPRequestHandler):
    def parse_request(self):
        if not super().parse_request():
            return False
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        # Its own page's origin only, and nothing another site's page sends
        # but a link to its page, as the dashboard API (ADRs 0355, 0367).
        another_site = (from_another_site(self.headers)
                        and not opens_a_page(self.command, urlparse(self.path).path, self.headers))
        if (not loopback_address(self.client_address[0]) or not local_host(host)
                or (origin is not None and not own_origin(origin, host)) or another_site):
            self.send_error(403, "Only local dashboard requests are allowed")
            return False
        return True

    def end_headers(self):
        # No page of another origin may embed it (ADR 0359).
        for name, value in FRAME_HEADERS:
            self.send_header(name, value)
        super().end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        qs = parse_qs(parsed.query, keep_blank_values=True)

        # Flatten single-value params, keep multi-value as lists
        def param(key, default=""):
            vals = qs.get(key, [])
            return vals[0] if len(vals) == 1 else (vals if vals else default)

        def param_list(key):
            return qs.get(key, [])

        def filters_from_qs():
            f = {}
            for k in ("type", "lang", "domain", "layer"):
                v = param_list(k)
                if v:
                    f[k] = v
            return f if f else None

        if path == "/api/overview":
            data = _get_overview(filters_from_qs())
            self._json(data)

        elif path.startswith("/api/project/"):
            name = path[len("/api/project/"):]
            from urllib.parse import unquote
            name = unquote(name)
            data = _get_project_detail(name, filters_from_qs())
            self._json(data)

        elif path == "/api/nodes":
            data = build_node_page(
                project=param("project"),
                type_=param("type"),
                domain=param("domain"),
                lang=param("lang"),
                limit=int(param("limit") or "500"),
                offset_id=param("offset"),
            )
            self._json(data)

        elif path == "/api/search":
            q = param("q")
            if not q:
                self._json({"nodes": []})
            else:
                data = search_nodes(
                    query=q,
                    project=param("project"),
                    type_=param("type"),
                    domain=param("domain"),
                    limit=int(param("limit") or "20"),
                )
                self._json(data)

        elif path == "/api/neighbors":
            nid = param("id")
            k = int(param("k") or "10")
            if not nid:
                self._json({"source": "", "neighbors": []})
            else:
                data = get_neighbors(nid, k)
                self._json(data)

        elif path == "/api/stats":
            data = build_stats()
            self._json(data)

        elif path == "/api/cross-project":
            data = build_cross_project_similarity()
            self._json(data)

        elif path.startswith("/api/memory/"):
            mid = path[len("/api/memory/"):]
            from urllib.parse import unquote
            mid = unquote(mid)
            data = get_memory(mid)
            self._json(data)

        elif path == "/api/timeline":
            project = param("project", "")
            limit = int(param("limit") or "500")
            data = build_timeline(project=project, limit=limit)
            self._json(data)

        elif path == "/api/kg":
            subject = param("subject", "")
            limit = int(param("limit") or "200")
            data = build_kg_data(subject=subject, limit=limit)
            self._json(data)

        elif path.startswith("/api/kg/entity/"):
            entity = path[len("/api/kg/entity/"):]
            from urllib.parse import unquote
            entity = unquote(entity)
            data = build_kg_data(subject=entity, limit=50)
            self._json(data)

        elif path.startswith("/api/source/"):
            source_key = path[len("/api/source/"):]
            from urllib.parse import unquote
            source_key = unquote(source_key)
            data = build_source_lineage(source_key)
            self._json(data)

        elif path == "/api/topics":
            data = build_topic_overview(filters_from_qs())
            self._json(data)

        elif path.startswith("/api/topic/"):
            topic_name = path[len("/api/topic/"):]
            from urllib.parse import unquote
            topic_name = unquote(topic_name)
            data = build_topic_detail(topic_name)
            self._json(data)

        elif path == "/api/workspaces":
            self._json({
                "active": config.get_active_workspace(),
                "workspaces": config.get_known_workspaces(),
            })

        elif path == "/api/chat/status":
            self._json(chat_mod.status())

        elif path == "/api/chat/sessions":
            self._json({"sessions": chat_store.list_sessions()})

        elif path.startswith("/api/chat/sessions/"):
            from urllib.parse import unquote
            sid = unquote(path[len("/api/chat/sessions/"):])
            sess = chat_store.get_session(sid)
            if not sess:
                self.send_response(404)
                self.end_headers()
            else:
                sess["messages"] = chat_store.get_messages(sid)
                self._json(sess)

        elif path == "/api/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                seen, version = data_fingerprint(), 0
                while True:
                    time.sleep(2)
                    current = data_fingerprint()
                    if current != seen:
                        seen, version = current, version + 1
                        msg = json.dumps({"version": version})
                        self.wfile.write(f"event: update\ndata: {msg}\n\n".encode())
                    else:
                        self.wfile.write(": heartbeat\n\n".encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

        else:
            # Serve HTML page
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(HTML_PAGE.encode())

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if path == "/api/workspace/switch":
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else {}
            name = body.get("workspace", "")
            if not name:
                self._json({"error": "workspace name required"})
                return
            err = config.validate_workspace_name(name)
            if err:
                self._json({"error": err})
                return
            config.switch_workspace(name)
            # Reset Qdrant client to pick up new collection
            vs._client = None
            self._json({"ok": True, "active": config.get_active_workspace()})

        elif path == "/api/chat/sessions":
            sid = chat_store.create_session()
            sess = chat_store.get_session(sid)
            self._json(sess or {"id": sid})

        elif path.endswith("/rename") and path.startswith("/api/chat/sessions/"):
            from urllib.parse import unquote
            sid = unquote(path[len("/api/chat/sessions/"):-len("/rename")])
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else {}
            title = (body.get("title") or "").strip() or "New chat"
            ok = chat_store.rename_session(sid, title)
            self._json({"ok": ok})

        elif path == "/api/chat":
            self._handle_chat_stream()

        else:
            self.send_response(404)
            self.end_headers()

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        if path.startswith("/api/chat/sessions/"):
            from urllib.parse import unquote
            sid = unquote(path[len("/api/chat/sessions/"):])
            ok = chat_store.delete_session(sid)
            self._json({"ok": ok})
        else:
            self.send_response(404)
            self.end_headers()

    def _handle_chat_stream(self):
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length)) if length else {}
        except json.JSONDecodeError:
            self.send_response(400)
            self.end_headers()
            return
        sid = body.get("session_id") or ""
        user_msg = body.get("message") or ""
        if not sid or not user_msg.strip():
            self.send_response(400)
            self.end_headers()
            return

        sess = chat_store.get_session(sid)
        if not sess:
            self.send_response(404)
            self.end_headers()
            return

        prior = chat_store.get_messages(sid)
        chat_store.append_message(sid, role="user", content=user_msg)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        workspace = config.get_active_workspace()
        pending_tool: dict | None = None
        try:
            for ev in chat_mod.stream_reply(prior, user_msg, workspace=workspace):
                etype = ev.get("type")
                if etype == "tool_call":
                    pending_tool = ev
                elif etype == "tool_result" and pending_tool:
                    chat_store.append_message(
                        sid,
                        role="tool",
                        content=ev.get("result", ""),
                        tool_name=pending_tool.get("name"),
                        tool_args=pending_tool.get("args"),
                    )
                    pending_tool = None
                elif etype == "assistant_message":
                    chat_store.append_message(
                        sid, role="assistant", content=ev.get("text", ""),
                    )
                try:
                    self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return
        except Exception as e:
            try:
                err = json.dumps({"type": "error", "error": str(e)})
                self.wfile.write(f"data: {err}\n\n".encode())
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


# ── Chrome launcher ──────────────────────────────────────────

def launch_app_window(url: str):
    chrome_flags = [
        f"--app={url}",
        "--window-size=1200,800",
        "--disable-extensions",
        "--disable-default-apps",
        "--no-first-run",
    ]

    candidates = []
    system = plat.system()

    if system == "Linux":
        is_wsl = os.path.exists("/proc/version") and "microsoft" in open("/proc/version", encoding="utf-8").read().lower()
        if is_wsl:
            for win_path in [
                "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe",
                "/mnt/c/Program Files (x86)/Google/Chrome/Application/chrome.exe",
            ]:
                if os.path.exists(win_path):
                    candidates.append(win_path)
        candidates.extend(["chromium", "chromium-browser", "google-chrome", "google-chrome-stable"])
    elif system == "Darwin":
        candidates.append("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        candidates.extend(["chromium", "google-chrome"])
    elif system == "Windows":
        candidates.extend([
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe"),
        ])

    for candidate in candidates:
        chrome = shutil.which(candidate) or (candidate if os.path.exists(candidate) else None)
        if chrome:
            try:
                subprocess.Popen([chrome] + chrome_flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except Exception:
                continue

    webbrowser.open(url)


# ── Main ──────────────────────────────────────────────────────

def main():
    port = DEFAULT_PORT
    args = sys.argv[1:]
    for i, arg in enumerate(args):
        if arg == "--port" and i + 1 < len(args):
            port = int(args[i + 1])

    print(f"\n  \033[0;36mStarting Istaryo Imprint Graph...\033[0m")

    # Warm up the Qdrant connection and the overview cache
    overview = _get_overview()
    print(f"  {overview['total']} memories, {len(overview['projects'])} projects")

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), VizHandler)
    url = f"http://127.0.0.1:{port}"
    print(f"\n  \033[0;33m\u2726 Istaryo Imprint Graph running at {url}\033[0m")
    print(f"  \033[2mLive updates enabled \u00b7 Press Ctrl+C to stop\033[0m\n")

    threading.Timer(0.5, lambda: launch_app_window(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Stopped.")
        server.shutdown()


if __name__ == "__main__":
    main()
