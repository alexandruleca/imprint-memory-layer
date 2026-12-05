"""What folding (ADR 0362) changes on search pages over learned conversations
(scorecard finding E10).

ADR 0362 measured folding on documentation, where it changed 45 of 682
default pages, and named learned conversations as the case it is for but did
not measure them. Its invalidation condition reopens it if folding changes
fewer than 10% of default pages there too. This probe writes LongMemEval
sessions as Claude Code transcripts, learns them with
``cli_conversations.index_transcript`` (the chunks, overlap and source spans
``imprint learn`` stores) into the harness's sandbox, asks each sampled
question, and renders every page twice from one hybrid ranking, as
``evals.memory.folding`` does for docs/.

The store holds the evidence sessions of the sampled questions, so every
question's answer is in it among the other questions' sessions.

    python -m evals.memory.folding_conversations --run-dir DIR --collect texts.json
    python -m evals.memory.vectors embed texts.json cache-dir --batch 32
    python -m evals.memory.folding_conversations --run-dir DIR --cache cache-dir
"""
from __future__ import annotations

import argparse
import contextlib
import json
import math
import random
import uuid
from pathlib import Path

from evals.memory.folding import COMPARED, page, summary, table, unfolded
from evals.memory.harness import REPO, Tokens, isolate, reset_workspace

DATASET = REPO / 'evals' / 'longmemeval' / 'datasets' / 'longmemeval_s.json'
# The model and Qdrant binary the other evaluations downloaded, shared
# instead of fetched again into this sandbox.
SHARED = REPO.parent / 'imprint-memory-layer' / 'evals' / 'longmemeval' / '.data'


def sample(questions: list[dict], count: int, seed: int) -> list[dict]:
    """``count`` questions that have an answer (no abstention), the same for one seed."""
    answerable = sorted((q for q in questions if '_abs' not in q['question_id']), key=lambda q: q['question_id'])
    return sorted(random.Random(seed).sample(answerable, min(count, len(answerable))), key=lambda q: q['question_id'])


def session_uuid(session_id: str) -> str:
    """A Claude Code session id for a LongMemEval session, the same every run."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f'longmemeval/{session_id}'))


def write_transcripts(chosen: list[dict], folder: Path, cwd: Path) -> dict[str, Path]:
    """Every evidence session of ``chosen`` as a Claude Code transcript in
    ``folder``, recorded as working in ``cwd``. Returns session id → path."""
    sessions = {}
    for question in chosen:
        wanted = set(question['answer_session_ids'])
        for sid, turns in zip(question['haystack_session_ids'], question['haystack_sessions']):
            if sid in wanted:
                sessions[sid] = turns
    folder.mkdir(parents=True, exist_ok=True)
    cwd.mkdir(parents=True, exist_ok=True)
    paths = {}
    for sid, turns in sorted(sessions.items()):
        session = session_uuid(sid)
        records = []
        for turn in turns:
            if turn['role'] == 'user':
                message = {'role': 'user', 'content': turn['content']}
            else:
                message = {'role': 'assistant', 'content': [{'type': 'text', 'text': turn['content']}]}
            records.append({'type': turn['role'], 'cwd': str(cwd), 'sessionId': session, 'message': message})
        path = folder / f'{session}.jsonl'
        path.write_text(''.join(json.dumps(record) + '\n' for record in records), encoding='utf-8')
        paths[sid] = path
    return paths


def queries(chosen: list[dict], paths: dict[str, Path]) -> list[dict]:
    """Each question; its answer is any of its evidence sessions' sources."""
    from imprint import cli_conversations
    return [{'id': q['question_id'], 'kind': q['question_type'], 'text': q['question'],
             'gold': tuple(cli_conversations.identify(str(paths[sid]))[0] for sid in q['answer_session_ids'])}
            for q in chosen]


