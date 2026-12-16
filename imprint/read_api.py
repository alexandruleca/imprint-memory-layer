"""Read and format Imprint evidence for MCP, recall, chat and voice."""

from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import AliasChoices, Field

from . import config, imprint_graph as kg, origin as write_origin, retrieval, vectorstore as vs
from .embeddings import ModelNotDownloaded
from .mcp_output import fact_line, missing_label, missing_note, recorded_date

# A ranked result reaches the agent when its similarity is at least
# RELEVANCE_THRESHOLD or its lexical score at least RELEVANCE_LEXICAL_MIN
# (ADR 0364). Measured on the shipped embedding model: another model's
# similarities lie on another scale, so it keeps the earlier rule, 0.2 or any
# lexical overlap.
def relevance_cut_off() -> tuple[float, float]:
    """``(RELEVANCE_THRESHOLD, RELEVANCE_LEXICAL_MIN)`` for the embedding model configured now."""
    return (0.475, 2.0) if config.shipped_embedding() else (0.2, 0.0)


RELEVANCE_THRESHOLD, RELEVANCE_LEXICAL_MIN = relevance_cut_off()

# Token budget splits (~1100 tokens total)
L1_MAX_ENTRIES = 15
L1_MAX_CHARS = 2400   # ~600 tokens — essential decisions/patterns
RECENT_MAX_ENTRIES = 8
RECENT_MAX_CHARS = 800  # ~200 tokens — recent activity

# Search output budget
SEARCH_MAX_CONTENT_CHARS = 1500  # per-result full-body truncation when hydrated

# Auto-hydrate: full body for top-N, preview for rest
SEARCH_PREVIEW_CHARS = 180       # per-result preview length in index mode
SEARCH_HYDRATE_BUDGET_CHARS = 2000  # stop hydrating once cumulative exceeds this
SEARCH_HIGH_CONF_SIM = 0.60      # hydrate top-1 only above this
SEARCH_LOW_CONF_SIM = 0.35       # hydrate top-3 below this for context

# Shared with MCP so a workspace already searched by chat skips the session preamble.
woken_workspaces: set[str] = set()


def validate_workspace(workspace: str) -> tuple[str | None, str | None]:
    """Resolve and validate workspace parameter.
    Returns (resolved_workspace_or_None, error_message_or_None)."""
    workspace = workspace or config.get_active_workspace()
    err = config.validate_workspace_name(workspace)
    if err:
        return None, f"Invalid workspace name: {err}"
    if workspace not in config.get_known_workspaces():
        # Other workspaces' names stay out of the error (ADR 0386): the person lists them.
        return None, (f"Unknown workspace '{workspace}'. Ask the user which workspace to use; "
                      f"`istaryo workspace` lists this device's workspaces, and "
                      f"`istaryo workspace use <name>` creates or assigns one once the user chooses it.")
    return workspace, None



def search_rows(query: Annotated[str, Field(min_length=1, max_length=4000)], project: str = "",
                type: str = "", lang: str = "", layer: str = "", kind: str = "", domain: str = "",
                limit: int = 5, offset: int = 0, mode: Literal["hybrid", "semantic"] = "hybrid",
                source: str = "", *, workspace: str, notes: list[str] | None = None) -> list[dict]:
    if not query.strip():
        raise ValueError("query is required")
    if len(query) > 4000 or mode not in {"hybrid", "semantic"}:
        raise ValueError("query must be at most 4000 characters; mode must be hybrid or semantic")
    tag_filters: dict = {}
    if lang:
        tag_filters["lang"] = lang
    if layer:
        tag_filters["layer"] = layer
    if kind:
        tag_filters["kind"] = kind
    if domain:
        doms = [d.strip() for d in domain.split(",") if d.strip()]
        if doms:
            tag_filters["domain"] = doms
    return vs.search(
        query, limit=max(1, min(limit, 50)), offset=max(0, min(offset, 255)), project=project, type=type,
        tag_filters=tag_filters or None, workspace=workspace, mode=mode, source=source, notes=notes,
    )



def memory_row(memory_id: str, *, workspace: str) -> dict:
    from .cli_viz import get_memory as read_memory
    return dict(read_memory(memory_id, workspace=workspace))



def _memory_id(id: str) -> str:
    return id.split(":", 1)[-1] if id.startswith("chunk:") else id



def neighbor_rows(id: str, k: int = 10, *, workspace: str) -> list[dict]:
    from .cli_viz import get_neighbors
    data = get_neighbors(_memory_id(id), k=max(1, min(int(k or 10), 30)), workspace=workspace)
    return (data or {}).get("neighbors", []) if isinstance(data, dict) else []



