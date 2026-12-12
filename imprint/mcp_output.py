"""Deterministic evidence excerpts; character budgets are not token estimates."""
import json
import math
import re
from datetime import datetime, timezone

from .retrieval import relevant

# Path statuses whose original path helps no one here: another device's file
# this device cannot map, or one outside the roots the session may read.
# get_memory still shows the path.
_PATH_UNHELPFUL = frozenset({'outside-workspace-roots', 'foreign-unmapped'})


def excerpt(content: str, query: str, width: int) -> tuple[str, int, bool]:
    if len(content) <= width:
        return content, 0, False
    terms = sorted(set(re.findall(r'[\w.-]{2,}', query.lower())), key=lambda term: (-len(term), term))[:32]
    matches = list(re.finditer('|'.join(re.escape(term) for term in terms), content, re.IGNORECASE))[:256] if terms else []
    candidates = {0} | {min(max(0, match.start() - width // 3), len(content) - width) for match in matches}

    def score(start):
        window = [m.group().lower() for m in matches if start <= m.start() < start + width]
        return len(set(window)), len(window), -start

    start = max(candidates, key=score)
    return content[start:start + width], start, True


def recorded_date(result: dict) -> str:
    """The UTC day a memory was first recorded (``recorded_at``, else when it
    was stored here), so that an older decision reads as older; '' when unknown."""
    for key in ('recorded_at', 'timestamp'):
        value = result.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
            try:
                return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%d')
            except (OverflowError, OSError, ValueError):
                return ''
    return ''


def memory_meta(result: dict, label: str, workspace: str | None = None) -> list[str]:
    """Provenance fields of one memory: label, project/type/source, the
    Artifact an ``artifact/<id>`` source is with its link in ``workspace``
    (ADR 0406), write origin, date, hash, device and path (ADR 0372)."""
    from . import origin as write_origin
    device = result.get('recorded_device') or {}
    path = result.get('path_context') or {}
    meta = [label]
    for key in ('project', 'type', 'source'):
        if result.get(key):
            meta.append(f'{key}:{str(result[key])[:256]}')
    if str(result.get('source') or '').startswith('artifact/'):
        from .artifacts.search import hit_label
        meta.append(hit_label(result['source'], workspace))
    meta.append(write_origin.label(result))
    if day := recorded_date(result):
        meta.append('recorded ' + day)
    if result.get('source_hash'):
        meta.append('sha256:' + result['source_hash'][:12])
    meta.append('recorded on: ' + str(device.get('name') or 'unknown origin')[:128]
                + (f" [{device['id']}]" if device.get('id') else ''))
    if (path.get('original_source_path') and not str(result.get('source', '')).startswith('conversation/')
            and path.get('path_status') not in _PATH_UNHELPFUL):
        meta.append('original path (reference): ' + str(path['original_source_path'])[:256])
        meta.append('path status: ' + path.get('path_status', 'unknown'))
    if path.get('local_source_path'):
        meta.append('local path (verify): ' + str(path['local_source_path'])[:256])
    return meta


def fact_line(fact: dict) -> str:
    """One fact, led by its id: fact:<id> is what kg_edit op="end" (and the
    chat's kg_invalidate) takes. kg_query, wake_up and recall print it."""
    line = (f"fact:{fact['id']} {str(fact['subject'])[:256]} → {str(fact['predicate'])[:256]}"
            f" → {str(fact['object'])[:512]}" + (" [ENDED]" if fact.get("ended") else ""))
    if fact.get("source"):
        line += f" | source:{str(fact['source'])[:256]}"
    origin = fact.get("recorded_device") or {}
    return line + " | recorded on: " + str(origin.get("name") or "unknown origin")[:128]


def expand_hint(memory_id: str, start: int, end: int, total: int) -> str:
    return (f'[excerpt chars {start}:{end} of {total}; expand with '
            f'get_memory(memory_id={json.dumps(memory_id, ensure_ascii=False)})]')


def match_label(result: dict) -> str:
    """How a result matched. A row only the exact-term channel found was not
    scored by meaning: it shows no similarity rather than 0.000."""
    match = result.get('match_type')
    if match == 'lexical':
        return 'match:lexical'
    return f"sim:{result['similarity']:.3f}" + (f' match:{match}' if match else '')


def compact_search(results, query, workspace, offset, limit, max_chars, threshold, lexical_min=0.0, notes=()):
    """Emit whole result blocks and a continuation that never skips hidden hits.
    A result below ``threshold`` and ``lexical_min`` is skipped (retrieval.relevant).
    ``notes`` are search's own (a semantic channel that was unavailable), one
    line each under the header."""
    header = f'Workspace: {workspace}. Search evidence; verify live sources before edits.\n'
    header += ''.join(note + '\n' for note in notes)
    blocks = []
    used, advanced = len(header), 0
    more = len(results) >= limit
    for index, result in enumerate(results):
        if not relevant(result, threshold, lexical_min):
            advanced = index + 1
            continue
        rid = result.get('id', '')
        origin = result.get('recorded_device') or {}
        path = result.get('path_context') or {}
        meta = memory_meta(result, f"[{offset + index + 1}] id:{rid} {match_label(result)}", workspace)
        content = result.get('content', '')
        width = min(900 if not blocks else 300, max_chars - used - len(' | '.join(meta)) - 300)
        if width < 100:
            if blocks:
                more = True
                break
            meta = [f'[{offset + index + 1}] id:{rid}',
                    'source (reference):' + str(result.get('source', ''))[:120],
                    'recorded on: ' + str(origin.get('name') or 'unknown origin')[:64],
                    'path status:' + str(path.get('path_status', 'unknown'))[:64]]
            if path.get('local_source_path'):
                meta.append('local path (verify):' + str(path['local_source_path'])[:120])
            width = 100
        text, start, truncated = excerpt(content, query, width)
        block = ' | '.join(meta) + '\n' + text
        if truncated:
            block += '\n' + expand_hint(rid, start, start + len(text), len(content))
        block += '\n\n'
        if used + len(block) > max_chars - 160:
            more = True
            break
        blocks.append(block)
        used += len(block)
        advanced = index + 1
    if not blocks:
        # Nothing on this page passed the relevance rule. Results further down
        # rank lower, by less similarity and no lexical rank, so no next page is
        # offered (ADR 0364).
        return header + 'No relevant matches. Read the relevant files directly if needed.'
    footer = f'More results may exist: offset={offset + advanced}; use filters or get_memory for selected evidence.' if more else ''
    return header + ''.join(blocks) + footer


def _day(epoch: float) -> str:
    from datetime import datetime
    return datetime.fromtimestamp(epoch).strftime('%Y-%m-%d')


def missing_note(since: float) -> dict:
    """read_source's account of a source whose file is gone from this device's
    disk: refresh removed its chunks from search and kept its snapshot (ADR 0196)."""
    return {'since': _day(since),
            'note': 'The file was gone from its folder at an ingest or refresh on this device, so search no '
                    'longer finds it; this snapshot is kept (ingest.keep_missing_days). '
                    '`imprint restore <dir>` writes it back.'}


def missing_label(since: float) -> str:
    """The same account in one line, for list_sources and file_summary."""
    return (f'missing from disk since {_day(since)}: snapshot kept, read_source reads it, '
            '`imprint restore` writes it back')
