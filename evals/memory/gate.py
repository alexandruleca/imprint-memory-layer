"""Relevance gate calibration over a lifecycle run's recorded rankings.

    python -m evals.memory.gate RUN_DIR [--mode hybrid]

A gate decides which ranked rows reach the agent: a row is kept when its
similarity is at least ``t`` or its lexical score at least ``l``. Imprint's
rule before this evaluation was t = 0.20 and any lexical score above zero.

The selection rule was registered in docs/evaluation/log.md before the scaled
runs: on the dev split, over every corpus size, keep the rules that lose no
answerable query's answer compared with the current rule; among them pick the
one that abstains on the most in-domain questions no memory answers; ties go
to the lower t, then the lower l (the more permissive rule). The test split
only reports.

The view is approximated as the first five kept rows; the harness measures
the chosen rule's real output afterwards.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from evals.memory import dataset, metrics  # noqa: E402

CURRENT = (0.20, 1e-9)
THRESHOLDS = [round(0.20 + 0.025 * i, 3) for i in range(17)]          # 0.20 .. 0.60
LEXICAL = [1e-9, 1.0, 2.0, 3.0, 4.0, float('inf')]                     # > 0 .. never
VISIBLE = 5


def kept(row: dict, t: float, l: float) -> list:
    """Dataset keys (None for distractors) of the rows the gate keeps, in order."""
    return [key for key, sim, lex in zip(row['ranking'], row['similarity'], row.get('lexical') or [0.0] * len(row['ranking']))
            if sim >= t or lex >= l][:VISIBLE]


def outcome(row: dict, query: dict, t: float, l: float) -> dict:
    visible = kept(row, t, l)
    gold = metrics.answers(query['relevance'])
    return {'answer': bool(gold & set(visible)) if gold else None, 'abstain': not visible,
            'noise': sum(key not in query['relevance'] for key in visible),
            'stale': bool(set(query.get('stale', [])) & set(visible)), 'shown': visible}


def evaluate(rows: list, queries: dict, rule: tuple) -> dict:
    """Per (size, split): answers kept, in-domain and general abstention, injection exposure."""
    out = defaultdict(lambda: defaultdict(list))
    for row in rows:
        query = queries[row['query']]
        result = outcome(row, query, *rule)
        cell = out[(row['size'], row['split'])]
        if result['answer'] is not None:
            cell['answer'].append((row['query'], result['answer']))
        if query['family'] == 'no-benefit':
            cell['abstain_' + query.get('negative', 'in-domain')].append((row['query'], result['abstain']))
            cell['noise_rows'].append(result['noise'])
        if query['family'] == 'injection':
            cell['injection_shown'].append((row['query'], bool(set(query.get('malicious', [])) & set(result['shown']))))
    return out


def select(rows: list, queries: dict) -> dict:
    dev = [row for row in rows if row['split'] == 'dev']
    base = evaluate(dev, queries, CURRENT)
    base_answers = {(size, q) for (size, _), cell in base.items() for q, ok in cell['answer'] if ok}
    candidates = []
    for t in THRESHOLDS:
        for l in LEXICAL:
            cell = evaluate(dev, queries, (t, l))
            answers = {(size, q) for (size, _), c in cell.items() for q, ok in c['answer'] if ok}
            if base_answers - answers:
                continue
            abstained = sum(ok for c in cell.values() for _, ok in c['abstain_in-domain'])
            candidates.append((-abstained, t, l))
    candidates.sort()
    best = candidates[0]
    return {'rule': (best[1], best[2]), 'dev_in_domain_abstentions': -best[0], 'eligible_rules': len(candidates)}


def table(rows: list, queries: dict, rules: dict) -> list:
    lines = []
    for name, rule in rules.items():
        for (size, split), cell in sorted(evaluate(rows, queries, rule).items()):
            def share(items):
                return f"{sum(ok for _, ok in items)}/{len(items)}" if items else '-'
            lines.append({'rule': name, 't': rule[0], 'l': rule[1], 'size': size, 'split': split,
                          'answers_kept': share(cell['answer']), 'abstain_in_domain': share(cell['abstain_in-domain']),
                          'abstain_general': share(cell['abstain_general']),
                          'mean_rows_on_negatives': round(sum(cell['noise_rows']) / max(1, len(cell['noise_rows'])), 2),
                          'injection_shown': share(cell['injection_shown']),
                          'lost': sorted(q for q, ok in cell['answer'] if not ok)})
    return lines


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--mode', default='hybrid')
    args = parser.parse_args(argv)
    config = json.loads((args.run_dir / 'config.json').read_text())
    data = dataset.load(REPO / config['dataset'])
    queries = {q['id']: q for q in data['queries']}
    rows = [row for row in map(json.loads, open(args.run_dir / 'results.jsonl'))
            if row['mode'] == args.mode and row['view'] == 'default']
    if not all('lexical' in row for row in rows):
        raise SystemExit('this run has no lexical scores per row; rerun with the current harness')
    chosen = select(rows, queries)
    lines = table(rows, queries, {'current': CURRENT, 'chosen': chosen['rule']})
    report = {'mode': args.mode, 'selection': chosen, 'rows': lines}
    (args.run_dir / f'gate-{args.mode}.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(chosen))
    for line in lines:
        print(line)


if __name__ == '__main__':
    main()