def chunk_rows(source: str, start: int = 0, end: int = -1, project: str = "", *, workspace: str) -> list[dict]:
    start = max(0, start)
    if end >= 0 and end < start:
        raise ValueError("end must be greater than or equal to start")
    end_val = min(end, start + 19) if end >= start else start + 19
    return vs.get_chunks_by_source(source, start=start, end=end_val, project=project, workspace=workspace)



def summary_row(source: str, project: str = "", *, workspace: str) -> dict | None:
    return vs.get_source_summary(source, project=project, workspace=workspace)



def source_rows(project: str = "", lang: str = "", layer: str = "", limit: int = 50, *,
                workspace: str) -> list[tuple[str, int]]:
    return vs.list_sources(project=project, lang=lang, layer=layer, limit=max(1, min(limit, 200)),
                           workspace=workspace)



def gone_sources(project: str = "", *, workspace: str) -> dict[str, tuple[str, float]]:
    """{source: (project, missing_since)} of the files gone from this device's
    disk whose snapshots are kept (ADR 0196)."""
    from . import source_snapshots
    return {source: (owner, since) for (owner, source), since in source_snapshots.missing(workspace).items()
            if not project or owner == project}



def fact_rows(subject: str = "", predicate: str = "", limit: int = 20, *, workspace: str) -> list[dict]:
    return kg.query(subject=subject, predicate=predicate, limit=max(1, min(limit, 100)), workspace=workspace)



def _first_meaningful_line(text: str, max_len: int = 200) -> str:
    """Extract the first meaningful line, skipping headers/frontmatter/code markers."""
    for line in text.split("\n"):
        line = line.strip()
        if not line or len(line) < 10:
            continue
        if line.startswith(("---", "#", "[", "```", "import ", "from ", "const ", "export ")):
            continue
        if line.startswith(("name:", "description:", "type:")):
            continue
        if len(line) > max_len:
            cut = line[:max_len].rfind(" ")
            return line[:cut] + "..." if cut > 0 else line[:max_len] + "..."
        return line
    return text[:max_len].strip()



def search(query: str, *, workspace: str = "", **options) -> str:
    """Find evidence across memories using semantic and exact-term rank fusion.
    Returns bounded excerpts plus provenance. Verify live sources before edits.

    Args:
        query: Natural-language query
        project: Filter by project (optional)
        type: Filter by type: decision, pattern, finding, bug, architecture (optional)
        lang: Filter by lang tag: python, typescript, go, markdown (optional)
        layer: Filter by layer: api, ui, tests, infra, config, docs (optional)
        kind: Filter by kind: source, test, migration, readme (optional)
        domain: Filter by domain(s), comma-separated (optional)
        limit: Max results (default 5)
        offset: Skip first N for pagination
        workspace: Target workspace (optional)
        mode: hybrid (default) or semantic
        source: Exact source path filter (optional)
        detail: compact excerpts (default), or full with session context
        max_chars: Response character budget, 1200–12000 (default 4000); not tokens
    """
    ws, error = validate_workspace(workspace)
    if error:
        return error
    return search_response(query, workspace=ws, **options)


