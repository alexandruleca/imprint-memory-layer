"""Bounded lexical/semantic rank fusion, shared by MCP and dashboard search."""
from __future__ import annotations

import math
import re
from collections import Counter

STOP_WORDS = set('a an and are as at be by can do does for from how i in is it of on or should that the this to use was we what when where which with you'.split())
CANDIDATE_LIMIT = 256
# A candidate takes a place in the lexical ranking only above this score.
# 0 ranks any overlap, even one query term among several (docs/evaluation/memory-lifecycle.md).
LEXICAL_RANK_MIN = 0.0


def query_terms(query: str) -> list[str]:
    words = re.findall(r'[\w]+', query.casefold())
    return list(dict.fromkeys(word for word in words if len(word) >= 2 and word not in STOP_WORDS))[:12]


def verbatim(query: str, payload: dict) -> bool:
    """Whether the whole query appears in the content or source, ignoring
    case and runs of whitespace."""
    phrase = ' '.join(query.split()).casefold()
    return bool(phrase) and any(phrase in ' '.join(str(payload.get(key, '')).split()).casefold()
                                for key in ('content', 'source'))


def lexical_score(query: str, payload: dict) -> float:
    return _lexical(query, query_terms(query), payload)[0]


def _lexical(query: str, terms: list[str], payload: dict) -> tuple[float, bool]:
    """A row's lexical score and whether it holds the whole query verbatim."""
    phrase = verbatim(query, payload)
    if not terms:
        return 0.0, phrase
    raw = str(payload.get('content', ''))
    source = str(payload.get('source', '')).casefold()
    words = Counter(re.findall(r'[\w]+', raw.casefold()))
    # A data file kept whole counts the words of its digest; its data still
    # matches exact identifiers and verbatim phrases (ADR 0195).
    from .data_files import split
    parts = split(raw)
    described = Counter(re.findall(r'[\w]+', parts[0].casefold())) if parts else words
    coverage = sum(1 for term in terms if described[term] or term in source) / len(terms)
    tf = sum(math.log1p(described[term]) for term in terms)
    # Exact identifiers/path fragments deserve more weight than a common word.
    exact = sum(2 for term in terms if ('_' in term or any(c.isdigit() for c in term)) and (words[term] or term in source))
    return coverage + tf / max(1, math.log2(len(described) + 2)) + exact + (2 if phrase else 0), phrase


def fuse(query: str, semantic: list[dict], lexical: list[dict]) -> list[dict]:
    candidates = {row['id']: dict(row) for row in [*lexical, *semantic]}
    terms = query_terms(query)
    # Each candidate is scored once: at 100k memories a search fuses about 500
    # candidates, and scoring them in every pass took most of its time.
    features = {mid: _lexical(query, terms, row) for mid, row in candidates.items()}
    semantic_rank = {row['id']: rank for rank, row in enumerate(semantic, 1)}
    lexical_order = sorted(candidates.values(), key=lambda row: (-features[row['id']][0], row['id']))
    lexical_rank = {row['id']: rank for rank, row in enumerate(lexical_order, 1) if features[row['id']][0] > LEXICAL_RANK_MIN}
    # A query of several terms found verbatim (a title, a quoted phrase) ranks
    # in a list of its own, so rows that are merely in both other lists do not
    # bury it (ADR 0172). A single term is the lexical list already.
    phrase_rank = {}
    if len(terms) > 1:
        phrase_rank = {row['id']: rank for rank, row in
                       enumerate((row for row in lexical_order if features[row['id']][1]), 1)}
    for mid, row in candidates.items():
        ranks = [rank[mid] for rank in (semantic_rank, lexical_rank, phrase_rank) if mid in rank]
        row['retrieval_score'] = sum(1 / (60 + rank) for rank in ranks)
        row['match_type'] = 'hybrid' if mid in semantic_rank and mid in lexical_rank else ('lexical' if mid in lexical_rank else 'semantic')
        row['lexical_score'] = round(features[mid][0], 4)
    return sorted(candidates.values(), key=lambda row: (-row['retrieval_score'], -row['lexical_score'], -row.get('similarity', 0), row['id']))
