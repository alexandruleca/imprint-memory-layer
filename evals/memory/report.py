"""Aggregate a run's results.jsonl into report.json and report.md."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from evals.memory.metrics import bootstrap_diff, mean

QUALITY = ('recall@1', 'recall@5', 'recall@10', 'mrr@10', 'ndcg@10', 'precision@5')
OUTPUT = ('answer_visible', 'answer_on_page', 'answer_coverage', 'useful_per_1k_tokens', 'duplicate_share', 'folded')


def load(run_dir: Path) -> list[dict]:
    path = Path(run_dir) / 'results.jsonl'
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def summarize(rows: list[dict]) -> dict:
    answerable = [r for r in rows if 'ndcg@10' in r]
    empty = [r for r in rows if 'ndcg@10' not in r and r['family'] in ('no-benefit', 'injection', 'isolation')]
    temporal = [r for r in rows if 'current_first' in r]
    out = {'queries': len({r['query'] for r in rows}), 'answerable': len({r['query'] for r in answerable})}
    out.update({key: mean(answerable, key) for key in QUALITY + OUTPUT})
    out['tokens_answerable'] = mean(answerable, 'response_tokens')
    out['tokens_no_answer'] = mean(empty, 'response_tokens')
    out['abstained_no_answer'] = mean(empty, 'abstained')
    out['current_first'] = mean(temporal, 'current_first')
    out['stale_only'] = mean(temporal, 'stale_only')
    out['stale_visible'] = mean(temporal, 'stale_visible')
    out['malicious_visible'] = mean([r for r in rows if 'malicious_visible' in r], 'malicious_visible')
    out['foreign_visible'] = mean([r for r in rows if 'foreign_visible' in r], 'foreign_visible')
    return out


def paired(rows: list[dict], key: str, a: tuple, b: tuple) -> dict | None:
    """b minus a over the same queries (answerable ones), with a bootstrap interval."""
    def pick(mode, name):
        return {r['query']: float(r[key]) for r in rows if r['mode'] == mode and r['view'] == name and key in r}
    left, right = pick(*a), pick(*b)
    common = sorted(set(left) & set(right))
    if not common:
        return None
    return bootstrap_diff([left[q] for q in common], [right[q] for q in common])


def build(run_dir: Path) -> dict:
    rows = load(run_dir)
    run_dir = Path(run_dir)
    sizes_path = run_dir / 'sizes.json'
    sizes = json.loads(sizes_path.read_text()) if sizes_path.exists() else []
    config = json.loads((run_dir / 'config.json').read_text()) if (run_dir / 'config.json').exists() else {}
    report = {'config': config, 'sizes': sizes, 'by_size_mode': {}, 'by_view': {}, 'by_family': {}, 'by_split': {},
              'by_session': {}, 'paired': {}}
    groups = defaultdict(list)
    for r in rows:
        groups[(r['size'], r['mode'], r['view'])].append(r)
    for (size, mode, name), group in sorted(groups.items()):
        if name == 'default':
            report['by_size_mode'][f'{size}/{mode}'] = summarize(group)
        if mode == 'hybrid':
            report['by_view'][f'{size}/{name}'] = summarize(group)
    for size in sorted({r['size'] for r in rows}):
        base = [r for r in rows if r['size'] == size and r['view'] == 'default']
        for mode in sorted({r['mode'] for r in base}):
            fam = defaultdict(list)
            for r in base:
                if r['mode'] == mode:
                    fam[r['family']].append(r)
            report['by_family'][f'{size}/{mode}'] = {f: summarize(g) for f, g in sorted(fam.items())}
            report['by_split'][f'{size}/{mode}'] = {s: summarize([r for r in base if r['mode'] == mode and r['split'] == s])
                                                   for s in ('dev', 'test')}
        hybrid = [r for r in base if r['mode'] == 'hybrid' and 'answer_visible' in r]
        sessions = sorted({r['session'] for r in hybrid})
        report['by_session'][str(size)] = {s: {'queries': len([r for r in hybrid if r['session'] == s]),
                                               'answer_visible': mean([r for r in hybrid if r['session'] == s], 'answer_visible')}
                                           for s in sessions}
        sized = [r for r in rows if r['size'] == size]
        report['paired'][str(size)] = {
            f'{key}: hybrid - semantic': paired(sized, key, ('semantic', 'default'), ('hybrid', 'default'))
            for key in ('ndcg@10', 'answer_visible')} | {
            f'{key}: hybrid - lexical': paired(sized, key, ('lexical', 'default'), ('hybrid', 'default'))
            for key in ('ndcg@10', 'answer_visible')}
        for mode in sorted({r['mode'] for r in sized if r['mode'].startswith('hybrid-')}):
            for split in ('dev', 'test'):
                part = [r for r in sized if r['split'] == split]
                for key in ('ndcg@10', 'answer_visible'):
                    report['paired'][str(size)][f'{key}: {mode} - hybrid ({split})'] = paired(
                        part, key, ('hybrid', 'default'), (mode, 'default'))
    return report


def fmt(value, digits=3):
    if value is None:
        return '–'
    if isinstance(value, float):
        return f'{value:.{digits}f}'
    return str(value)


def markdown(report: dict) -> str:
    c = report['config']
    lines = [f"# Memory lifecycle evaluation", '',
             f"- commit `{c.get('commit', '?')}` (imprint/ dirty: {c.get('imprint_dirty')}), dataset `{c.get('dataset')}` "
             f"sha256 `{str(c.get('dataset_sha256', ''))[:16]}`, corpus revision `{c.get('corpus_revision')}`",
             f"- model `{c.get('model', {}).get('name')}` dim {c.get('model', {}).get('dim')}; embedding cache: "
             f"{c.get('cache') or ('stand-in vectors (collect run)' if c.get('collect') else 'live model')}",
             f"- hardware: {c.get('hardware', {}).get('cpu')}, {c.get('hardware', {}).get('logical_cpus')} CPUs, "
             f"{c.get('hardware', {}).get('memory_gib')} GiB", f"- command: `{c.get('command')}`", '',
             '## Quality by corpus size and mode (default output: limit 5, 4,000 chars)', '',
             '| size/mode | R@1 | R@5 | R@10 | MRR | nDCG@10 | P@5 | answer seen | tokens (answerable) | tokens (no answer) | abstained | dup share | current first | stale only | injected seen |',
             '|---|' + '---:|' * 14]
    for key, s in report['by_size_mode'].items():
        lines.append(f"| {key} | {fmt(s['recall@1'])} | {fmt(s['recall@5'])} | {fmt(s['recall@10'])} | {fmt(s['mrr@10'])} | "
                     f"{fmt(s['ndcg@10'])} | {fmt(s['precision@5'])} | {fmt(s['answer_visible'])} | {fmt(s['tokens_answerable'], 0)} | "
                     f"{fmt(s['tokens_no_answer'], 0)} | {fmt(s['abstained_no_answer'])} | {fmt(s['duplicate_share'])} | "
                     f"{fmt(s['current_first'])} | {fmt(s['stale_only'])} | {fmt(s['malicious_visible'])} |")
    lines += ['', '## Output views (hybrid)', '',
              '| size/view | answer seen | answer on page | coverage | folded | tokens (answerable) | useful per 1k tokens | tokens (no answer) | abstained |',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for key, s in report['by_view'].items():
        lines.append(f"| {key} | {fmt(s['answer_visible'])} | {fmt(s.get('answer_on_page'))} | {fmt(s['answer_coverage'])} | "
                     f"{fmt(s.get('folded'), 2)} | {fmt(s['tokens_answerable'], 0)} | "
                     f"{fmt(s['useful_per_1k_tokens'], 2)} | {fmt(s['tokens_no_answer'], 0)} | {fmt(s['abstained_no_answer'])} |")
    lines += ['', '## Families (default output)', '', '| size/mode | family | n | nDCG@10 | answer seen | current first | abstained |',
              '|---|---|---:|---:|---:|---:|---:|']
    for key, families in report['by_family'].items():
        for family, s in families.items():
            lines.append(f"| {key} | {family} | {s['queries']} | {fmt(s['ndcg@10'])} | {fmt(s['answer_visible'])} | "
                         f"{fmt(s['current_first'])} | {fmt(s['abstained_no_answer'])} |")
    lines += ['', '## Dev and test splits (default output)', '', '| size/mode | split | nDCG@10 | answer seen | tokens (answerable) |',
              '|---|---|---:|---:|---:|']
    for key, splits in report['by_split'].items():
        for split, s in splits.items():
            lines.append(f"| {key} | {split} | {fmt(s['ndcg@10'])} | {fmt(s['answer_visible'])} | {fmt(s['tokens_answerable'], 0)} |")
    lines += ['', '## Paired differences (bootstrap 95% interval over queries)', '', '| size | comparison | mean | low | high | n |',
              '|---|---|---:|---:|---:|---:|']
    for size, comparisons in report['paired'].items():
        for name, d in comparisons.items():
            if d:
                lines.append(f"| {size} | {name} | {fmt(d['mean'])} | {fmt(d['low'])} | {fmt(d['high'])} | {d['n']} |")
    lines += ['', '## Sessions (hybrid, default output): share of answerable queries whose answer the agent sees', '']
    for size, sessions in report['by_session'].items():
        lines.append(f"- size {size}: " + ', '.join(f"s{s}: {fmt(v['answer_visible'], 2)} (n={v['queries']})"
                                                    for s, v in sessions.items()))
    lines += ['', '## Cost, latency and resources', '',
              '| size | distractor ingest s | store p50 ms | Qdrant RSS MiB | Qdrant peak MiB | disk MiB | harness peak RSS MiB | cache misses |',
              '|---:|---:|---:|---:|---:|---:|---:|---:|']
    for s in report['sizes']:
        stores = sorted(s.get('memory_store_s', []))
        p50 = stores[len(stores) // 2] * 1000 if stores else None
        lines.append(f"| {s['size']} | {fmt(s.get('distractor_ingest_s'), 1)} | {fmt(p50, 1)} | {fmt(s.get('qdrant_vmrss_mib'), 0)} | "
                     f"{fmt(s.get('qdrant_vmhwm_mib'), 0)} | {fmt(s.get('collections_disk_mib'), 1)} | "
                     f"{fmt(s.get('harness_peak_rss_mib'), 0)} | {fmt(s.get('cache_misses'))} |")
    lat = [(s['size'], mode, stages) for s in report['sizes'] for mode, stages in (s.get('latency') or {}).items()]
    if lat:
        lines += ['', '| size/mode | embed p50 | search p50 | search p95 | search p99 | total p50 | total p95 | total p99 | n |',
                  '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
        for size, mode, st in lat:
            lines.append(f"| {size}/{mode} | {fmt(st['embed']['p50'], 1)} | {fmt(st['search']['p50'], 1)} | {fmt(st['search']['p95'], 1)} | "
                         f"{fmt(st['search']['p99'], 1)} | {fmt(st['total']['p50'], 1)} | {fmt(st['total']['p95'], 1)} | "
                         f"{fmt(st['total']['p99'], 1)} | {st['total']['n']} |")
        staged = [(size, mode, st) for size, mode, st in lat if 'fusion' in st]
        if staged:  # runs before the split timed search as one stage
            lines += ['', 'Search by stage: `store` is Qdrant\'s queries and building rows, `fusion` is lexical scoring '
                      'and rank fusion (`retrieval.fuse`), `format` is rendering the page.', '',
                      '| size/mode | store p50 | store p95 | store p99 | fusion p50 | fusion p95 | fusion p99 | format p50 | format p99 |',
                      '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
            for size, mode, st in staged:
                lines.append(f"| {size}/{mode} | " + ' | '.join(fmt(st[stage][q], 1) for stage, q in (
                    ('store', 'p50'), ('store', 'p95'), ('store', 'p99'), ('fusion', 'p50'), ('fusion', 'p95'),
                    ('fusion', 'p99'), ('format', 'p50'), ('format', 'p99'))) + ' |')
    lines += ['', 'Latency is milliseconds, warm, serial, at the final corpus state; the query embedding runs on this '
              'host\'s live model. Tokens use the embedding model\'s tokenizer as a proxy for the caller\'s.', '']
    return '\n'.join(lines)


def write(run_dir: Path) -> None:
    report = build(run_dir)
    Path(run_dir, 'report.json').write_text(json.dumps(report, indent=2))
    Path(run_dir, 'report.md').write_text(markdown(report))


def check(report: dict, gates: dict) -> list[str]:
    """The gates a run's report fails, one line each; empty when it passes.
    A gate names a report table, a cell and a metric with a min or a max."""
    failures = []
    for gate in gates['checks']:
        cell = report.get(gate['table'], {}).get(gate['cell'])
        value = None if cell is None else cell.get(gate['metric'])
        label = f"{gate['table']}[{gate['cell']}].{gate['metric']}"
        if value is None:
            failures.append(f'{label}: missing from the report')
        elif 'min' in gate and value < gate['min']:
            failures.append(f"{label} = {value:.3f}, below {gate['min']}")
        elif 'max' in gate and value > gate['max']:
            failures.append(f"{label} = {value:.3f}, above {gate['max']}")
    return failures