def search_response(query: str, *, workspace: str, detail: str = "compact", max_chars: int = 4000,
                    limit: int = 5, offset: int = 0, read_rows=None,
                    relevance: tuple[float, float] | None = None,
                    full_context: Callable[[str], str | None] | None = None,
                    graph_followups: bool = True, **filters) -> str:
    """Read and format one page in an already validated workspace."""
    if detail not in {'compact', 'full'} or not 1200 <= max_chars <= 12000:
        return 'Error: detail must be compact or full; max_chars must be 1200–12000'
    notes: list[str] = []
    reader = search_rows if read_rows is None else read_rows
    try:
        results = reader(query, limit=limit, offset=offset, workspace=workspace, notes=notes, **filters)
    except (ValueError, ModelNotDownloaded) as error:
        return f"Error: {error}"
    limit = max(1, min(limit, 50))
    offset = max(0, min(offset, 255))

    thresholds = relevance if relevance is not None else (RELEVANCE_THRESHOLD, RELEVANCE_LEXICAL_MIN)

    if detail == 'compact':
        from .mcp_output import compact_search
        return compact_search(results, query, workspace, offset, limit, max_chars, *thresholds, notes=notes)

    # ── Auto-wake: prepend session context on first search call ──
    # It takes at most half of the budget, so the results always have room.
    prefix = ""
    if full_context is not None and (context := full_context(workspace)) is not None:
        room = max_chars // 2
        if len(context) > room:
            cut = '\n… [session context cut to leave room for the results]'
            context = context[:room - len(cut)] + cut
        prefix = context + "\n\n---\n\n"
    prefix += "".join(note + "\n\n" for note in notes)

    if not results:
        return prefix + "No results. Try reading the relevant files directly."

    # Filter by similarity threshold
    relevant = [r for r in results if retrieval.relevant(r, *thresholds)]
    if not relevant:
        return prefix + "No relevant matches found. Try reading the relevant files directly."

    lines = []

    if offset > 0:
        lines.append(f"(Showing results {offset + 1}–{offset + len(relevant)})\n")

    # ── Confidence + hydration policy ──
    # High conf (top_sim >= HIGH): hydrate top-1 only. User can follow up by id.
    # Low conf (top_sim < LOW): hydrate top-3 for extra context (likely need more).
    # Mid: hydrate top-2. Always budget-cap at SEARCH_HYDRATE_BUDGET_CHARS cumulative.
    top_sim = relevant[0]["similarity"] if relevant else 0.0
    if top_sim >= SEARCH_HIGH_CONF_SIM:
        hydrate_target = 1
        lines.append("Strong semantic match — verify current sources before making changes.\n")
    elif top_sim < SEARCH_LOW_CONF_SIM:
        hydrate_target = 3
        lines.append("Limited semantic similarity — inspect evidence and use current source files if needed.\n")
    else:
        hydrate_target = 2

    hydrated_chars = 0
    for i, r in enumerate(relevant, 1):
        meta = [r.get("match_type", "semantic")]
        if r.get("source_hash"):
            meta.append("sha256:" + r["source_hash"][:12])
        if r["project"]:
            meta.append(r["project"])
        if r["source"]:
            meta.append(r["source"])
        if str(r["source"] or "").startswith("artifact/"):
            from .artifacts.search import hit_label
            meta.append(hit_label(r["source"], workspace))
        if maker := write_origin.taken_by(r):
            meta.append('taken by ' + maker['taken_by'])
        if day := recorded_date(r):
            meta.append('recorded ' + day)
        origin = r.get('recorded_device') or {}
        meta.append('recorded on: ' + (origin.get('name') or 'unknown origin') + (f" [{origin['id']}]" if origin.get('id') else ''))
        path_info = r.get('path_context') or {}
        if path_info.get('original_source_path'):
            meta.append('original path (reference): ' + str(path_info['original_source_path'])[:1024])
            meta.append('path status: ' + path_info.get('path_status', 'unknown'))
        if path_info.get('local_source_path'):
            meta.append('local path (verify): ' + str(path_info['local_source_path'])[:1024])
        tags = r.get("tags") or {}
        tag_bits = []
        if isinstance(tags, dict):
            if tags.get("lang"):
                tag_bits.append(tags["lang"])
            if tags.get("layer"):
                tag_bits.append(tags["layer"])
            for d in (tags.get("domain") or [])[:3]:
                tag_bits.append(d)
        if tag_bits:
            meta.append("#" + " #".join(tag_bits))
        meta_str = " | ".join(meta) if meta else ""

        rid = r.get("id") or ""
        score = ("(exact-term match, not scored by meaning)" if r.get("match_type") == "lexical"
                 else f"(semantic similarity: {r['similarity']:.3f})")
        # Numbered across pages, as compact output is: page 2 starts at offset + 1.
        header = f"[{offset + i}] id:{rid}  {meta_str}  {score}"
        lines.append(header)
        if r.get("type") == "pattern":
            lines.append(f"  [cross-project pattern from {r.get('project', '?')}]")

        content = r["content"]
        should_hydrate = (
            i <= hydrate_target
            and hydrated_chars + min(len(content), SEARCH_MAX_CONTENT_CHARS) <= SEARCH_HYDRATE_BUDGET_CHARS + SEARCH_MAX_CONTENT_CHARS
        )
        if should_hydrate:
            if len(content) > SEARCH_MAX_CONTENT_CHARS:
                source = r.get("source", "")
                hint = f'\n  … [truncated — get_memory(memory_id="{rid}") for full]' if source else "\n  … [truncated]"
                content = content[:SEARCH_MAX_CONTENT_CHARS] + hint
            lines.append(content)
            hydrated_chars += len(content)
        else:
            # Index-only preview
            preview = _first_meaningful_line(r["content"], max_len=SEARCH_PREVIEW_CHARS)
            lines.append(f"  · {preview}")
        lines.append("")

    # Hint about more results when the page was full, before the threshold
    # took rows out of it: those rows are passed over, not the ones after them.
    next_offset = offset + limit
    if len(results) >= limit:
        lines.append(
            f"({len(relevant)} results shown. More may exist — call again with offset={next_offset}.)"
        )

    # Follow-up hints so the model keeps exploring instead of stopping here.
    top_projects: dict[str, int] = {}
    top_topics: dict[str, int] = {}
    for r in relevant:
        p = r.get("project") or ""
        if p:
            top_projects[p] = top_projects.get(p, 0) + 1
        for t in ((r.get("tags") or {}).get("topics") or [])[:3]:
            if t:
                top_topics[t] = top_topics.get(t, 0) + 1

    followups: list[str] = []
    if graph_followups:
        if top_projects:
            proj = max(top_projects, key=top_projects.get)
            followups.append(f'graph_scope("project:{proj}")')
        if top_topics:
            topic = max(top_topics, key=top_topics.get)
            followups.append(f'graph_scope("topic:{topic}")')
        if relevant:
            first_id = relevant[0].get("id") or ""
            if first_id:
                followups.append(f'neighbors(id="{first_id}")')
    elif relevant:
        first_id = relevant[0].get("id") or ""
        if first_id:
            followups.append(f'get_memory(memory_id="{first_id}")')
        source = relevant[0].get("source") or ""
        project = relevant[0].get("project") or ""
        if source:
            args = f'source="{source}"' + (f', project="{project}"' if project else '')
            followups.append(f'read_source({args})')

    if followups:
        lines.append("")
        lines.append("Follow up if this is incomplete: " + "  |  ".join(followups))

    output = prefix + "\n".join(lines)
    if len(output) > max_chars:
        notice = '\n… [response budget reached; narrow filters or expand a selected ID with get_memory]'
        output = output[:max_chars - len(notice)] + notice
    return output



