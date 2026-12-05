"""Memory lifecycle evaluation harness (see README.md).

    python -m evals.memory.harness run --sizes 0,1000 --chat-dataset PATH [--dataset FILE] [--cache DIR... | --collect FILE]
    python -m evals.memory.harness report RUN_DIR
    python -m evals.memory.harness check RUN_DIR [GATES]

Each corpus size starts from empty workspaces in the harness's own data dir and
Qdrant. Sessions replay in order: a slice of distractors is ingested, then the
session's memories are stored through the MCP ``store`` tool, then the
session's queries are searched in every mode. Rankings come from the same
``search_rows`` the MCP ``search`` tool calls; what the agent sees comes from
the same ``compact_search`` formatter at each output budget.
"""
from __future__ import annotations

import argparse
import collections
import contextlib
import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

DEFAULT_DATA_DIR = Path.home() / '.cache' / 'imprint-eval' / 'memeval' / 'data'
DEFAULT_PORT = 17533
MODES = ('semantic', 'lexical', 'hybrid')
# Experimental hybrid variants, by --fusion-floors: 'hybrid-l<x>' ranks a lexical hit only above score x
# (retrieval.LEXICAL_RANK_MIN). They render the default view only.
FLOOR_PREFIX = 'hybrid-l'
# Output views over one ranking: (limit, max_chars, relevance rule or None).
# A rule is (similarity_min, lexical_min) for retrieval.relevant; None is the
# server's own (ADR 0364).
VIEWS = {
    'default': (5, 4000, None),  # the MCP search tool's defaults
    'tight': (3, 1200, None),
    'limit10': (10, 4000, None),
    'wide': (10, 12000, None),
    'ungated': (5, 4000, (0.2, 0.0)),  # the rule before ADR 0364: 0.2, or any lexical overlap
}
VISIBLE_ID = re.compile(r'^\[\d+\] id:([0-9a-f]{16})\b', re.M)
# Results folded under a block that shows their text (ADR 0362): on the page, without a block.
FOLDED_ID = re.compile(r'(?:^also: |, )\[\d+\] id:([0-9a-f]{16})\b', re.M)
STORED = re.compile(r'\[([0-9a-f]{16})\]')


def log(message: str) -> None:
    print(f"{dt.datetime.now().strftime('%H:%M:%S')} {message}", file=sys.stderr, flush=True)


def isolate(data_dir: Path, port: int) -> None:
    """This process's environment before ``imprint`` is imported: its own data
    dir and Qdrant, the shipped defaults, no inherited session."""
    for name in [n for n in os.environ if n.startswith('IMPRINT_')] + ['CLAUDE_CODE_SESSION_ID']:
        os.environ.pop(name, None)
    os.environ.update(IMPRINT_DATA_DIR=str(data_dir), IMPRINT_QDRANT_PORT=str(port),
                      IMPRINT_QDRANT_GRPC_PORT=str(port + 1), IMPRINT_LLM_TAGS='0')


