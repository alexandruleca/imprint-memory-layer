"""What folding (ADR 0362) changes on a search page.

The lifecycle dataset's passages carry no place in their source, so its runs
cannot show the case folding is for: overlapping chunks of one ingested file.
This probe ingests docs/ at the corpus's pinned revision with Imprint's own
chunker into the harness's sandbox, asks each ADR's title and description,
and renders every page twice from the same hybrid ranking: as shipped, and
with folding switched off (``Shown.holding`` answering None, which is the
output before ADR 0362 byte for byte).

    python -m evals.memory.folding --run-dir DIR [--data-dir D --qdrant-port P]
    # where the CPU is slow: collect the texts, embed them on a GPU, replay
    python -m evals.memory.folding --run-dir DIR --collect texts.json
    python -m evals.memory.vectors embed texts.json cache-dir --batch 32
    python -m evals.memory.folding --run-dir DIR --cache cache-dir
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path

from evals.memory.harness import FOLDED_ID, REPO, VISIBLE_ID, VIEWS, Tokens, isolate, reset_workspace

PROJECT = 'imprint-docs'
COMPARED = ('default', 'limit10', 'wide')
FRONT = re.compile(r'^---\n(.*?)\n---', re.S)


def export(revision: str, target: Path) -> Path:
    """docs/ as it was at ``revision``, once."""
    corpus = target / f'docs-{revision}'
    if not corpus.exists():
        partial = target / f'docs-{revision}.partial'
        subprocess.run(['rm', '-rf', str(partial)], check=True)
        partial.mkdir(parents=True)
        archive = subprocess.run(['git', '-C', str(REPO), 'archive', revision, 'docs'], check=True, capture_output=True).stdout
        subprocess.run(['tar', '-x', '-C', str(partial)], input=archive, check=True)
        partial.rename(corpus)
    return corpus


def queries(corpus: Path) -> list[dict]:
    """Each ADR's title (without its number) and description; the ADR is the answer."""
    out = []
    for path in sorted((corpus / 'docs' / 'adr').glob('[0-9][0-9][0-9][0-9]-*.md')):
        front = FRONT.match(path.read_text(encoding='utf-8'))
        if not front:
            continue
        fields = dict(line.split(':', 1) for line in front.group(1).splitlines() if ':' in line)
        title = re.sub(r'^ADR \d+\s*[—-]\s*', '', fields.get('title', '').strip())
        for kind, text in (('title', title), ('description', fields.get('description', '').strip())):
            if text:
                out.append({'id': f'{path.stem[:4]}-{kind}', 'kind': kind, 'text': text, 'gold': f'adr/{path.name}'})
    return out


def repeated_text(text: str) -> float:
    """Share of the word 5-shingles in a page's excerpts that an earlier
    block's excerpt already showed: text the agent reads twice."""
    seen, total, repeated = set(), 0, 0
    for block in re.split(r'(?m)^(?=\[\d+\] id:)', text)[1:]:
        lines = [line for line in block.split('\n')[1:]
                 if not line.startswith(('[excerpt chars', 'also: ', 'More results may exist'))]
        words = re.findall(r'\w+', ' '.join(lines).casefold())
        grams = {tuple(words[i:i + 5]) for i in range(len(words) - 4)}
        total, repeated = total + len(grams), repeated + len(grams & seen)
        seen |= grams
    return repeated / total if total else 0.0


@contextlib.contextmanager
def unfolded():
    from imprint import mcp_output
    original = mcp_output.Shown.holding
    mcp_output.Shown.holding = lambda self, result, text, start: None
    try:
        yield
    finally:
        mcp_output.Shown.holding = original


def render(rows: list[dict], query: dict, name: str, workspace: str) -> str:
    """The compact search page of view ``name`` for one ranking."""
    from imprint import server
    from imprint.mcp_output import compact_search
    limit, max_chars, _ = VIEWS[name]
    return compact_search(rows[:limit], query['text'], workspace, 0, limit, max_chars, server.RELEVANCE_THRESHOLD,
                          server.RELEVANCE_LEXICAL_MIN)


def page(rows: list[dict], query: dict, name: str, workspace: str, tokens) -> dict:
    limit = VIEWS[name][0]
    text = render(rows, query, name, workspace)
    source = {row['id']: row.get('source', '') for row in rows}
    blocks = [source.get(mid, '') for mid in VISIBLE_ID.findall(text)]
    folded = [source.get(mid, '') for mid in FOLDED_ID.findall(text)]
    more = re.search(r'offset=(\d+)', text)

    def gold(sources):
        return any(s.endswith(query['gold']) for s in sources)
    return {'blocks': len(blocks), 'folded': len(folded), 'sources_shown': len(set(blocks)),
            'sources_on_page': len(set(blocks) | set(folded)), 'repeated_blocks': len(blocks) - len(set(blocks)),
            'covered': int(more.group(1)) if more else min(limit, len(rows)),
            'gold_shown': gold(blocks), 'gold_on_page': gold(blocks + folded), 'repeated_text': repeated_text(text),
            'tokens': tokens(text)}