def wake_up(workspace: str = "") -> str:
    """Internal: build session-start context. Called automatically by search()
    on first invocation; no longer exposed as an MCP tool to save schema bytes.

    Args:
        workspace: Target a specific workspace instead of the active one (optional)
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err
    facts = kg.recent(limit=10, workspace=ws)
    lines = []

    display_ws = ws or config.get_active_workspace()
    if display_ws != "default":
        label = "Workspace" if ws else "Active workspace"
        lines.append(f"{label}: {display_ws}")
        lines.append("")

    # ── Section 1: Project overview (facet-based, no scan) ──
    from .project_associations import project_counts
    project_facets = project_counts(ws, limit=20)
    if project_facets:
        lines.append("Projects in memory:")
        for name, count in project_facets:
            lines.append(f"  {name} ({count} memories)")

    # ── Section 2: L1 Essential Story ──
    essential = vs.recent_ordered(
        limit=50,
        types=["decision", "pattern", "preference", "bug", "milestone", "architecture"],
        workspace=ws,
    )
    if essential:
        type_weight = {
            "decision": 5, "preference": 4, "pattern": 3,
            "bug": 3, "architecture": 2, "milestone": 2, "finding": 1,
        }
        scored = sorted(essential, key=lambda r: -type_weight.get(r["type"], 1))

        lines.append("\nEssential context:")
        total_chars = 0
        for r in scored[:L1_MAX_ENTRIES]:
            summary = _first_meaningful_line(r["content"], max_len=180)
            entry = f"  • [{r['type']}] {summary}"
            entry += ' [recorded on ' + ((r.get('recorded_device') or {}).get('name') or 'unknown origin') + ']'
            if r["source"]:
                entry += f"  ({r['source']})"
            if total_chars + len(entry) > L1_MAX_CHARS:
                lines.append("  ... (use search for more)")
                break
            lines.append(entry)
            total_chars += len(entry)

    # ── Section 3: Recent activity (any type, deduped by source) ──
    recent_all = vs.recent_ordered(limit=RECENT_MAX_ENTRIES * 3, workspace=ws)  # over-fetch to account for dedup
    if recent_all:
        lines.append("\nRecent activity:")
        total_chars = 0
        seen_sources: set[str] = set()
        count = 0
        for r in recent_all:
            if count >= RECENT_MAX_ENTRIES:
                break
            dedup_key = r["source"] or r["id"]
            if dedup_key in seen_sources:
                continue
            seen_sources.add(dedup_key)

            preview = _first_meaningful_line(r["content"], max_len=120)
            meta_parts = []
            if r["project"]:
                meta_parts.append(r["project"])
            if r["type"]:
                meta_parts.append(r["type"])
            meta_parts.append('recorded on ' + ((r.get('recorded_device') or {}).get('name') or 'unknown origin'))
            meta = " | ".join(meta_parts)

            src = ""
            if r["source"]:
                src = r["source"].rsplit("/", 1)[-1]

            if src:
                entry = f"  • {src}"
                if meta:
                    entry += f"  ({meta})"
                entry += f" — {preview}"
            else:
                entry = f"  • {preview}"
                if meta:
                    entry += f"  ({meta})"

            if total_chars + len(entry) > RECENT_MAX_CHARS:
                break
            lines.append(entry)
            total_chars += len(entry)
            count += 1

    # ── Section 4: Knowledge coverage (faceted tag stats) ──
    lang_facets = vs.facet_counts("tags.lang", limit=8, workspace=ws)
    domain_facets = vs.facet_counts("tags.domain", limit=10, workspace=ws)
    layer_facets = vs.facet_counts("tags.layer", limit=6, workspace=ws)
    type_facets = vs.facet_counts("type", limit=10, workspace=ws)

    coverage_parts = []
    if lang_facets:
        langs = ", ".join(f"{v}({c})" for v, c in lang_facets if v)
        if langs:
            coverage_parts.append(f"  Languages: {langs}")
    if domain_facets:
        domains = ", ".join(f"{v}({c})" for v, c in domain_facets if v)
        if domains:
            coverage_parts.append(f"  Domains: {domains}")
    if layer_facets:
        layers = ", ".join(f"{v}({c})" for v, c in layer_facets if v)
        if layers:
            coverage_parts.append(f"  Layers: {layers}")
    if type_facets:
        types = ", ".join(f"{v}({c})" for v, c in type_facets if v)
        if types:
            coverage_parts.append(f"  Types: {types}")

    if coverage_parts:
        lines.append("\nKnowledge coverage (searchable with filters):")
        lines.extend(coverage_parts)

    # ── Section 5: Active facts ──
    if facts:
        lines.append("\nActive facts:")
        lines.extend("  • " + fact_line(f) for f in facts)

    if not lines:
        return "Istaryo Imprint memory is empty. Use 'store' to add memories and 'istaryo index' to index projects."

    return "\n".join(lines)



def get_memory(memory_id: Annotated[str, Field(validation_alias=AliasChoices("memory_id", "id"))],
               workspace: str = "", start: int = 0, max_chars: int = 4000) -> str:
    """Read selected evidence by ID. Content defaults to 4000 characters;
    use next_start for continuation or max_chars up to 12000 for a larger read.

    Args:
        memory_id: Public ID from search/store. MCP calls also accept id as a compatibility alias.
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err
    if start < 0 or not 100 <= max_chars <= 12000:
        return 'Error: start must be nonnegative; max_chars must be 100–12000'
    import json
    data = memory_row(memory_id, workspace=ws)
    content = data.get("content", "")
    data["content"] = content[start:start + max_chars]
    data['start'] = start
    data['total_chars'] = len(content)
    data["truncated"] = start + max_chars < len(content)
    data['next_start'] = start + max_chars if data['truncated'] else None
    return json.dumps(data, ensure_ascii=False)



