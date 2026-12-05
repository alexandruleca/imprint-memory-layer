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


def memory_meta(result: dict, label: str) -> list[str]:
    """Provenance fields of one memory: label, project/type/source, write origin,
    date, hash, device and path (ADR 0372)."""
    from . import origin as write_origin
    device = result.get('recorded_device') or {}
    path = result.get('path_context') or {}
    meta = [label]
    for key in ('project', 'type', 'source'):
        if result.get(key):
            meta.append(f'{key}:{str(result[key])[:256]}')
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


# A page shows each stretch of text once (audit A4): a result whose excerpt
# is mostly on the page already becomes an "also:" entry under the block
# that shows it, and still counts toward the continuation.
FOLD_WINDOW_SHARE = 0.5   # same source: share of its window a shown one covers
FOLD_TEXT_SHARE = 0.8     # any source: share of its word 5-shingles a shown excerpt holds


def _shingles(text: str) -> frozenset:
    words = re.findall(r'\w+', text.casefold())
    return frozenset(tuple(words[i:i + 5]) for i in range(max(1, len(words) - 4))) if words else frozenset()


class Shown:
    """The excerpts a page shows, to tell whether another one adds anything."""

    def __init__(self):
        self._excerpts = []

    @staticmethod
    def _window(result: dict, start: int, length: int):
        """Where an excerpt sits in its source, when its chunk records that."""
        begin = result.get('source_start')
        if not isinstance(begin, int) or isinstance(begin, bool):
            return None
        prefix = len(result.get('source_prefix') or '')
        return ((result.get('project', ''), result.get('source', '')),
                begin + max(0, start - prefix), begin + max(0, start + length - prefix))

    def holding(self, result: dict, text: str, start: int) -> int | None:
        """The index of the shown excerpt that already holds most of this one."""
        window, words = self._window(result, start, len(text)), _shingles(text)
        for index, (other, other_words) in enumerate(self._excerpts):
            if window and other and window[0] == other[0] and window[2] > window[1]:
                covered = min(window[2], other[2]) - max(window[1], other[1])
                if covered >= FOLD_WINDOW_SHARE * (window[2] - window[1]):
                    return index
            if words and len(words & other_words) >= FOLD_TEXT_SHARE * len(words):
                return index
        return None

    def add(self, result: dict, text: str, start: int) -> None:
        self._excerpts.append((self._window(result, start, len(text)), _shingles(text)))


def also_line(folded: list[tuple[str, dict]]) -> str:
    """The results a block stands for besides its own: label, id and source."""
    return 'also: ' + ', '.join(f"{label}id:{row.get('id', '')} {str(row.get('source', ''))[:80]}".rstrip()
                                for label, row in folded)


def _also_cost(folded: list) -> int:
    return len(also_line(folded)) + 1 if folded else 0


def compact_search(results, query, workspace, offset, limit, max_chars, threshold, lexical_min=0.0, notes=(),
                   per_source=0):
    """Emit whole result blocks and a continuation that never skips hidden hits.
    A result below ``threshold`` and ``lexical_min`` is skipped (retrieval.relevant).
    ``notes`` are search's own (a semantic channel that was unavailable), one
    line each under the header.
    With ``per_source``, a result whose source already has that many blocks
    goes on the ``also:`` line of that source's last block and takes none of
    the page's ``limit`` places: the page reads on down ``results``, which the
    caller fetched past ``limit`` (``page_rows``)."""
    header = f'Workspace: {workspace}. Search evidence; verify live sources before edits.\n'
    header += ''.join(note + '\n' for note in notes)
    blocks = []   # [block, the results folded into it]
    shown = Shown()
    used, advanced, places = len(header), 0, 0
    last_block: dict[tuple, int] = {}   # source → index of its last block
    counts: dict[tuple, int] = {}
    more = len(results) >= limit
    for index, result in enumerate(results):
        if places >= limit:
            more = True
            break
        if not relevant(result, threshold, lexical_min):
            advanced, places = index + 1, places + 1
            continue
        rid = result.get('id', '')
        origin = result.get('recorded_device') or {}
        path = result.get('path_context') or {}
        meta = memory_meta(result, f"[{offset + index + 1}] id:{rid} {match_label(result)}")
        content = result.get('content', '')
        key = (result.get('project', ''), result.get('source', ''))
        capped = bool(per_source) and counts.get(key, 0) >= per_source
        same = last_block[key] if capped else (
            shown.holding(result, *excerpt(content, query, 300)[:2]) if blocks else None)
        if same is not None:
            folded = blocks[same][1]
            growth = _also_cost(folded + [(f'[{offset + index + 1}] ', result)]) - _also_cost(folded)
            if used + growth > max_chars - 160:
                more = True
                break
            folded.append((f'[{offset + index + 1}] ', result))
            used += growth
            advanced, places = index + 1, places + (0 if capped else 1)
            continue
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
        blocks.append((block, []))
        shown.add(result, text, start)
        last_block[key], counts[key] = len(blocks) - 1, counts.get(key, 0) + 1
        used += len(block)
        advanced, places = index + 1, places + 1
    if not blocks:
        # Nothing on this page passed the relevance rule. Results further down
        # rank lower, by less similarity and no lexical rank, so no next page is
        # offered (ADR 0364).
        return header + 'No relevant matches. Read the relevant files directly if needed.'
    footer = f'More results may exist: offset={offset + advanced}; use filters or get_memory for selected evidence.' if more else ''
    return header + ''.join(block[:-1] + also_line(folded) + '\n\n' if folded else block
                            for block, folded in blocks) + footer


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