def summary(results: list[dict]) -> dict:
    out = {}
    for name in COMPARED:
        for variant in ('unfolded', 'folded'):
            rows = [r[variant] for r in results if r['view'] == name]
            out[f'{name}/{variant}'] = {key: round(sum(float(r[key]) for r in rows) / len(rows), 4)
                                        for key in rows[0]} | {'pages': len(rows)}
        changed = [r for r in results if r['view'] == name and r['folded']['folded']]
        out[f'{name}/changed_pages'] = len(changed)
        out[f'{name}/gold_lost'] = sum(r['unfolded']['gold_shown'] and not r['folded']['gold_on_page']
                                       for r in results if r['view'] == name)
    return out


def table(s: dict) -> str:
    lines = ['| view | folding | blocks | folded | sources shown | sources on page | repeated blocks | repeated text | '
             'results covered | answer shown | answer on page | tokens | pages changed |', '|---|---|' + '---:|' * 11]
    for name in COMPARED:
        for variant in ('unfolded', 'folded'):
            v = s[f'{name}/{variant}']
            lines.append(f"| {name} | {'on' if variant == 'folded' else 'off'} | {v['blocks']:.2f} | {v['folded']:.2f} | "
                         f"{v['sources_shown']:.2f} | {v['sources_on_page']:.2f} | {v['repeated_blocks']:.2f} | "
                         f"{v['repeated_text']:.3f} | "
                         f"{v['covered']:.2f} | {v['gold_shown']:.3f} | {v['gold_on_page']:.3f} | {v['tokens']:.0f} | "
                         f"{s[f'{name}/changed_pages'] if variant == 'folded' else ''} |")
    return '\n'.join(lines)


def measure(docs: Path, asked: list[dict], out) -> list[dict]:
    """Ingest ``docs`` into a fresh workspace, then every query's page both ways."""
    from imprint import cli_index, config, server
    workspace = config.get_active_workspace()
    reset_workspace(workspace)
    argv_before, sys.argv = sys.argv, ['cli_index', str(docs), f'{docs}:{PROJECT}']
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            cli_index.main('ingest')
    finally:
        sys.argv = argv_before
    tokens = Tokens()
    results = []
    for query in asked:
        rows = server.search_rows(query['text'], project=PROJECT, limit=10, mode='hybrid', workspace=workspace)
        for name in COMPARED:
            with unfolded():
                before = page(rows, query, name, workspace, tokens)
            row = {'query': query['id'], 'kind': query['kind'], 'view': name, 'unfolded': before,
                   'folded': page(rows, query, name, workspace, tokens)}
            results.append(row)
            out.write(json.dumps(row) + '\n')
    return results


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--data-dir', type=Path, default=Path.home() / '.cache' / 'imprint-eval' / 'memeval' / 'fold-data')
    parser.add_argument('--qdrant-port', type=int, default=17539)
    parser.add_argument('--revision', default=None, help='docs/ revision (default: corpus.PINNED_REVISION)')
    parser.add_argument('--collect', type=Path, help='write the texts to embed to this JSON file, with stand-in '
                                                     'vectors (the page counts are then not measurements)')
    parser.add_argument('--cache', type=Path, nargs='+', help='embedding caches to replay (evals.memory.vectors)')
    args = parser.parse_args(argv)
    from evals.memory import corpus as distractors
    revision = args.revision or distractors.PINNED_REVISION
    args.data_dir.mkdir(parents=True, exist_ok=True)
    isolate(args.data_dir, args.qdrant_port)
    from evals.longmemeval.harness import own_qdrant
    if not own_qdrant(args.data_dir, args.qdrant_port):
        raise SystemExit(2)
    from evals.memory import vectors
    docs = export(revision, args.data_dir.parent)
    asked = queries(docs)
    collected: set = set()
    cache = vectors.Cache.load(*args.cache) if args.cache else None
    context = vectors.collecting(collected) if args.collect else (vectors.cached(cache) if cache else contextlib.nullcontext())
    args.run_dir.mkdir(parents=True, exist_ok=True)
    with context, open(args.run_dir / 'results.jsonl', 'w') as out:
        results = measure(docs, asked, out)
    if args.collect:
        args.collect.write_text(json.dumps(sorted(collected)))
        print(f'{len(collected)} texts to embed in {args.collect}')
        return
    s = summary(results) | {'revision': revision, 'queries': len(asked),
                            'embeddings': cache.meta if cache else 'live model', 'cache_misses': cache.misses if cache else None}
    (args.run_dir / 'summary.json').write_text(json.dumps(s, indent=2))
    report = (f'docs/ at {revision}, {len(asked)} queries (ADR titles and descriptions), hybrid ranking, top 10; '
              f"embeddings: {'cache, ' + str(cache.misses) + ' misses' if cache else 'live model'}\n\n{table(s)}\n")
    (args.run_dir / 'report.md').write_text(report)
    print(report)


if __name__ == '__main__':
    main()