def read_source(source: Annotated[str, Field(min_length=1, max_length=4096)], project: str | None = None,
                start: int = 0, max_chars: int = 4000, version: str = "", verify: bool = True,
                workspace: str = "") -> str:
    """Read a complete redacted source snapshot in lossless pages, with index integrity.

    Source comes from search/get_memory. Pass its project when known. Keep the
    returned version on continuation calls. Legacy sources need refresh --force
    or learn to create a snapshot; this tool never reads a local/foreign file.
    """
    import json
    ws, error = validate_workspace(workspace)
    if error:
        return error
    if start < 0 or not 100 <= max_chars <= 12000:
        return 'Error: start must be nonnegative; max_chars must be 100–12000'
    if start and not version:
        return 'Error: version is required for source continuation'
    from . import source_snapshots
    try:
        from .project_associations import resolve
        snapshot = resolve(source, project, ws, version)
        if snapshot is None:
            return json.dumps({'error': 'No full-source snapshot is available. Learn the conversation or refresh the file with --force; legacy chunks cannot prove reconstruction.',
                               'source': source, 'snapshot_available': False})
        meta, text = snapshot['metadata'], snapshot['text']
        details = meta.get('details', {})
        overview = {key: details[key] for key in ('event_count', 'omissions', 'raw_transcript_exact', 'available_readable_events') if key in details}
        if 'parts' in details:
            overview['extracted_parts'] = len(details['parts'])
        next_start = min(len(text), start + max_chars)
        result = {'source': source, 'project': meta['project'], 'kind': meta['kind'],
                  'snapshot_available': True, 'version': meta['version'],
                  'content_hash': meta['content_hash'], 'total_chars': len(text),
                  'start': start, 'content': text[start:next_start],
                  'next_start': next_start if next_start < len(text) else None,
                  'truncated': next_start < len(text), 'details': overview,
                  'index': source_snapshots.integrity(snapshot, ws) if verify else {'checked': False}}
        if source_snapshots.MISSING in meta:
            # Not a broken index: refresh dropped the chunks of a file gone from disk (ADR 0196).
            result['missing_from_disk'] = missing_note(meta[source_snapshots.MISSING])
            if verify:
                result['index']['expected'] = 'chunks removed from search because the file is missing from disk'
        return json.dumps(result, ensure_ascii=False)
    except (ValueError, UnicodeError) as error:
        return json.dumps({'error': str(error), 'source': source})



