"""Lexical rank floor for hybrid fusion: selection on the dev split, report on test.

    python -m evals.memory.fusion RUN_DIR

A run made with ``--fusion-floors`` holds, beside ``hybrid``, modes
``hybrid-l<x>`` in which a candidate takes a lexical rank only when its lexical
score is above x (``retrieval.LEXICAL_RANK_MIN``; Imprint ranks any score
above 0). The rule, registered in docs/evaluation/log.md before the scaled
runs: on the dev split, keep the floors whose answer visibility in the
default view is at least hybrid's at every corpus size; pick the one with the
highest mean nDCG@10 over every size, if it beats hybrid; ties go to the lower
floor. On the test split, adopt it only if the paired nDCG@10 difference over
every size has a 95% bootstrap interval above zero and it loses at most one
answerable query's answer at any size.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from evals.memory import metrics  # noqa: E402
from evals.memory.harness import FLOOR_PREFIX  # noqa: E402


def table(rows: list) -> dict:
    """{(mode, split, size): {query: row}} for answerable queries in the default view."""
    out = defaultdict(dict)
    for row in rows:
        if row['view'] == 'default' and 'ndcg@10' in row and (row['mode'] == 'hybrid' or row['mode'].startswith(FLOOR_PREFIX)):
            out[(row['mode'], row['split'], row['size'])][row['query']] = row
    return out


def floors(cells: dict) -> list[str]:
    return sorted({mode for mode, _, _ in cells if mode != 'hybrid'}, key=lambda m: float(m[len(FLOOR_PREFIX):]))


def visible(cell: dict) -> int:
    return sum(bool(row['answer_visible']) for row in cell.values())


def pooled(cells: dict, mode: str, split: str) -> dict:
    """{(size, query): nDCG@10} over every size."""
    return {(size, q): row['ndcg@10'] for (m, s, size), cell in cells.items() if m == mode and s == split
            for q, row in cell.items()}


def select(rows: list) -> dict:
    cells = table(rows)
    sizes = sorted({size for _, _, size in cells})
    base = pooled(cells, 'hybrid', 'dev')
    best = None
    for mode in floors(cells):
        if any(visible(cells[(mode, 'dev', size)]) < visible(cells[('hybrid', 'dev', size)]) for size in sizes):
            continue
        scores = pooled(cells, mode, 'dev')
        gain = statistics.fmean(scores[k] for k in base) - statistics.fmean(base.values())
        if gain > 0 and (best is None or gain > best[1]):
            best = (mode, gain)
    return {'floor': best[0] if best else None, 'dev_ndcg_gain': best[1] if best else 0.0, 'sizes': sizes}


def confirm(rows: list, mode: str) -> dict:
    cells = table(rows)
    sizes = sorted({size for _, _, size in cells})
    base, chosen = pooled(cells, 'hybrid', 'test'), pooled(cells, mode, 'test')
    keys = sorted(base)
    diff = metrics.bootstrap_diff([base[k] for k in keys], [chosen[k] for k in keys])
    lost = {size: sorted(q for q, row in cells[('hybrid', 'test', size)].items()
                         if row['answer_visible'] and not cells[(mode, 'test', size)][q]['answer_visible'])
            for size in sizes}
    gained = {size: sorted(q for q, row in cells[(mode, 'test', size)].items()
                           if row['answer_visible'] and not cells[('hybrid', 'test', size)][q]['answer_visible'])
              for size in sizes}
    adopt = diff['low'] > 0 and all(len(v) <= 1 for v in lost.values())
    return {'mode': mode, 'test_ndcg_diff': diff, 'answers_lost': lost, 'answers_gained': gained, 'adopt': adopt}


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('run_dir', type=Path)
    args = parser.parse_args(argv)
    rows = [json.loads(line) for line in open(args.run_dir / 'results.jsonl')]
    chosen = select(rows)
    result = {'selection': chosen, 'confirmation': confirm(rows, chosen['floor']) if chosen['floor'] else None}
    (args.run_dir / 'fusion.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
