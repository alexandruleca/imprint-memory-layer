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
question's answer is in it among the other questions' sessions. Each fold is
counted by kind: a chunk under another chunk of its own transcript (the
overlap folding is for), or under another transcript, named with the two
LongMemEval sessions and the share of word 5-shingles they have in common.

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
import re
import uuid
from pathlib import Path

from evals.memory.folding import (COMPARED, ROWS, SHIPPED, normal, page, render, summary, table, unfolded,
                                  variant_rows, variant_summary, variant_table)
from evals.memory.harness import FOLDED_ID, REPO, VISIBLE_ID, Tokens, isolate, reset_workspace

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


def evidence(chosen: list[dict]) -> dict[str, list[dict]]:
    """Every evidence session of ``chosen``, once: session id → turns."""
    sessions = {}
    for question in chosen:
        wanted = set(question['answer_session_ids'])
        for sid, turns in zip(question['haystack_session_ids'], question['haystack_sessions']):
            if sid in wanted:
                sessions[sid] = turns
    return sessions


def write_transcripts(chosen: list[dict], folder: Path, cwd: Path) -> dict[str, Path]:
    """Every evidence session of ``chosen`` as a Claude Code transcript in
    ``folder``, recorded as working in ``cwd``. Returns session id → path."""
    sessions = evidence(chosen)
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


def answer_text(question: dict) -> str | None:
    """The answer's words when an evidence session holds them verbatim (and
    they are long enough not to match by chance), else None."""
    answer = normal(str(question.get('answer', '')))
    if len(answer) < 4:
        return None
    wanted = set(question['answer_session_ids'])
    for sid, turns in zip(question['haystack_session_ids'], question['haystack_sessions']):
        if sid in wanted and answer in normal(' '.join(turn['content'] for turn in turns)):
            return answer
    return None


def queries(chosen: list[dict], paths: dict[str, Path]) -> list[dict]:
    """Each question; its answer is any of its evidence sessions' sources."""
    from imprint import cli_conversations
    return [{'id': q['question_id'], 'kind': q['question_type'], 'text': q['question'],
             'gold': tuple(cli_conversations.identify(str(paths[sid]))[0] for sid in q['answer_session_ids']),
             'answer_text': answer_text(q)}
            for q in chosen]


def measure(paths: dict[str, Path], asked: list[dict], out) -> tuple[list[dict], dict, list[dict]]:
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
    results, variants = [], []
    for query in asked:
        rows = server.search_rows(query['text'], limit=ROWS, mode='hybrid', workspace=workspace)
        variants += variant_rows(rows, query, workspace, tokens)
        for name in COMPARED:
            with unfolded():
                before = page(rows, query, name, workspace, tokens)
            row = {'query': query['id'], 'kind': query['kind'], 'view': name, 'unfolded': before,
                   'folded': page(rows, query, name, workspace, tokens),
                   'folds': folds(render(rows, query, name, workspace), {r['id']: r.get('source', '') for r in rows})}
            results.append(row)
            out.write(json.dumps(row) + '\n')
    return results, {'transcripts': len(paths), 'chunks': chunks}, variants


def folds(text: str, source: dict[str, str]) -> list[tuple[str, str]]:
    """(source of the block, source of the result folded under it) for each
    result an ``also:`` line of the page names."""
    out, shown = [], None
    for line in text.splitlines():
        block = VISIBLE_ID.match(line)
        if block:
            shown = block.group(1)
        elif line.startswith('also: ') and shown:
            out += [(source.get(shown, ''), source.get(mid, '')) for mid in FOLDED_ID.findall(line)]
    return out


def shingles(turns: list[dict]) -> set:
    words = re.findall(r'\w+', ' '.join(turn['content'] for turn in turns).casefold())
    return {tuple(words[i:i + 5]) for i in range(len(words) - 4)}


