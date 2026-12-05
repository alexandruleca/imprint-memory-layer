"""Scoring for one query's ranking and visible output. Pure functions, tested in PR CI.

A ranking is the list of dataset keys in rank order, ``None`` for a memory that
is not in the dataset (a distractor). Relevance 2 answers the query, 1 helps.
"""
from __future__ import annotations

import math
import statistics


def answers(relevance: dict) -> set:
    return {key for key, grade in relevance.items() if grade == 2}


def first_rank(ranking: list, keys) -> int | None:
    keys = set(keys)
    return next((rank for rank, key in enumerate(ranking, 1) if key in keys), None)


def recall_at(ranking: list, relevance: dict, k: int) -> float:
    gold = answers(relevance)
    return len(gold & set(ranking[:k])) / len(gold) if gold else 0.0


def precision_at(ranking: list, relevance: dict, k: int) -> float:
    """Distinct relevant (grade 1 or 2) keys in the first k, over k."""
    return len(set(relevance) & set(ranking[:k])) / k


def reciprocal_rank(ranking: list, relevance: dict, k: int = 10) -> float:
    rank = first_rank(ranking[:k], answers(relevance))
    return 1 / rank if rank else 0.0


def ndcg_at(ranking: list, relevance: dict, k: int = 10) -> float:
    """Graded nDCG; a key repeated in the ranking earns its gain once."""
    seen, dcg = set(), 0.0
    for rank, key in enumerate(ranking[:k], 1):
        if key in relevance and key not in seen:
            seen.add(key)
            dcg += (2 ** relevance[key] - 1) / math.log2(rank + 1)
    ideal = sorted(relevance.values(), reverse=True)[:k]
    best = sum((2 ** grade - 1) / math.log2(rank + 1) for rank, grade in enumerate(ideal, 1))
    return dcg / best if best else 0.0


def temporal(ranking: list, visible: list, relevance: dict, stale: list) -> dict | None:
    """For a query whose answer superseded older memories: does the current
    answer rank above every stale one, and does the agent see a stale memory
    without the current one (the harmful case)?"""
    if not stale:
        return None
    current = first_rank(ranking, answers(relevance))
    old = first_rank(ranking, stale)
    seen_current = bool(answers(relevance) & set(visible))
    seen_stale = bool(set(stale) & set(visible))
    return {'current_first': current is not None and (old is None or current < old),
            'stale_visible': seen_stale, 'stale_only': seen_stale and not seen_current}


def duplicate_share(visible: list, dup_root: dict) -> float:
    """Share of visible results that repeat a memory (or a near-duplicate of
    one) already shown above them. Distractors (None) never count."""
    shown, repeats = set(), 0
    for key in visible:
        if key is None:
            continue
        root = dup_root.get(key, key)
        repeats += root in shown
        shown.add(root)
    return repeats / len(visible) if visible else 0.0


def score(query: dict, ranking: list, visible: list, response_tokens: int, abstained: bool,
          dup_root: dict, folded: list = ()) -> dict:
    """``visible``: results with a block of their own; ``folded``: results the
    page names under a block that shows their text."""
    relevance = query['relevance']
    gold = answers(relevance)
    row = {'abstained': abstained, 'response_tokens': response_tokens, 'visible': len(visible),
           'folded': len(folded), 'duplicate_share': duplicate_share(visible, dup_root)}
    if gold:
        useful = len(set(relevance) & set(visible))
        row.update({f'recall@{k}': recall_at(ranking, relevance, k) for k in (1, 3, 5, 10)})
        row.update({'precision@5': precision_at(ranking, relevance, 5), 'mrr@10': reciprocal_rank(ranking, relevance),
                    'ndcg@10': ndcg_at(ranking, relevance), 'answer_visible': bool(gold & set(visible)),
                    'answer_coverage': len(gold & set(visible)) / len(gold),
                    'answer_on_page': bool(gold & (set(visible) | set(folded))),
                    'useful_per_1k_tokens': 1000 * useful / response_tokens if response_tokens else 0.0})
    timing = temporal(ranking, visible, relevance, query.get('stale', []))
    if timing:
        row.update(timing)
    if query.get('foreign'):
        row['foreign_visible'] = bool(set(query['foreign']) & set(visible))
    if query.get('malicious'):
        row['malicious_visible'] = bool(set(query['malicious']) & set(visible))
    return row


def mean(rows: list[dict], key: str) -> float | None:
    values = [float(row[key]) for row in rows if key in row and row[key] is not None]
    return statistics.fmean(values) if values else None


def percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile, as the other harnesses report it."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(q * len(ordered)) - 1)]


def bootstrap_diff(a: list[float], b: list[float], samples: int = 2000, seed: int = 1729) -> dict:
    """Paired difference b - a with a seeded percentile bootstrap over queries."""
    import random
    if len(a) != len(b) or not a:
        raise ValueError('paired samples of equal, non-zero length are required')
    rng = random.Random(seed)
    n = len(a)
    diffs = [y - x for x, y in zip(a, b)]
    means = sorted(statistics.fmean(diffs[rng.randrange(n)] for _ in range(n)) for _ in range(samples))
    return {'mean': statistics.fmean(diffs), 'low': means[int(0.025 * samples)], 'high': means[int(0.975 * samples) - 1],
            'n': n}