def kg_query(subject: str = "", predicate: str = "", limit: int = 20, workspace: str = "") -> str:
    """Query temporal facts (subject → predicate → object).

    Args:
        subject: Entity (partial match)
        predicate: Relationship (partial match)
        limit: Max results
        workspace: Target workspace (optional)
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err
    facts = fact_rows(subject, predicate, limit, workspace=ws)

    if not facts:
        return "No facts found."

    return "\n".join("  " + fact_line(f) for f in facts)



def status(workspace: str = "") -> str:
    """Memory overview: total count + per-project breakdown.

    Args:
        workspace: Target workspace (optional)
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err
    display_ws = ws or config.get_active_workspace()
    stats = vs.status(workspace=ws)
    facts = kg.query(limit=1000, workspace=ws)
    active = sum(1 for f in facts if not f["ended"])

    lines = []
    if display_ws != "default":
        lines.append(f"Workspace: {display_ws}")
    lines.append(f"Memories: {stats['total_memories']}  |  Facts: {active}")
    if stats["by_project"]:
        projects = ", ".join(
            f"{p}({c})" for p, c in sorted(stats["by_project"].items(), key=lambda x: -x[1])
        )
        lines.append(f"Projects: {projects}")

    return "\n".join(lines)



def list_sources(
    project: str = "",
    lang: str = "",
    layer: str = "",
    limit: int = 50,
    workspace: str = "",
) -> str:
    """List indexed source files with chunk counts. A file gone from disk
    is listed with 0 chunks and when it went missing; read_source reads it.

    Args:
        project: Filter by project (optional)
        lang: Filter by lang (python/typescript/go) (optional)
        layer: Filter by layer (api/ui/tests/infra/config/docs) (optional)
        limit: Max sources (default 50)
        workspace: Target workspace (optional)
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err

    sources = source_rows(project, lang, layer, limit, workspace=ws)
    # Files gone from disk keep their snapshot, without chunks or tags (ADR 0196).
    gone = {} if (lang or layer) else gone_sources(project, workspace=ws)
    listed = {path for path, _ in sources}
    room = max(0, max(1, min(limit, 200)) - len(sources))
    sources = [*sources, *[(path, 0) for path in sorted(gone) if path not in listed][:room]]

    if not sources:
        return "No indexed sources found. Use 'istaryo ingest <dir>' to index a project."

    lines = [f"Indexed sources ({len(sources)} shown):"]
    lines.append("")
    for path, count in sources:
        lines.append(f"  {count:>4} chunks  {path}" + (f"  [{missing_label(gone[path][1])}]" if path in gone else ""))

    return "\n".join(lines)



def file_summary(
    source: str,
    project: str = "",
    workspace: str = "",
) -> str:
    """Overview of an indexed file: chunk count, tags, mtime, preview.

    Args:
        source: Source path as stored in KB
        project: Disambiguate by project (optional)
        workspace: Target workspace (optional)
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err

    summary = summary_row(source, project, workspace=ws)
    gone = gone_sources(project, workspace=ws).get(source)
    if summary is None and gone is not None:
        return (f"Source: {source}\nProject: {gone[0]}  |  Chunks: 0\n"
                f"Status: {missing_label(gone[1])}")
    if summary is None:
        return f"Source not found in KB: {source}\nUse list_sources to discover indexed files."

    from datetime import datetime
    tags = summary.get("tags") or {}
    mtime = summary.get("source_mtime", 0)
    mtime_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M") if mtime else "unknown"

    lines = [
        f"Source: {summary['source']}",
        f"Project: {summary.get('project', '?')}  |  Chunks: {summary['chunk_count']}  |  Modified: {mtime_str}",
    ]
    if gone is not None:
        # Chunks a paired device sent back after refresh dropped them here.
        lines.append(f"Status: {missing_label(gone[1])}")

    tag_parts = []
    if tags.get("lang"):
        tag_parts.append(f"lang={tags['lang']}")
    if tags.get("layer"):
        tag_parts.append(f"layer={tags['layer']}")
    if tags.get("kind"):
        tag_parts.append(f"kind={tags['kind']}")
    if tags.get("domain"):
        tag_parts.append(f"domains={tags['domain']}")
    if tags.get("topics"):
        tag_parts.append(f"topics={tags['topics']}")
    if tag_parts:
        lines.append(f"Tags: {', '.join(tag_parts)}")

    preview = summary.get("first_chunk_preview", "")
    if preview:
        lines.append(f"\nPreview (chunk 0):\n{preview}...")

    return "\n".join(lines)