def fold_kinds(results: list[dict], sessions: dict[str, list[dict]], session_of: dict[str, str]) -> dict:
    """Per view, the folds under a block of the same transcript and under
    another one; for the latter, each pair of LongMemEval sessions with the
    share of their word 5-shingles they have in common (Jaccard)."""
    out = {}
    for name in COMPARED:
        rows = [r for r in results if r['view'] == name]
        pairs: dict[tuple, int] = {}
        for r in rows:
            for shown, folded in r['folds']:
                if shown != folded:
                    key = tuple(sorted((session_of.get(shown, shown), session_of.get(folded, folded))))
                    pairs[key] = pairs.get(key, 0) + 1
        listed = []
        for (a, b), count in sorted(pairs.items()):
            x, y = shingles(sessions.get(a, [])), shingles(sessions.get(b, []))
            listed.append({'sessions': [a, b], 'folds': count,
                           'common_shingles': round(len(x & y) / len(x | y), 4) if x | y else None})
        out[name] = {'folds': sum(len(r['folds']) for r in rows),
                     'same_transcript': sum(shown == folded for r in rows for shown, folded in r['folds']),
                     'pages_with_same_transcript_folds': sum(any(s == f for s, f in r['folds']) for r in rows),
                     'other_transcript': sum(pairs.values()), 'other_pairs': listed}
    return out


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
    from imprint import cli_conversations
    session_of = {cli_conversations.identify(str(path))[0]: sid for sid, path in paths.items()}
    collected: set = set()
    cache = vectors.Cache.load(*args.cache) if args.cache else None
    context = vectors.collecting(collected) if args.collect else (vectors.cached(cache) if cache else contextlib.nullcontext())
    args.run_dir.mkdir(parents=True, exist_ok=True)
    with context, open(args.run_dir / 'results.jsonl', 'w') as out:
        results, stored, variants = measure(paths, asked, out)
    (args.run_dir / 'variants.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in variants))
    if args.collect:
        args.collect.write_text(json.dumps(sorted(collected)))
        print(f'{len(collected)} texts to embed in {args.collect}')
        return
    shares = changed_share(results)
    kinds = fold_kinds(results, evidence(chosen), session_of)
    rules = variant_summary(variants)
    multi = variant_summary([r for r in variants if r['kind'] == 'multi-session'])
    s = summary(results) | {'dataset_sha256': sha256_file(args.dataset), 'questions': len(asked), 'seed': args.seed,
                            **stored, 'changed_share': shares, 'fold_kinds': kinds,
                            'page_rules': rules, 'page_rules_multi_session': multi,
                            'answer_text_questions': sum(q['answer_text'] is not None for q in asked),
                            'embeddings': cache.meta if cache else 'live model',
                            'cache_misses': cache.misses if cache else None}
    (args.run_dir / 'summary.json').write_text(json.dumps(s, indent=2))
    default, kind = shares['default'], kinds['default']
    pairs = '\n'.join(f"| {p['sessions'][0]} | {p['sessions'][1]} | {p['folds']} | {p['common_shingles']:.1%} |"
                      for p in kind['other_pairs'])
    report = (f"LongMemEval-S, {len(asked)} questions (seed {args.seed}), the evidence sessions of all of them learned "
              f"as Claude Code transcripts: {stored['transcripts']} transcripts, {stored['chunks']} chunks; hybrid "
              f"ranking, top 10; embeddings: {'cache, ' + str(cache.misses) + ' misses' if cache else 'live model'}\n\n"
              f"{table(s)}\n\nFolding changed {default['changed']} of {default['pages']} default pages "
              f"({default['share']:.1%}, 95% interval {default['wilson95'][0]:.1%} to {default['wilson95'][1]:.1%}).\n\n"
              f"Default pages held {kind['folds']} folds: {kind['same_transcript']} put a chunk under another chunk "
              f"of its own transcript, on {kind['pages_with_same_transcript_folds']} pages; {kind['other_transcript']} "
              f"put one transcript under another:\n\n| session | session | folds | word 5-shingles in common |\n"
              f"|---|---|---:|---:|\n{pairs}\n\n"
              f"Page rules (folding, per-source limit), against the shipped rule `{SHIPPED}`; answer text over the "
              f"{s['answer_text_questions']} questions whose answer an evidence session holds verbatim:\n\n"
              f"{variant_table(rules)}\n\nMulti-session questions only "
              f"({multi['default/fold']['pages']}):\n\n{variant_table(multi, ('default',))}\n")
    (args.run_dir / 'report.md').write_text(report)
    print(report)


if __name__ == '__main__':
    main()