class Tokens:
    """Response tokens with the embedding model's tokenizer (vocab only), a
    proxy for the caller's tokenizer; chars/4 is reported beside it."""

    def __init__(self):
        import glob
        import llama_cpp
        from imprint import config
        path = sorted(glob.glob(str(config.get_data_dir() / 'models' / 'embeddings' / '*' / config.MODEL_FILE)))
        self.model = llama_cpp.Llama(path[0], vocab_only=True, verbose=False) if path else None

    def __call__(self, text: str) -> int:
        if self.model is None:
            return -(-len(text) // 4)
        return len(self.model.tokenize(text.encode('utf-8'), add_bos=False))


def reset_workspace(name: str) -> None:
    from imprint import config, vectorstore, workspace_policy
    client = vectorstore._get_client()
    collection = config.collection_name(name)
    if client.collection_exists(collection):
        client.delete_collection(collection)
    for path in (config.graph_db_path(name), config.wal_path(name)):
        for sibling in (path, Path(f'{path}-wal'), Path(f'{path}-shm')):
            sibling.unlink(missing_ok=True)
    with contextlib.suppress(Exception):
        workspace_policy.remove_workspace(name)
    with contextlib.suppress(Exception):
        config.remove_workspace(name)
    config.register_workspace(name)
    # The next write must create the collection again, not trust that it exists.
    with vectorstore._cache_lock:
        vectorstore._collections_ready.discard(collection)
    vectorstore._id_caches.clear()


@contextlib.contextmanager
def lexical_only():
    """The hybrid path with an empty semantic list: what the lexical channel
    and the verbatim-phrase list rank on their own."""
    from imprint import vectorstore

    class Empty:
        points = []
    client = vectorstore._get_client()
    original = client.query_points
    client.query_points = lambda *a, **k: Empty()
    try:
        yield
    finally:
        client.query_points = original


def rows_for(query: dict, mode: str, limit: int = 10) -> list[dict]:
    from imprint import retrieval, server
    args = dict(project=query.get('project', ''), limit=limit, workspace=query['workspace'])
    if mode.startswith(FLOOR_PREFIX):
        original = retrieval.LEXICAL_RANK_MIN
        retrieval.LEXICAL_RANK_MIN = float(mode[len(FLOOR_PREFIX):])
        try:
            return server.search_rows(query['text'], mode='hybrid', **args)
        finally:
            retrieval.LEXICAL_RANK_MIN = original
    if mode == 'lexical':
        with lexical_only():
            return server.search_rows(query['text'], mode='hybrid', **args)
    return server.search_rows(query['text'], mode=mode, **args)


def view(rows: list[dict], query: dict, name: str) -> str:
    from imprint import server
    from imprint.mcp_output import compact_search
    limit, max_chars, rule = VIEWS[name]
    similarity_min, lexical_min = rule or (server.RELEVANCE_THRESHOLD, server.RELEVANCE_LEXICAL_MIN)
    return compact_search(rows[:limit], query['text'], query['workspace'], 0, limit, max_chars,
                          similarity_min, lexical_min)


def qdrant_stats(port: int, data_dir: Path, collections: list[str]) -> dict:
    import resource

    from evals.longmemeval.harness import _owner_of
    stats = {'harness_peak_rss_mib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024}
    pid = _owner_of(port)
    if pid and pid > 0:
        with contextlib.suppress(OSError):
            for line in open(f'/proc/{pid}/status'):
                if line.startswith(('VmRSS', 'VmHWM')):
                    stats['qdrant_' + line.split(':')[0].lower() + '_mib'] = int(line.split()[1]) / 1024
    disk = 0
    for collection in collections:
        root = data_dir / 'qdrant_storage' / 'collections' / collection
        # Blocks in use: Qdrant preallocates sparse segment and WAL files.
        disk += sum(p.stat().st_blocks * 512 for p in root.rglob('*') if p.is_file()) if root.exists() else 0
    stats['collections_disk_mib'] = disk / 2 ** 20
    return stats


def replay(data: dict, size: int, pools: tuple, tokens: Tokens, out, live_query, latency_repeats: int,
           floors: tuple = ()) -> dict:
    from imprint import server, vectorstore as vs
    from evals.memory import corpus, metrics
    sessions = data['sessions']
    for ws in data['workspaces']:
        reset_workspace(ws)
    work = corpus.build(size, *pools)
    personal = pools[1][-(size // 10):] if size and pools[1] else []
    dup_root = {m['key']: m.get('dup_of', m['key']) for m in data['memories']}
    id_to_key: dict[str, str] = {}
    stats = {'size': size, 'distractors': {'mle-work': corpus.manifest(work), 'mle-personal': corpus.manifest(personal)},
             'distractor_ingest_s': 0.0, 'memory_store_s': [], 'search_s': []}
    for session in range(1, sessions + 1):
        for ws, items in (('mle-work', work), ('mle-personal', personal)):
            part = items[len(items) * (session - 1) // sessions: len(items) * session // sessions]
            started = time.perf_counter()
            for offset in range(0, len(part), 256):
                records = [{'content': item['content'], 'project': item['project'], 'source': item['source'],
                            'type': 'finding', 'chunk_index': item.get('chunk_index', 0)}
                           for item in part[offset:offset + 256]]
                vs.store_batch(records, workspace=ws)
            stats['distractor_ingest_s'] += time.perf_counter() - started
        for memory in (m for m in data['memories'] if m['session'] == session):
            started = time.perf_counter()
            reply = server.store(memory['content'], project=memory['project'], type=memory['type'],
                                 source=memory.get('source', ''), workspace=memory['workspace'])
            stats['memory_store_s'].append(time.perf_counter() - started)
            found = STORED.search(reply)
            if not found:
                raise RuntimeError(f"store {memory['key']} failed: {reply}")
            id_to_key[found.group(1)] = memory['key']
        for query in (q for q in data['queries'] if q['session'] == session):
            for mode in (*MODES, *(f'{FLOOR_PREFIX}{floor:g}' for floor in floors)):
                started = time.perf_counter()
                rows = rows_for(query, mode)
                if mode in MODES:
                    stats['search_s'].append(time.perf_counter() - started)
                ranking = [id_to_key.get(row['id']) for row in rows]
                for name in VIEWS:
                    if mode not in MODES and name != 'default':
                        continue
                    text = view(rows, query, name)
                    visible = [id_to_key.get(mid) for mid in VISIBLE_ID.findall(text)]
                    folded = [id_to_key.get(mid) for mid in FOLDED_ID.findall(text)]
                    row = metrics.score(query, ranking, visible, tokens(text), 'No relevant matches' in text, dup_root,
                                        folded)
                    row.update({'size': size, 'query': query['id'], 'family': query['family'], 'split': query['split'],
                                'session': session, 'mode': mode, 'view': name, 'chars': len(text),
                                'negative': query.get('negative'), 'ranking': ranking,
                                'similarity': [row_['similarity'] for row_ in rows],
                                'lexical': [row_.get('lexical_score', 0.0) for row_ in rows]})
                    out.write(json.dumps(row) + '\n')
            out.flush()
    if latency_repeats:
        stats['latency'] = measure_latency(data, latency_repeats, live_query)
    return stats


def measure_latency(data: dict, repeats: int, live_query) -> dict:
    """Warm latency at the final corpus state: the query embedding on this
    host's live model, then search and formatting with that vector. Search
    splits into ``fusion`` (``retrieval.fuse``: lexical scoring and rank
    fusion) and ``store``, the rest: Qdrant's queries and building rows."""
    from imprint import embeddings, retrieval
    from evals.memory import metrics
    stages = ('embed', 'search', 'store', 'fusion', 'format', 'total')
    samples = {mode: {stage: [] for stage in stages} for mode in ('semantic', 'hybrid')}
    fused: list[float] = []
    fuse = retrieval.fuse

    def timed_fuse(*args, **kwargs):
        began = time.perf_counter()
        try:
            return fuse(*args, **kwargs)
        finally:
            fused.append(time.perf_counter() - began)
    retrieval.fuse = timed_fuse
    try:
        for _ in range(repeats):
            for query in data['queries']:
                for mode in ('semantic', 'hybrid'):
                    fused.clear()
                    started = time.perf_counter()
                    vector = live_query(query['text'])
                    embedded = time.perf_counter()
                    original = embeddings.embed_query
                    embeddings.embed_query = lambda text, vector=vector: vector
                    try:
                        rows = rows_for(query, mode, limit=5)
                    finally:
                        embeddings.embed_query = original
                    searched = time.perf_counter()
                    view(rows, query, 'default')
                    done = time.perf_counter()
                    fusion = sum(fused)
                    for name, value in (('embed', embedded - started), ('search', searched - embedded),
                                        ('store', searched - embedded - fusion), ('fusion', fusion),
                                        ('format', done - searched), ('total', done - started)):
                        samples[mode][name].append(value * 1000)
    finally:
        retrieval.fuse = fuse
    return {mode: {stage: {f'p{int(q * 100)}': metrics.percentile(values, q) for q in (0.5, 0.95, 0.99)}
                   | {'n': len(values)} for stage, values in stages.items()} for mode, stages in samples.items()}


def live_embedder(raw):
    """``embed_query`` on ``raw``, this host's model, whatever serves the
    ranking. The query cache holds the vector the replay was served, so each
    call gets an empty one: a hit would time a dictionary lookup, and a live
    vector left in it would serve the next size's ranking."""
    from imprint import embeddings

    def live(text: str) -> list[float]:
        served, embeddings._embed_raw = embeddings._embed_raw, raw
        held, embeddings._query_cache = embeddings._query_cache, collections.OrderedDict()
        try:
            return embeddings.embed_query(text)
        finally:
            embeddings._embed_raw, embeddings._query_cache = served, held
    return live


def provenance(args) -> dict:
    def git(*a):
        return subprocess.run(['git', '-C', str(REPO), *a], capture_output=True, text=True).stdout.strip()
    from evals.longmemeval.harness import hardware
    from evals.memory import corpus, dataset
    import llama_cpp
    import qdrant_client
    from imprint import config
    return {'started_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
            'commit': git('rev-parse', 'HEAD'), 'imprint_dirty': bool(git('status', '--porcelain', '--', 'imprint')),
            'dataset': str(args.dataset.resolve().relative_to(REPO)), 'dataset_sha256': dataset.sha256(args.dataset),
            'corpus_revision': corpus.PINNED_REVISION, 'engineering_share': corpus.ENGINEERING_SHARE,
            'chat_dataset': str(args.chat_dataset) if args.chat_dataset else None,
            'sizes': args.sizes, 'modes': MODES, 'views': VIEWS, 'cache': [str(c) for c in args.cache or []],
            'collect': bool(args.collect), 'latency_repeats': args.latency_repeats, 'fusion_floors': args.fusion_floors,
            'model': {'name': config.MODEL_NAME, 'file': config.MODEL_FILE, 'dim': config.EMBEDDING_DIM,
                      'seq_length': config.MAX_SEQ_LENGTH, 'threads': config.CPU_THREADS},
            'python': sys.version.split()[0], 'llama_cpp': llama_cpp.__version__,
            'qdrant_client': qdrant_client.__version__ if hasattr(qdrant_client, '__version__') else None,
            'hardware': hardware(), 'command': ' '.join(sys.argv)}


def run(args) -> Path:
    isolate(args.data_dir, args.qdrant_port)
    from evals.longmemeval.harness import own_qdrant
    if not own_qdrant(args.data_dir, args.qdrant_port):
        raise SystemExit(2)
    from evals.memory import corpus, dataset, vectors
    from imprint import embeddings, qdrant_runner
    data = dataset.load(args.dataset)
    run_dir = Path(args.run_dir or REPO / 'evals' / 'memory' / 'runs' /
                   (dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + (f'-{args.label}' if args.label else '')))
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / 'config.json').write_text(json.dumps(provenance(args), indent=2))
    pools = (corpus.engineering_pool(REPO), corpus.chat_pool(args.chat_dataset))
    tokens = Tokens()
    live = live_embedder(embeddings._embed_raw)
    collected: set = set()
    cache = vectors.Cache.load(*args.cache) if args.cache else None
    context = vectors.collecting(collected) if args.collect else (vectors.cached(cache) if cache else contextlib.nullcontext())
    all_stats = []
    try:
        with context, open(run_dir / 'results.jsonl', 'a') as out:
            for size in args.sizes:
                log(f'size {size}: replaying {data["sessions"]} sessions')
                started = time.perf_counter()
                stats = replay(data, size, pools, tokens, out, live, 0 if args.collect else args.latency_repeats,
                               tuple(args.fusion_floors))
                stats['wall_s'] = time.perf_counter() - started
                stats.update(qdrant_stats(args.qdrant_port, args.data_dir, [f'memories_{ws}' for ws in data['workspaces']]))
                stats['cache_misses'] = cache.misses if cache else None
                all_stats.append(stats)
                (run_dir / 'sizes.json').write_text(json.dumps(all_stats, indent=2))
                log(f'size {size}: done in {stats["wall_s"]:.0f} s')
    finally:
        if args.collect:
            Path(args.collect).write_text(json.dumps(sorted(collected)), encoding='utf-8')
            log(f'collected {len(collected)} texts into {args.collect}')
        if not args.keep_qdrant:
            qdrant_runner.stop()
    from evals.memory import report
    report.write(run_dir)
    return run_dir


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    r = sub.add_parser('run')
    r.add_argument('--sizes', type=lambda s: [int(x) for x in s.split(',')], default=[0, 1000])
    r.add_argument('--chat-dataset', type=Path)
    r.add_argument('--dataset', type=Path, default=None, help='dataset JSON (default: dataset.DEFAULT_PATH)')
    r.add_argument('--cache', type=Path, nargs='+', help='embedding cache directories (vectors.py), searched together')
    r.add_argument('--collect', type=Path, help='record the texts to embed into this JSON file; stand-in vectors')
    r.add_argument('--latency-repeats', type=int, default=3)
    r.add_argument('--fusion-floors', type=lambda s: [float(x) for x in s.split(',') if x], default=[],
                   help='also rank hybrid with lexical hits counted only above each score (experimental modes)')
    r.add_argument('--run-dir')
    r.add_argument('--label', default='')
    r.add_argument('--data-dir', type=Path, default=DEFAULT_DATA_DIR)
    r.add_argument('--qdrant-port', type=int, default=DEFAULT_PORT)
    r.add_argument('--keep-qdrant', action='store_true')
    rep = sub.add_parser('report')
    rep.add_argument('run_dir', type=Path)
    chk = sub.add_parser('check', help="fail when a run's report misses a quality gate")
    chk.add_argument('run_dir', type=Path)
    chk.add_argument('gates', type=Path, nargs='?', default=Path(__file__).parent / 'gates.json')
    args = parser.parse_args(argv)
    if args.command == 'check':
        from evals.memory import report
        failures = report.check(json.loads((args.run_dir / 'report.json').read_text()),
                                json.loads(args.gates.read_text()))
        for line in failures:
            print(f'FAIL {line}')
        print('quality gates: ' + ('failed' if failures else 'passed'))
        raise SystemExit(1 if failures else 0)
    if args.command == 'run' and args.dataset is None:
        from evals.memory import dataset
        args.dataset = dataset.DEFAULT_PATH
    if args.command == 'report':
        from evals.memory import report
        report.write(args.run_dir)
        return
    print(run(args))


if __name__ == '__main__':
    main()