def graph_scope(scope: str = "root", depth: int = 1, workspace: str = "", lens: str = "") -> str:
    """Navigate KB as graph by project/topic/source/chunk. Use when search
    is too narrow or for overview.

    Args:
        scope: root, project:<name>, topic:<name>, source:<path>, chunk:<id>
        depth: 1–3, higher = more nodes
        workspace: Target workspace (optional)
        lens: "topics" draws root as topics alone, linked to related topics
            and grouped around hub topics (optional)
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err
    from .cli_viz import GRAPH_LENSES, build_graph_scope

    if lens not in GRAPH_LENSES:
        return f"Error: lens must be one of {', '.join(repr(value) for value in GRAPH_LENSES)}"
    depth = max(1, min(int(depth or 1), 3))
    data = build_graph_scope(scope or "root", depth=depth, workspace=ws, lens=lens)
    nodes = data.get("nodes", [])
    edges = data.get("edges", [])

    by_kind: dict[str, list] = {"project": [], "topic": [], "source": [], "chunk": []}
    for n in nodes:
        by_kind.setdefault(n.get("kind", ""), []).append(n)

    center = data.get("center", "") or ""
    scope_str = data.get("scope", scope or "root")
    lines = [
        f"Scope: {scope_str} (depth={depth})",
        f"Nodes: {len(nodes)}  |  Edges: {len(edges)}"
        + (f"  |  Center: {center}" if center else ""),
    ]

    # Adjacency index (weight-sorted) for short edge hints
    adj: dict[str, list[tuple[str, int, str]]] = {}
    for e in edges:
        adj.setdefault(e["source"], []).append((e["target"], e["weight"], e["kind"]))
        adj.setdefault(e["target"], []).append((e["source"], e["weight"], e["kind"]))
    for k in adj:
        adj[k].sort(key=lambda t: -t[1])

    def _peers(node_id: str, limit: int = 3) -> str:
        peers = adj.get(node_id, [])[:limit]
        return ", ".join(p.split(":", 1)[-1] for p, _, _ in peers) if peers else ""

    for kind_label, items in [
        ("Projects", by_kind.get("project", [])),
        ("Topics", by_kind.get("topic", [])),
        ("Sources", by_kind.get("source", [])),
        ("Chunks", by_kind.get("chunk", [])),
    ]:
        if not items:
            continue
        shown = items[:20]
        lines.append(f"\n{kind_label} ({len(shown)} of {len(items)}):")
        for n in shown:
            link = _peers(n["id"])
            suffix = f"  → {link}" if link else ""
            hub = "  [hub]" if n.get("hub") else ""
            lines.append(f"  [{n['id']}] {n['label']}  ({n.get('count', 0)}){hub}{suffix}")
        if len(items) > len(shown):
            lines.append(f"  … +{len(items) - len(shown)} more (increase depth to see them)")

    # Follow-up hint — always present so the model keeps exploring
    suggestions: list[str] = []
    if scope_str == "root" or scope_str.startswith("root"):
        sample_proj = by_kind.get("project", [])
        sample_topic = [n for n in by_kind.get("topic", []) if n.get("hub")] or by_kind.get("topic", [])
        if sample_proj:
            suggestions.append(f'graph_scope("project:{sample_proj[0]["label"]}")')
        if sample_topic:
            suggestions.append(f'graph_scope("topic:{sample_topic[0]["label"]}")')
        if not lens:
            suggestions.append('graph_scope("root", lens="topics")')
    elif scope_str.startswith("project:"):
        for t in by_kind.get("topic", [])[:2]:
            suggestions.append(f'graph_scope("topic:{t["label"]}")')
        for s in by_kind.get("source", [])[:1]:
            full = s.get("fullPath") or s["label"]
            suggestions.append(f'graph_scope("source:{full}")')
    elif scope_str.startswith("topic:"):
        for p in by_kind.get("project", [])[:2]:
            suggestions.append(f'graph_scope("project:{p["label"]}")')
        for s in by_kind.get("source", [])[:1]:
            full = s.get("fullPath") or s["label"]
            suggestions.append(f'graph_scope("source:{full}")')
    elif scope_str.startswith("source:"):
        for c in by_kind.get("chunk", [])[:1]:
            mid = c["id"].split(":", 1)[-1]
            suggestions.append(f'graph_scope("chunk:{mid}")')
            suggestions.append(f"file_chunks(source=\"{scope_str.split(':', 1)[-1]}\", start=0, end=5)")
    elif scope_str.startswith("chunk:"):
        mid = scope_str.split(":", 1)[-1]
        suggestions.append(f'neighbors(id="{mid}", k=10)')
        suggestions.append(f'get_memory(memory_id="{mid}")')

    if suggestions:
        lines.append("\nNext steps: " + "  |  ".join(suggestions))
    lines.append(
        "Don't stop here — iterate. Every node id is callable as a new scope."
    )
    return "\n".join(lines)



def neighbors(id: str, k: int = 10, workspace: str = "") -> str:
    """KNN semantic neighbors of a memory. Use after search for cross-project kin.

    Args:
        id: Memory id from search/graph_scope
        k: Max neighbors (default 10)
        workspace: Target workspace (optional)
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err
    mid = _memory_id(id)
    nbs = neighbor_rows(id, k, workspace=ws)
    if not nbs:
        return f"No neighbors for {mid}. Try `get_memory` to confirm the id exists."

    lines = [f"Neighbors of {mid} (top {len(nbs)}):"]
    for n in nbs:
        meta = []
        if n.get("project"):
            meta.append(n["project"])
        if n.get("type"):
            meta.append(n["type"])
        if n.get("source"):
            meta.append(n["source"])
        meta_str = " | ".join(meta)
        lines.append(
            f"[{n.get('similarity', 0):.3f}] {n.get('id', '')}  {meta_str}"
        )
        content = (n.get("content") or "").strip().splitlines()
        preview = next((ln.strip() for ln in content if ln.strip()), "")
        if preview:
            lines.append(f"  {preview[:200]}")
    lines.append(
        "\nNext: `graph_scope(\"chunk:<id>\")` to see the cluster, "
        "or `search(query, offset=N)` to keep paginating."
    )
    return "\n".join(lines)