def measure(paths: dict[str, Path], asked: list[dict], out) -> tuple[list[dict], dict]:
    """Learn the transcripts into a fresh workspace, then every query's page both ways."""
    from imprint import cli_conversations, config, server
    workspace = config.get_active_workspace()
    reset_workspace(workspace)
    chunks = 0
    for path in paths.values():
        stored, _ = cli_conversations.index_transcript(str(path))
        chunks += stored
    if not chunks:
        raise SystemExit('no transcript was learned: check that this workspace may learn the sandbox folder')
    tokens = Tokens()
    results = []
    for query in asked:
        rows = server.search_rows(query['text'], limit=10, mode='hybrid', workspace=workspace)
        for name in COMPARED:
            with unfolded():
                before = page(rows, query, name, workspace, tokens)
            row = {'query': query['id'], 'kind': query['kind'], 'view': name, 'unfolded': before,
                   'folded': page(rows, query, name, workspace, tokens)}
            results.append(row)
            out.write(json.dumps(row) + '\n')
    return results, {'transcripts': len(paths), 'chunks': chunks}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return (0.0, 0.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (round(max(0.0, centre - half), 4), round(min(1.0, centre + half), 4))


def changed_share(results: list[dict]) -> dict:
    """Per view, the share of pages folding changed, with its 95% interval:
    the quantity ADR 0362's invalidation condition names (under 10% of default pages)."""
    out = {}
    for name in COMPARED:
        rows = [r for r in results if r['view'] == name]
        changed = sum(bool(r['folded']['folded']) for r in rows)
        out[name] = {'pages': len(rows), 'changed': changed, 'share': round(changed / len(rows), 4) if rows else None,
                     'wilson95': wilson(changed, len(rows))}
    return out


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--run-dir', type=Path, required=True)
    parser.add_argument('--dataset', type=Path, default=DATASET, help='longmemeval_s.json (evals.longmemeval.dataset fetches it)')
    parser.add_argument('--questions', type=int, default=200)
    parser.add_argument('--seed', type=int, default=362)
    parser.add_argument('--data-dir', type=Path, default=Path.home() / '.cache' / 'imprint-eval' / 'memeval' / 'fold-chat-data')
    parser.add_argument('--qdrant-port', type=int, default=17541)
    parser.add_argument('--collect', type=Path, help='write the texts to embed to this JSON file, with stand-in '
                                                     'vectors (the page counts are then not measurements)')
    parser.add_argument('--cache', type=Path, nargs='+', help='embedding caches to replay (evals.memory.vectors)')
    args = parser.parse_args(argv)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    for name in ('models', 'qdrant-bin'):
        if (SHARED / name).exists() and not (args.data_dir / name).exists():
            (args.data_dir / name).symlink_to(SHARED / name)
    isolate(args.data_dir, args.qdrant_port)
    from evals.longmemeval.dataset import sha256_file
    from evals.longmemeval.harness import own_qdrant
    if not own_qdrant(args.data_dir, args.qdrant_port):
        raise SystemExit(2)
    from evals.memory import vectors
    chosen = sample(json.loads(args.dataset.read_text(encoding='utf-8')), args.questions, args.seed)
    root = args.data_dir.parent / 'fold-chat-transcripts'
    paths = write_transcripts(chosen, root / 'claude', root / 'longmemeval-chats')
    asked = queries(chosen, paths)
    collected: set = set()
    cache = vectors.Cache.load(*args.cache) if args.cache else None
    context = vectors.collecting(collected) if args.collect else (vectors.cached(cache) if cache else contextlib.nullcontext())
    args.run_dir.mkdir(parents=True, exist_ok=True)
    with context, open(args.run_dir / 'results.jsonl', 'w') as out:
        results, stored = measure(paths, asked, out)
    if args.collect:
        args.collect.write_text(json.dumps(sorted(collected)))
        print(f'{len(collected)} texts to embed in {args.collect}')
        return
    shares = changed_share(results)
    s = summary(results) | {'dataset_sha256': sha256_file(args.dataset), 'questions': len(asked), 'seed': args.seed,
                            **stored, 'changed_share': shares,
                            'embeddings': cache.meta if cache else 'live model',
                            'cache_misses': cache.misses if cache else None}
    (args.run_dir / 'summary.json').write_text(json.dumps(s, indent=2))
    default = shares['default']
    report = (f"LongMemEval-S, {len(asked)} questions (seed {args.seed}), the evidence sessions of all of them learned "
              f"as Claude Code transcripts: {stored['transcripts']} transcripts, {stored['chunks']} chunks; hybrid "
              f"ranking, top 10; embeddings: {'cache, ' + str(cache.misses) + ' misses' if cache else 'live model'}\n\n"
              f"{table(s)}\n\nFolding changed {default['changed']} of {default['pages']} default pages "
              f"({default['share']:.1%}, 95% interval {default['wilson95'][0]:.1%} to {default['wilson95'][1]:.1%}).\n")
    (args.run_dir / 'report.md').write_text(report)
    print(report)


if __name__ == '__main__':
    main()