def file_chunks(
    source: str,
    start: int = 0,
    end: int = -1,
    project: str = "",
    workspace: str = "",
) -> str:
    """Retrieve indexed chunks of a file by index range. Run file_summary first for count.

    Args:
        source: Source path as stored in KB
        start: First chunk index (0-based, inclusive)
        end: Last chunk index (inclusive, -1 = rest)
        project: Filter by project (optional)
        workspace: Target workspace (optional)
    """
    ws, err = validate_workspace(workspace)
    if err:
        return err

    try:
        chunks = chunk_rows(source, start, end, project, workspace=ws)
    except ValueError as error:
        return f"Error: {error}"

    if not chunks:
        return f"No chunks found for: {source}\nUse list_sources to discover indexed files."

    first_idx = chunks[0]["chunk_index"]
    last_idx = chunks[-1]["chunk_index"]
    lines = [f"[{source}] — chunks {first_idx}-{last_idx} ({len(chunks)} total)"]
    origin = chunks[0].get('recorded_device') or {}
    lines.append('Recorded on: ' + (origin.get('name') or 'unknown origin'))
    if maker := write_origin.taken_by(chunks[0]):
        lines.append('Taken by: ' + maker['taken_by'])
    path_info = chunks[0].get('path_context') or {}
    if path_info.get('original_source_path'):
        lines.append('Original path (reference): ' + str(path_info['original_source_path'])[:1024])
        lines.append('Path status: ' + path_info.get('path_status', 'unknown'))
    if path_info.get('local_source_path'):
        lines.append('Local path (verify): ' + str(path_info['local_source_path'])[:1024])
    lines.append("")

    used = 0
    for c in chunks:
        if used and used + len(c["content"]) > 12000:
            lines.append(f"Output bounded. Continue with file_chunks(source={source!r}, start={c['chunk_index']}).")
            break
        lines.append(f"--- chunk {c['chunk_index']} ---")
        lines.append(c["content"][:12000])
        if len(c["content"]) > 12000 and c.get("id"):
            # A long conversation tool event is one chunk (ADR 0162).
            from .mcp_output import expand_hint
            lines.append(expand_hint(c["id"], 0, 12000, len(c["content"])))
        used += len(c["content"])
        lines.append("")

    return "\n".join(lines)



def skills(
    action: Literal["list", "get"] = "list",
    name: str = "",
    kind: Literal["skill", "persona", ""] = "",
    path: str = "",
    start: Annotated[int, Field(ge=0)] = 0,
) -> str:
    """The user's skills and personas, kept in Istaryo on every device. A
    skill is instructions for a kind of task (a SKILL.md and optional
    files); a persona is a role to hand work to or take on. When one's
    description fits your task, get it and follow it.

    Args:
        action: "list" (names and descriptions) or "get" (one item's file)
        name: The item to get
        kind: "skill" or "persona", when one of each has the name
        path: For get, another of a skill's files (default its SKILL.md)
        start: For get, the character to continue from (next_start)
    """
    from . import skills_tool
    if action == "get":
        return skills_tool.read(name, kind, path, start)
    return skills_tool.listing(kind)
