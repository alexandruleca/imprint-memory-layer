"""Reliability / fault-injection experiments (run.py runs them).

Each ``expN_*`` function sets up its own sandbox, injects one failure, observes
what Imprint does and returns a JSON-able dict:

    {name, setup, action, observed, data_check, verdict, verdict_reason, code_refs, cleanup}

Verdicts: OK (recovers, no data loss, clear error) / DEGRADED (recovers but
unclear error or a manual step) / FAIL (data loss, hang, crash or silent wrong
result). An experiment may hold several cases; its verdict is the worst case's.
"""
from __future__ import annotations

import contextlib
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from .common import PYTHON, ROOT, WORKTREE, McpClient, Sandbox, now, own_qdrants, rss_mib, trim, write_corpus

RANK = {'OK': 0, 'DEGRADED': 1, 'FAIL': 2, 'SKIPPED': -1}


def worst(*verdicts: str) -> str:
    return max(verdicts, key=lambda v: RANK.get(v, 0))


# ── shared snippets ────────────────────────────────────────────────

# The Go CLI takes the queue lock and runs `python -m imprint.cli_index`
# (cmd/ingest.go:175). This wrapper does the same in one process, so a
# SIGKILL of it is a SIGKILL of the lock holder and the indexer together.
# REL_KILL_AT=<point>:<n> SIGKILLs the process itself at the n-th call of a
# chosen internal step: a deterministic crash point.
INGEST = '''
import runpy, signal
from imprint import queue_lock
kill_at = os.environ.get('REL_KILL_AT', '')
if kill_at:
    point, nth = kill_at.split(':'); nth = int(nth); calls = {'n': 0}
    from imprint import vectorstore as _vs, source_snapshots as _ss
    def _arm(owner, attr, after):
        original = getattr(owner, attr)
        def wrapped(*a, **k):
            calls['n'] += 1
            if not after and calls['n'] == nth:
                os.kill(os.getpid(), signal.SIGKILL)
            out = original(*a, **k)
            if after and calls['n'] == nth:
                os.kill(os.getpid(), signal.SIGKILL)
            return out
        setattr(owner, attr, wrapped)
    # after the n-th upsert request completed (points written, nothing else yet)
    if point == 'after-upsert': _arm(_vs, '_upsert_chunked', True)
    # new chunks written, before old chunks of the source are pruned
    if point == 'before-prune': _arm(_vs, '_propagate', False)
    # everything written, before the source snapshot (manifest) is published
    if point == 'before-publish': _arm(_ss, 'publish', False)
fd = queue_lock.acquire('ingest', 'reliability-eval', block=False)
if fd is None:
    emit(lock_busy=True, holder=queue_lock.read_holder()); sys.exit(3)
sys.argv = ['imprint.cli_index', '--batch-size', os.environ.get('REL_BATCH', '4'), os.environ['REL_DIR'],
            os.environ['REL_DIR'] + ':relproj']
try:
    runpy.run_module('imprint.cli_index', run_name='__main__')
finally:
    queue_lock.release(fd)
'''

STATE = '''
from imprint import vectorstore as vs, source_snapshots as ss, queue_lock
states = vs.get_source_states()
heads = ss.list_heads()
integ = {}
for h in heads:
    snap = ss.get(h['source'], h['project'])
    integ[h['source']] = ss.integrity(snap)
emit(states={k: bool(v.get('source_hash')) for k, v in states.items()},
     heads=len(heads),
     incomplete={k: v for k, v in integ.items() if not v['complete']},
     queue_holder=queue_lock.read_holder())
'''


def index_summary(box: Sandbox) -> dict:
    rows = box.payloads() or []
    mids = [r.get('_mid') for r in rows]
    positions = [(r.get('source'), r.get('chunk_index')) for r in rows]
    return {'points': len(rows), 'distinct_mids': len(set(mids)),
            'duplicate_positions': sum(c - 1 for c in Counter(positions).values() if c > 1),
            'sources': len({r.get('source') for r in rows}), 'mids': sorted(set(mids))}


def lock_files(box: Sandbox) -> dict:
    out = {}
    for name in ('queue.lock', 'qdrant-start.lock', 'qdrant-collections.lock', 'qdrant.pid'):
        p = box.data / name
        if p.exists():
            out[name] = trim(p.read_text(errors='replace'), 300) or '(empty)'
    return out


def ingest(box: Sandbox, corpus: Path, *, fake: bool, kill_at: str = '', batch: int = 4, timeout=900) -> dict:
    env = box.env(fake_embed=fake, REL_DIR=str(corpus), REL_BATCH=batch, REL_KILL_AT=kill_at)
    r = box.py(INGEST, env=env, timeout=timeout)
    r['stdout'] = trim(r['stdout'], 600)
    return r


# ── 1. abrupt kill during ingest ───────────────────────────────────

def exp1_kill_during_ingest() -> dict:
    corpus = ROOT / 'exp1-corpus'
    shutil.rmtree(corpus, ignore_errors=True)
    write_corpus(corpus, small=30, large=5)
    result = {'name': 'exp1_kill_during_ingest',
              'setup': f'{corpus}: 30 one-chunk notes + 5 ~20 KB multi-chunk files; ingest = queue lock + '
                       '`python -m imprint.cli_index --batch-size 4 <dir> <dir>:relproj` in one process (as cmd/ingest.go)',
              'cases': {}}
    boxes = []
    try:
        # Reference: a clean, uninterrupted ingest with real embeddings.
        clean = Sandbox('exp1-clean', 17700); boxes.append(clean)
        r = ingest(clean, corpus, fake=False)
        ref = index_summary(clean)
        result['cases']['clean_reference'] = {'rc': r['rc'], 'seconds': r['seconds'],
                                              **{k: v for k, v in ref.items() if k != 'mids'}}
        clean.cleanup()

        # A. SIGKILL at a random moment of a real ingest (when the first points appear).
        box = Sandbox('exp1-kill-random', 17702); boxes.append(box)
        box.start_qdrant()
        env = box.env(fake_embed=False, REL_DIR=str(corpus), REL_BATCH=4)
        from .common import PRELUDE  # noqa
        proc = box.popen(INGEST, env=env)
        started, seen, killed_at = now(), 0, None
        while proc.poll() is None and now() - started < 300:
            c = box.count() or 0
            if c >= 8:
                seen = c
                box.kill(proc)
                killed_at = round(now() - started, 2)
                break
            time.sleep(0.1)
        proc.wait(timeout=30)
        after_kill = index_summary(box)
        locks_after_kill = lock_files(box)
        state_after_kill = box.py(STATE, timeout=120)
        probe = box.py('from imprint import queue_lock\nfd = queue_lock.acquire("probe", "", block=False)\n'
                       'emit(acquired=fd is not None)\nqueue_lock.release(fd)', timeout=60)
        r2 = ingest(box, corpus, fake=False)
        final = index_summary(box)
        state_final = box.py(STATE, timeout=120)
        r3 = ingest(box, corpus, fake=False)
        case_a = {
            'killed_after_s': killed_at, 'points_when_killed': seen, 'kill_rc': proc.returncode,
            'after_kill': {k: v for k, v in after_kill.items() if k != 'mids'},
            'lock_files_after_kill': locks_after_kill,
            'queue_lock_acquirable_after_kill': (probe['records'] or [{}])[0].get('acquired'),
            'state_after_kill': state_after_kill['records'][:1],
            'rerun': {'rc': r2['rc'], 'seconds': r2['seconds'], 'tail': r2['stdout'][-400:], 'stderr': r2['stderr'][-400:]},
            'final': {k: v for k, v in final.items() if k != 'mids'},
            'final_mids_equal_clean': final['mids'] == ref['mids'],
            'state_final': state_final['records'][:1],
            'third_run_tail': r3['stdout'][-300:],
        }
        ok = (final['mids'] == ref['mids'] and final['duplicate_positions'] == 0 and r2['rc'] == 0
              and not state_final['records'][0]['incomplete'])
        case_a['verdict'] = 'OK' if ok else 'FAIL'
        result['cases']['A_sigkill_random_real_embeddings'] = case_a
        box.cleanup()

        # B. Deterministic crash points (fake embeddings: the crash point, not the model, matters).
        fake_ref_box = Sandbox('exp1-fake-ref', 17704); boxes.append(fake_ref_box)
        ingest(fake_ref_box, corpus, fake=True)
        fake_ref = index_summary(fake_ref_box)
        fake_ref_box.cleanup()
        port = 17706
        for point, nth in (('after-upsert', 3), ('before-publish', 3), ('before-prune', 7)):
            b = Sandbox(f'exp1-{point}', port); boxes.append(b); port += 2
            r1 = ingest(b, corpus, fake=True, kill_at=f'{point}:{nth}')
            mid = index_summary(b)
            st_mid = b.py(STATE, fake_embed=True, timeout=120)
            r2 = ingest(b, corpus, fake=True)
            fin = index_summary(b)
            st_fin = b.py(STATE, fake_embed=True, timeout=120)
            case = {'crash_rc': r1['rc'], 'after_crash': {k: v for k, v in mid.items() if k != 'mids'},
                    'detected_incomplete_after_crash': st_mid['records'][0]['incomplete'] if st_mid['records'] else st_mid['stderr'],
                    'sources_marked_for_repair': sorted(k for k, v in (st_mid['records'][0]['states'] if st_mid['records'] else {}).items() if not v),
                    'rerun_rc': r2['rc'], 'rerun_tail': r2['stdout'][-300:],
                    'final': {k: v for k, v in fin.items() if k != 'mids'},
                    'final_mids_equal_clean': fin['mids'] == fake_ref['mids'],
                    'final_incomplete': st_fin['records'][0]['incomplete'] if st_fin['records'] else st_fin['stderr']}
            case['verdict'] = 'OK' if (case['final_mids_equal_clean'] and fin['duplicate_positions'] == 0
                                       and not case['final_incomplete']) else 'FAIL'
            result['cases'][f'B_{point}'] = case
            b.cleanup()

        # C. A changed multi-chunk file: crash after its new chunks are written, before old ones are pruned.
        corpus2 = ROOT / 'exp1-corpus-v2'
        shutil.rmtree(corpus2, ignore_errors=True)
        shutil.copytree(corpus, corpus2)
        b = Sandbox('exp1-changed', port); boxes.append(b); port += 2
        ingest(b, corpus2, fake=True)
        v1 = index_summary(b)
        write_corpus(corpus2, small=0, large=5, tag='v2')  # rewrite the long files
        r1 = ingest(b, corpus2, fake=True, kill_at='before-prune:1')
        mid = index_summary(b)
        probe = b.py('''
from imprint import server
rows = server.search_rows("Section 3 of long file 0", workspace="default", limit=10, mode="hybrid")
emit(hits=[(r["source"], r.get("chunk_index"), "(v2)" in r["content"]) for r in rows])
''', fake_embed=True)
        st_mid = b.py(STATE, fake_embed=True, timeout=120)
        r2 = ingest(b, corpus2, fake=True)
        fin = index_summary(b)
        clean2 = Sandbox('exp1-changed-ref', port); boxes.append(clean2); port += 2
        ingest(clean2, corpus2, fake=True)
        ref2 = index_summary(clean2)
        clean2.cleanup()
        st_fin = b.py(STATE, fake_embed=True, timeout=120)
        case_c = {'v1_points': v1['points'], 'crash_rc': r1['rc'],
                  'after_crash': {k: v for k, v in mid.items() if k != 'mids'},
                  'search_after_crash_(source,chunk,is_v2)': probe['records'][0]['hits'] if probe['records'] else probe['stderr'],
                  'detected_after_crash': st_mid['records'][0]['incomplete'] if st_mid['records'] else st_mid['stderr'],
                  'rerun_rc': r2['rc'], 'final': {k: v for k, v in fin.items() if k != 'mids'},
                  'final_mids_equal_clean_v2': fin['mids'] == ref2['mids'],
                  'final_incomplete': st_fin['records'][0]['incomplete'] if st_fin['records'] else st_fin['stderr']}
        case_c['verdict'] = 'OK' if case_c['final_mids_equal_clean_v2'] and not case_c['final_incomplete'] else 'FAIL'
        result['cases']['C_changed_file_crash_before_prune'] = case_c
        b.cleanup()
    finally:
        result['cleanup'] = [b.cleanup() for b in boxes]
    result['verdict'] = worst(*(c.get('verdict', 'OK') for c in result['cases'].values()))
    return result


EXPERIMENTS = {
    'exp1': exp1_kill_during_ingest,
}


# ── 2. Qdrant SIGKILLed under a live MCP server ────────────────────

def _wait_dead(pid: int, timeout: float = 10) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not Path(f'/proc/{pid}').exists():
            return True
        with contextlib.suppress(OSError):
            if open(f'/proc/{pid}/stat').read().split()[2] == 'Z':
                return True
        time.sleep(0.05)
    return False


def exp2_qdrant_killed_under_mcp() -> dict:
    box = Sandbox('exp2', 17730)
    result = {'name': 'exp2_qdrant_killed_under_mcp',
              'setup': 'Qdrant started; `python -m imprint` MCP stdio server (real embeddings) stores and searches once',
              'action': 'SIGKILL the Qdrant daemon PID; then search/store/status over MCP; then another process '
                        'calls qdrant_runner.ensure_running() (as the next CLI command or hook would); MCP again',
              'cases': {}}
    mcp = None
    try:
        box.start_qdrant()
        mcp = McpClient(box)
        init = mcp.initialize()
        before = {'initialize_s': init.get('seconds'),
                  'store': mcp.call('store', {'content': 'Before the crash: reliability note alpha about Qdrant restarts', 'project': 'rel'}),
                  'search': mcp.call('search', {'query': 'reliability note alpha'})}
        alpha = before['store']['text'].split('[')[1].split(']')[0]
        # The delete probe gets a note of its own, so alpha's survival measures the outage alone.
        before['store_delta'] = mcp.call('store', {'content': 'Before the crash: note delta, to be deleted', 'project': 'rel'})
        delta = before['store_delta']['text'].split('[')[1].split(']')[0]
        pid = box.qdrant_pid()
        os.kill(pid, signal.SIGKILL)
        dead = _wait_dead(pid)
        after = {'qdrant_pid_killed': pid, 'dead': dead,
                 'search': mcp.call('search', {'query': 'reliability note alpha'}, timeout=200),
                 'store': mcp.call('store', {'content': 'During the outage: note beta', 'project': 'rel'}, timeout=200),
                 'status': mcp.call('status', {}, timeout=200),
                 # An id that exists: does the reply say "unreachable" or "not found"?
                 'get_memory_existing_id': mcp.call('get_memory', {'memory_id': alpha}, timeout=200),
                 'delete_existing_id': mcp.call('delete', {'memory_id': delta}, timeout=200),
                 'neighbors_existing_id': mcp.call('neighbors', {'id': alpha}, timeout=200),
                 'list_sources': mcp.call('list_sources', {}, timeout=200),
                 'recall': mcp.call('recall', {'question': 'reliability note alpha'}, timeout=200),
                 'kg_query_sqlite_only': mcp.call('kg_query', {}, timeout=200)}
        after['qdrant_respawned_by_mcp'] = bool(box.qdrant_pids()) or box.ready()
        # Wait a little longer: does anything in the server bring it back by itself?
        time.sleep(15)
        after['qdrant_back_after_15s_idle'] = box.ready()
        after['search_after_15s'] = mcp.call('search', {'query': 'reliability note alpha'}, timeout=200)
        restart = box.start_qdrant()
        recovered = {'restart_by_other_process_s': restart['seconds'],
                     'search': mcp.call('search', {'query': 'reliability note alpha'}),
                     'store': mcp.call('store', {'content': 'After the restart: note gamma', 'project': 'rel'})}
        rows = box.payloads(fields=('_mid', 'content')) or []
        data = {'points': len(rows), 'alpha_survived': any('alpha' in (r.get('content') or '') for r in rows),
                'beta_stored': any('beta' in (r.get('content') or '') for r in rows),
                'gamma_stored': any('gamma' in (r.get('content') or '') for r in rows)}
        result['cases'] = {'before': before, 'after_kill': after, 'after_external_restart': recovered}
        result['data_check'] = data
        result['mcp_stderr_tail'] = mcp.stderr_tail(2500)
        result['server_alive_at_end'] = mcp.proc.poll() is None
        probes = ('search', 'store', 'status', 'get_memory_existing_id', 'delete_existing_id', 'neighbors_existing_id',
                  'list_sources', 'recall')
        failed = [k for k in probes if after[k]['is_error']]
        failed_fast = all(after[k]['is_error'] and after[k]['seconds'] < 30 for k in ('search', 'store', 'status'))
        recovered_ok = not recovered['search']['is_error'] and not recovered['store']['is_error']
        # A reply that reports a reachable store's answer ("not found") for an existing id is a silent wrong result.
        misreported = [k for k, wanted in (('get_memory_existing_id', 'alpha'), ('delete_existing_id', 'Deleted'))
                       if not after[k]['is_error'] and wanted not in after[k]['text']]
        result['misreported_as_answers'] = misreported
        result['failed_after_kill'] = failed
        if not data['alpha_survived']:
            verdict, reason = 'FAIL', 'a note stored before the kill was lost'
        elif misreported:
            verdict, reason = 'FAIL', f'{", ".join(misreported)} answered as if the id did not exist'
        elif after['qdrant_respawned_by_mcp'] and not failed:
            verdict, reason = 'OK', 'the server started Qdrant again and every call after the kill succeeded'
        elif after['qdrant_respawned_by_mcp']:
            verdict, reason = 'DEGRADED', f'the server started Qdrant again, but {", ".join(failed)} failed first'
        elif failed_fast and recovered_ok:
            verdict, reason = 'DEGRADED', 'calls failed until another process started Qdrant'
        else:
            verdict, reason = 'FAIL', 'calls kept failing'
        result['verdict'] = verdict
        result['verdict_reason'] = reason
        result['code_refs'] = ['imprint/qdrant_runner.py (Restarting: a refused or dropped call to a stopped daemon '
                               'starts it and is made again)']
    finally:
        if mcp:
            mcp.close()
        result['cleanup'] = box.cleanup()
    return result


# ── 3. Qdrant unavailable ──────────────────────────────────────────

CALLS = '''
import traceback
from imprint import server
for name, fn in (('status', lambda: tool('status')()),
                 ('search', lambda: server.search_rows('anything at all', workspace='default')),
                 ('store', lambda: tool('store')(content='a note written while Qdrant is unavailable', project='rel'))):
    t0 = time.time()
    try:
        out = fn(); emit(call=name, ok=True, seconds=round(time.time() - t0, 2), out=str(out)[:300])
    except BaseException as e:
        emit(call=name, ok=False, seconds=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:600])
'''


def _unavailable_case(box: Sandbox, *, env: dict | None = None, mcp_too: bool = True) -> dict:
    r = box.py(CALLS, env=env, timeout=400)
    case = {'in_process': r['records'] or {'rc': r['rc'], 'stderr': r['stderr']}, 'in_process_wall_s': r['seconds']}
    if mcp_too:
        m = McpClient(box, env=env)
        try:
            init = m.initialize()
            case['mcp_initialize_s'] = init.get('seconds')
            case['mcp_search'] = m.call('search', {'query': 'anything'}, timeout=200)
        finally:
            m.close()
    case['qdrant_log_tail'] = box.log_tail(8)
    case['qdrant_processes_left'] = box.qdrant_pids()
    return case


def exp3_qdrant_unavailable() -> dict:
    result = {'name': 'exp3_qdrant_unavailable', 'cases': {},
              'setup': 'fresh data dir per case; in-process server.status / search_rows / store, then one MCP search'}
    boxes, helpers = [], []
    try:
        # A. Port held by something that is not Qdrant.
        box = Sandbox('exp3-port-held', 17732); boxes.append(box)
        squatter = subprocess.Popen([sys.executable, '-m', 'http.server', str(box.port), '--bind', '127.0.0.1'],
                                    cwd=box.cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
        helpers.append(squatter)
        time.sleep(1.0)
        case = _unavailable_case(box)
        case['squatter_still_serving'] = squatter.poll() is None
        result['cases']['A_port_held_by_http_server'] = case

        # B. No Qdrant binary and no network (an unreachable proxy stands in for offline).
        box = Sandbox('exp3-no-binary', 17734); boxes.append(box)
        (box.data / 'qdrant-bin').unlink()
        env = box.env(https_proxy='http://127.0.0.1:9', HTTPS_PROXY='http://127.0.0.1:9',
                      http_proxy='http://127.0.0.1:9', HTTP_PROXY='http://127.0.0.1:9')
        env['PATH'] = '/usr/bin:/bin'
        result['cases']['B_binary_missing_offline'] = _unavailable_case(box, env=env)

        # C. Binary present but not runnable (a truncated download, say).
        box = Sandbox('exp3-bad-binary', 17736); boxes.append(box)
        (box.data / 'qdrant-bin').unlink()
        (box.data / 'qdrant-bin').mkdir()
        bad = box.data / 'qdrant-bin' / 'qdrant'
        bad.write_bytes(b'\x7fELF\x02\x01\x01' + b'\0' * 64)
        bad.chmod(0o755)
        result['cases']['C_binary_corrupt'] = _unavailable_case(box, mcp_too=False)

        # D. Binary starts and exits at once (bad storage, a crash on start).
        box = Sandbox('exp3-exits', 17738); boxes.append(box)
        (box.data / 'qdrant-bin').unlink()
        (box.data / 'qdrant-bin').mkdir()
        script = box.data / 'qdrant-bin' / 'qdrant'
        script.write_text('#!/bin/sh\necho "qdrant: simulated fatal error on start" >&2\nexit 1\n')
        script.chmod(0o755)
        result['cases']['D_binary_exits_immediately'] = _unavailable_case(box, mcp_too=False)
    finally:
        for h in helpers:
            with contextlib.suppress(Exception):
                os.killpg(h.pid, signal.SIGKILL)
                h.wait(timeout=5)
        result['cleanup'] = [b.cleanup() for b in boxes]

    def calls(case):
        return case['in_process'] if isinstance(case['in_process'], list) else []
    verdicts = {}
    for name, case in result['cases'].items():
        cs = calls(case)
        slow = any(c.get('seconds', 0) >= 25 for c in cs)
        all_err = cs and all(not c['ok'] for c in cs)
        hung = case.get('mcp_search', {}).get('timed_out')
        verdicts[name] = 'FAIL' if hung or not all_err else ('DEGRADED' if slow else 'OK')
        case['verdict'] = verdicts[name]
    result['verdict'] = worst(*verdicts.values()) if verdicts else 'ERROR'
    result['code_refs'] = ['imprint/qdrant_runner.py:124-131 (is_running: any non-2xx /readyz = not running)',
                           'imprint/qdrant_runner.py:331-366 (spawn, then _wait_until_ready polls 30 s without '
                           'checking whether the child exited)',
                           'imprint/qdrant_runner.py:165-215 (missing binary -> download from GitHub)']
    return result


def exp3b_port_shared_with_other_install() -> dict:
    """Another Imprint data dir's Qdrant already answers on the configured port."""
    a = Sandbox('exp3b-owner', 17722)
    b = Sandbox('exp3b-intruder', 17722)
    result = {'name': 'exp3b_port_shared_with_other_install', 'cases': {},
              'setup': 'data dir A starts its Qdrant on port P and stores a note; data dir B (a second install, an eval '
                       'harness, a test) is configured with the same port',
              'action': 'B stores, searches and reads status; then A lists what its collection holds'}
    try:
        ra = a.py("emit(out=tool('store')(content='Owner A private note about payroll numbers', project='a'))", fake_embed=True)
        rb = b.py('''
from imprint import server, qdrant_runner
emit(store=tool('store')(content='Intruder B note', project='b'))
emit(status=tool('status')(), search=[r['content'][:40] for r in server.search_rows('payroll numbers', workspace='default')])
emit(b_storage_dir_exists=os.path.exists(os.path.join(os.environ['IMPRINT_DATA_DIR'], 'qdrant_storage')), qstatus=qdrant_runner.status())
''', fake_embed=True)
        rows = a.payloads(fields=('_mid', 'content', 'project')) or []
        result['cases']['A_second_data_dir_same_port'] = {
            'owner_store': ra['records'], 'intruder': rb['records'] or rb['stderr'][-500:],
            'owner_collection_now_holds': [(r.get('project'), (r.get('content') or '')[:30]) for r in rows],
            'verdict': 'FAIL' if any(r.get('project') == 'b' for r in rows) else 'OK'}
    finally:
        result['cleanup'] = [b.cleanup(), a.cleanup()]
    result['verdict'] = result['cases']['A_second_data_dir_same_port']['verdict']
    result['code_refs'] = ['imprint/qdrant_runner.py (ensure_running and the per-installation key, ADR 0345)']
    return result


EXPERIMENTS.update(exp2=exp2_qdrant_killed_under_mcp, exp3=exp3_qdrant_unavailable,
                   exp3b=exp3b_port_shared_with_other_install)


# ── 4. malformed configuration ─────────────────────────────────────

CONFIG_PROBE = '''
import io, contextlib, traceback
def attempt(name, fn):
    t0 = time.time(); buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            out = fn()
        emit(call=name, ok=True, seconds=round(time.time() - t0, 2), out=(str(out) if out is not None else buf.getvalue())[-500:])
    except BaseException as e:
        tb = traceback.format_exc().strip().splitlines()
        emit(call=name, ok=False, seconds=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:500],
             where=[l.strip() for l in tb if l.strip().startswith('File')][-2:])
attempt('import imprint.config', lambda: __import__('imprint.config'))
def config_list():
    from imprint.config_schema import cli_list; cli_list()
def overrides():
    from imprint.config_schema import cli_status_overrides; cli_status_overrides()
attempt('imprint config (cli_list)', config_list)
attempt('imprint status overrides', overrides)
attempt('store', lambda: tool('store')(content='config probe note about malformed settings', project='rel'))
attempt('search', lambda: [r['id'] for r in __import__('imprint.server').server.search_rows('malformed settings', workspace='default')])
attempt('status', lambda: tool('status')())
attempt('ingest_content', lambda: tool('ingest_content')(content='\\n\\n'.join(f'Paragraph {j}. ' + 'words ' * 200 for j in range(10)), name='cfg-doc'))
'''


def exp4_malformed_config() -> dict:
    cases = {
        'invalid_json': '{"chunker": {"size_prose": 6000,',
        'string_for_int': json.dumps({'chunker': {'size_prose': 'abc'}}),
        'null_for_int': json.dumps({'chunker': {'overlap': None}}),
        'negative_dim': json.dumps({'model': {'dim': -5}}),
        'wrong_dim_fresh': json.dumps({'model': {'dim': 512}}),
        'unknown_keys': json.dumps({'chunkr': {'size_prose': 10}, 'foo': 1, 'chunker': {'sizeprose': 5}}),
        'bool_garbage': json.dumps({'tagger': {'zero_shot': 'maybe'}}),
        'top_level_list': '[1, 2, 3]',
        'huge_chunk_size': json.dumps({'chunker': {'size_prose': 10 ** 12, 'hard_max': 0}}),
        'zero_chunk_size': json.dumps({'chunker': {'size_prose': 0, 'hard_max': 0, 'overlap': 0}}),
        'overlap_exceeds_size': json.dumps({'chunker': {'size_prose': 100, 'hard_max': 200, 'overlap': 5000}}),
    }
    result = {'name': 'exp4_malformed_config', 'cases': {},
              'setup': 'fresh data dir per case with data/config.json written by hand (bypassing `imprint config set`)',
              'action': 'import imprint.config; `imprint config` (cli_list); status overrides; store; search; status; '
                        'MCP server initialize + status'}
    box = None
    try:
        for name, text in cases.items():
            box = Sandbox(f'exp4-{name}', 17740)
            (box.data / 'config.json').write_text(text)
            r = box.py(CONFIG_PROBE, timeout=180)
            case = {'config.json': text, 'calls': r['records'], 'rc': r['rc'], 'timed_out': r['timed_out'],
                    'stderr_tail': r['stderr'][-600:]}
            m = McpClient(box)
            try:
                init = m.initialize(timeout=60)
                case['mcp_initialize'] = {'ok': 'result' in init, 'seconds': init.get('seconds'),
                                          'error': init.get('error')}
                if 'result' in init:
                    case['mcp_status'] = m.call('status', {}, timeout=60)
            finally:
                m.close()
            case['mcp_stderr_tail'] = m.stderr_tail(700)
            case['qdrant_log_errors'] = [l for l in box.log_tail(60).splitlines() if 'ERROR' in l or 'panick' in l][-3:]
            calls = {c['call']: c for c in r['records']}
            ok_all = calls and all(c['ok'] for c in calls.values())
            case['silently_defaulted'] = bool(ok_all)
            box.cleanup()
            result['cases'][name] = case
        # The guarded path: `imprint config set` validates.
        box = Sandbox('exp4-config-set', 17740)
        r = box.py('''
from imprint.config_schema import cli_set
for key, value in (("chunker.size_prose", "abc"), ("model.dim", "-5"), ("chunkr.size", "1"),
                   ("chunker.hard_max", "0"), ("chunker.size_prose", "0"), ("chunker.overlap", "99999"),
                   ("qdrant.port", "70000")):
    try:
        cli_set(key, value)
        emit(key=key, value=value, accepted=True)
    except SystemExit as e:
        emit(key=key, value=value, accepted=False, exit=e.code)
''', timeout=120)
        result['cases']['config_set_validation'] = {'records': r['records'], 'stderr': r['stderr'][-600:]}
    finally:
        if box:
            result['cleanup'] = box.cleanup()
    v = {}
    for name, case in result['cases'].items():
        if name == 'config_set_validation':
            continue
        calls = {c['call']: c for c in case['calls']}
        crashed = not calls.get('import imprint.config', {}).get('ok', False)
        if crashed:
            msg = json.dumps(case['calls'])
            # Crash at import: every command and the MCP server fail; the message names neither file nor key.
            v[name] = 'DEGRADED' if 'config.json' in msg else 'FAIL'
        elif case.get('timed_out') or 'ingest_content' not in calls:
            v[name] = 'FAIL'  # hang
        elif name == 'invalid_json':
            # Every setting in the file is dropped: acceptable only when a warning names the file.
            v[name] = 'OK' if 'is not valid JSON' in case['stderr_tail'] else 'FAIL'
        elif name == 'bool_garbage':
            v[name] = 'OK' if 'tagger.zero_shot' in case['stderr_tail'] else 'DEGRADED'  # else coerced to off silently
        elif name == 'unknown_keys':
            v[name] = 'DEGRADED'  # silently ignored; visible only by reading `imprint config`
        elif not all(c['ok'] for c in calls.values()):
            v[name] = 'DEGRADED'
        else:
            v[name] = 'OK'
        case['verdict'] = v[name]
    result['verdict'] = worst(*v.values())
    result['code_refs'] = ['imprint/config_schema.py:665-673 (read_config: invalid JSON -> {} silently)',
                           'imprint/config_schema.py:755-783 (_cast_config: typ(val) raises, uncaught)',
                           'imprint/config.py:37-78 (settings resolved at import: a bad value breaks `import imprint.config`)',
                           'imprint/config_schema.py:817-840 (set_value validates; hand edits bypass it)']
    return result


EXPERIMENTS.update(exp4=exp4_malformed_config)


# ── 5. corrupted vector index ──────────────────────────────────────

STORE_NOTES = '''
ids = []
for i in range(int(os.environ.get('REL_N', '10'))):
    out = tool('store')(content=f'Stored decision {i}: keep the reliability probe number {i} because reason {i * 31}.', project='relproj')
    ids.append(out.split('[')[1].split(']')[0])
emit(ids=ids)
'''

PROBE_INDEX = '''
from imprint import server, vectorstore as vs
def attempt(name, fn):
    t0 = time.time()
    try:
        out = fn(); emit(call=name, ok=True, seconds=round(time.time() - t0, 2), out=out)
    except BaseException as e:
        emit(call=name, ok=False, seconds=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:500])
attempt('status', lambda: tool('status')())
def exact():
    # The stored note's own document vector as the query: top-1 must be that note with score ~1.0.
    from imprint import embeddings
    client, coll = vs._ensure_collection()
    q = 'Stored decision 3: keep the reliability probe number 3 because reason 93.'
    hits = client.query_points(coll, query=embeddings.embed_document(q), using='dense', limit=3).points
    return [((h.payload or {}).get('_mid'), round(h.score, 3)) for h in hits]
attempt('own_vector_search', exact)
attempt('search_tool', lambda: [(r['id'], r['similarity']) for r in server.search_rows('reliability probe number 3', workspace='default', limit=3)])
def zero_vectors():
    client, coll = vs._ensure_collection()
    pts, _ = client.scroll(coll, limit=1000, with_vectors=True, with_payload=False)
    return sum(1 for p in pts if not any((p.vector or {}).get('dense') or [0]))
attempt('stored_vectors_all_zero', zero_vectors)
attempt('store_new', lambda: tool('store')(content='A note written after the corruption.', project='relproj'))
'''


def _corrupt(storage: Path, variant: str) -> str:
    coll = storage / 'collections' / 'memories'
    segs = sorted((coll / '0' / 'segments').iterdir(), key=lambda p: (p / 'mutable_id_tracker.mappings').stat().st_size
                  if (p / 'mutable_id_tracker.mappings').exists() else 0, reverse=True)
    seg = segs[0]
    if variant == 'wal_deleted':
        for p in (coll / '0' / 'wal').iterdir():
            p.unlink()
        return 'deleted every file in collections/memories/0/wal/'
    if variant == 'segment_dir_deleted':
        shutil.rmtree(seg)
        return f'deleted segment dir {seg.name} (the one with the largest id tracker)'
    if variant == 'payload_truncated':
        p = seg / 'payload_storage' / 'page_0.dat'
        os.truncate(p, 0)
        return f'truncated {seg.name}/payload_storage/page_0.dat to 0 bytes'
    if variant == 'id_tracker_garbage':
        p = seg / 'mutable_id_tracker.mappings'
        p.write_bytes(os.urandom(p.stat().st_size))
        return f'overwrote {seg.name}/mutable_id_tracker.mappings with random bytes (same length)'
    if variant == 'vectors_zeroed':
        for s in segs:
            p = s / 'vector_storage-dense' / 'vectors' / 'chunk_0.mmap'
            if p.exists():
                with open(p, 'r+b') as f:
                    f.write(b'\0' * (4 * 1024 * 1024))
        return 'zeroed the first 4 MiB of every segment\'s vector_storage-dense/vectors/chunk_0.mmap'
    if variant == 'collection_config_deleted':
        (coll / 'config.json').unlink()
        return 'deleted collections/memories/config.json'
    if variant == 'storage_deleted':
        shutil.rmtree(storage)
        return 'deleted data/qdrant_storage entirely'
    raise ValueError(variant)


def exp5_corrupted_index() -> dict:
    corpus = ROOT / 'exp5-corpus'
    shutil.rmtree(corpus, ignore_errors=True)
    write_corpus(corpus, small=10, large=2)
    result = {'name': 'exp5_corrupted_index', 'cases': {},
              'setup': f'ingest {corpus} (10 notes + 2 multi-chunk files) and store 10 memories via server.store '
                       '(fake embeddings); stop Qdrant gracefully; copy the data dir per variant and corrupt it',
              'action': 'start Qdrant; count; fetch every expected point; exact-text semantic search; status; new store; '
                        'snapshot integrity per source; restart Qdrant again; then the recovery paths: re-ingest, '
                        '`imprint restore --project relproj --to <out> --apply`'}
    base = Sandbox('exp5-base', 17750)
    boxes = [base]
    try:
        r = ingest(base, corpus, fake=True)
        stored = base.py(STORE_NOTES, fake_embed=True)
        stored_ids = stored['records'][0]['ids']
        rows = base.payloads(fields=('_mid', 'source')) or []
        expected = {r['_mid']: r['point'] for r in rows}
        file_mids = {r['_mid'] for r in rows if r.get('source')}
        base.stop_qdrant()
        wal = (base.data / 'wal.jsonl').read_text().splitlines()
        result['baseline'] = {'points': len(rows), 'file_chunks': len(file_mids), 'stored_memories': len(stored_ids),
                              'ingest_rc': r['rc'],
                              'imprint_wal_jsonl_keys': sorted({k for line in wal for k in json.loads(line)}),
                              'imprint_wal_has_content': any('content' in json.loads(line) for line in wal)}
        for variant in ('wal_deleted', 'segment_dir_deleted', 'payload_truncated', 'id_tracker_garbage',
                        'vectors_zeroed', 'collection_config_deleted', 'storage_deleted'):
            box = Sandbox(f'exp5-{variant}', 17750)
            boxes.append(box)
            shutil.rmtree(box.data)
            # cp keeps Qdrant's sparse preallocated files sparse (copytree would write them out in full).
            subprocess.run(['cp', '-a', '--sparse=always', str(base.data), str(box.data)], check=True)
            for stale in ('qdrant.pid', 'qdrant.log'):
                (box.data / stale).unlink(missing_ok=True)
            what = _corrupt(box.data / 'qdrant_storage', variant)
            try:
                result['cases'][variant] = _exp5_variant(box, base, corpus, variant, what, expected, stored_ids, file_mids)
            except Exception:
                import traceback
                result['cases'][variant] = {'corruption': what, 'verdict': 'ERROR', 'error': traceback.format_exc()[-1500:]}
            box.cleanup()
    finally:
        result['cleanup'] = [b.cleanup() for b in boxes]
    result['verdict'] = worst(*(c['verdict'] for c in result['cases'].values()))
    result['code_refs'] = ['imprint/vectorstore.py:114-140 (_ensure_collection creates an empty collection when the '
                           'name is missing: no check that one existed before)',
                           'imprint/vectorstore.py:287-294 (Imprint WAL logs ids only, swallows write errors)',
                           'imprint/source_snapshots.py:471-504 (integrity: per-source manifest vs points)',
                           'imprint/vectorstore.py:1227-1253 (get_source_states: manifest mismatch -> re-index)',
                           'imprint/cli_restore.py (files from snapshots; --notes from the journal, ADR 0392)',
                           'imprint/note_journal.py']
    return result


def _exp5_variant(box, base, corpus, variant, what, expected, stored_ids, file_mids) -> dict:
    start = box.start_qdrant(timeout=90)
    case = {'corruption': what, 'start_rc': start['rc'], 'start_s': start['seconds'],
            'start_error': start['stderr'][-500:] if start['rc'] else '',
            'qdrant_log_errors': [l[-300:] for l in box.log_tail(200).splitlines()
                                  if any(w in l for w in ('ERROR', 'WARN', 'panick', 'rror'))][-6:]}
    if start['rc'] == 0:
        case['collections'] = [c['name'] for c in box.http('GET', '/collections')['result']['collections']]
        # What `imprint doctor` says about the damage, before anything writes.
        doctor = box.py('from imprint import doctor, qdrant_runner\n'
                        'emit(check=list(doctor._collections_check(qdrant_runner.client(timeout=10))))',
                        fake_embed=True, timeout=60)
        case['doctor_collections'] = ((doctor['records'] or [{}])[0].get('check') or doctor['stderr'][-400:])
        present = set()
        with contextlib.suppress(Exception):
            got = box.http('POST', '/collections/memories/points',
                           {'ids': list(expected.values()), 'with_payload': ['_mid'], 'with_vector': False})
            present = {p['payload'].get('_mid') for p in got['result'] if p.get('payload')}
        case['count_before_probe'] = box.count()
        case['expected_points_present'] = len(present & set(expected))
        case['stored_memories_present'] = len(present & set(stored_ids))
        case['file_chunks_present'] = len(present & file_mids)
        probe = box.py(PROBE_INDEX, fake_embed=True, timeout=180)
        case['probe'] = probe['records'] or {'rc': probe['rc'], 'stderr': probe['stderr'][-800:]}
        st = box.py(STATE, fake_embed=True, timeout=180)
        case['snapshot_integrity_incomplete_sources'] = (sorted(st['records'][0]['incomplete']) if st['records']
                                                         else st['stderr'][-400:])
        # Restart once more: does it still load?
        box.stop_qdrant()
        again = box.start_qdrant(timeout=90)
        case['second_start_rc'] = again['rc']
        case['count_after_second_start'] = box.count()
        # Recovery paths.
        re = ingest(box, corpus, fake=True)
        case['reingest_rc'] = re['rc']
        case['reingest_tail'] = re['stdout'][-250:]
        case['reingest_stderr'] = re['stderr'][-600:]
        after = {r['_mid'] for r in (box.payloads(fields=('_mid',)) or [])}
        case['after_reingest_file_chunks_present'] = len(after & file_mids)
        case['after_reingest_stored_memories_present'] = len(after & set(stored_ids))
    out = box.dir / 'restored'
    res = box.py(f'from imprint import cli_restore\nrc = cli_restore.main(["--project", "relproj", "--to", {str(out)!r}, "--apply"])\nemit(rc=rc)',
                 fake_embed=True, timeout=180)
    restored = sorted(p.name for p in out.rglob('*') if p.is_file()) if out.exists() else []
    same = sum(1 for p in out.rglob('*') if p.is_file() and (corpus / p.name).exists()
               and (corpus / p.name).read_bytes() == p.read_bytes()) if out.exists() else 0
    case['restore_from_snapshots'] = {'rc': (res['records'] or [{}])[0].get('rc', res['rc']),
                                      'files_written': len(restored), 'byte_identical': same,
                                      'tail': res['stdout'][-200:]}
    notes = box.py(
        'from imprint import cli_restore\n'
        'result = cli_restore.restore_notes(apply=True)\n'
        'emit(result=result)\n',
        fake_embed=True, timeout=180)
    notes_result = (notes['records'] or [{}])[0].get('result') or {}
    case['restore_notes'] = notes_result if notes_result else {
        'error': notes['stderr'][-400:], 'rc': notes['rc']}
    after_notes = set()
    with contextlib.suppress(Exception):
        after_notes = {r['_mid'] for r in (box.payloads(fields=('_mid',)) or [])}
    if len(after_notes & set(stored_ids)) < len(stored_ids):
        # Documented recovery when the collection folder is damaged: set it
        # aside, let Imprint create an empty one, then restore --notes again.
        repair = box.py(
            'import shutil, time\n'
            'from pathlib import Path\n'
            'from imprint import cli_restore, config, qdrant_runner, vectorstore as vs\n'
            'qdrant_runner.stop()\n'
            'folder = qdrant_runner._storage_dir() / "collections" / config.collection_name()\n'
            'if folder.exists():\n'
            '    dest = folder.parents[2] / "qdrant_set_aside" / f"{folder.name}-{int(time.time())}"\n'
            '    dest.parent.mkdir(parents=True, exist_ok=True)\n'
            '    shutil.move(str(folder), str(dest))\n'
            '    moved = str(dest)\n'
            'else:\n'
            '    moved = None\n'
            'qdrant_runner.ensure_running()\n'
            'vs._collections_ready.clear()\n'
            'result = cli_restore.restore_notes(apply=True)\n'
            'emit(moved=moved, result=result)\n',
            fake_embed=True, timeout=180)
        repair_row = (repair['records'] or [{}])[0]
        case['restore_notes_after_set_aside'] = repair_row.get('result') or {
            'error': repair['stderr'][-400:], 'rc': repair['rc']}
        case['collection_set_aside'] = repair_row.get('moved')
        with contextlib.suppress(Exception):
            after_notes = {r['_mid'] for r in (box.payloads(fields=('_mid',)) or [])}
    case['stored_memories_present_after_notes_restore'] = len(after_notes & set(stored_ids))
    lost = len(stored_ids) - case['stored_memories_present_after_notes_restore']
    detected = bool(case.get('qdrant_log_errors')) or start['rc'] != 0 or bool(case.get('snapshot_integrity_incomplete_sources'))
    if start['rc'] != 0 and case.get('second_start_rc') is None and not case.get('collection_set_aside'):
        verdict = 'FAIL'  # Imprint cannot start at all
    elif lost:
        verdict = 'FAIL'
    elif not detected:
        verdict = 'FAIL'
    else:
        verdict = 'DEGRADED'
    case['stored_memories_lost_for_good'] = lost
    case['verdict'] = verdict
    return case


EXPERIMENTS.update(exp5=exp5_corrupted_index)


# ── 6. disk exhaustion ─────────────────────────────────────────────

DISK_STEPS = {
    'seed': '''
from imprint import qdrant_runner
qdrant_runner.ensure_running()
ids = [tool('store')(content=f'Seed note {i} written before the disk filled up.', project='rel') for i in range(5)]
emit(step='seed', stored=ids, ingest=tool('ingest_content')(content='Seed document. ' * 200, name='seed-doc'),
     fact=tool('kg_edit')(op='add', subject='disk', predicate='state', object='roomy'))
st = os.statvfs(os.environ['IMPRINT_DATA_DIR']); emit(step='seed', free_mib=round(st.f_bavail * st.f_frsize / 2**20, 1))
''',
    'fill': '''
leave = int(os.environ['REL_LEAVE'])
st = os.statvfs(os.environ['IMPRINT_DATA_DIR'])
free = st.f_bavail * st.f_frsize
with open(os.path.join(os.environ['IMPRINT_DATA_DIR'], 'filler'), 'wb') as f:
    remaining = max(0, free - leave)
    while remaining:
        n = min(remaining, 1 << 20); f.write(b'\\0' * n); remaining -= n
st = os.statvfs(os.environ['IMPRINT_DATA_DIR'])
emit(step='fill', free_kib=round(st.f_bavail * st.f_frsize / 1024, 1))
''',
    'full': '''
import traceback
from imprint import qdrant_runner
acked, attempts, streak = [], [], 0
for i in range(400):
    t0 = time.time()
    try:
        out = tool('store')(content=f'Disk pressure note {i}: ' + ('lorem ipsum dolor %d ' % i) * 700, project='rel')
        ok = out.startswith('Stored')
        if ok: acked.append(out.split('[')[1].split(']')[0])
        attempts.append({'i': i, 'ok': ok, 's': round(time.time() - t0, 2), 'out': out[:200]})
        streak = 0 if ok else streak + 1
    except BaseException as e:
        attempts.append({'i': i, 'ok': False, 's': round(time.time() - t0, 2), 'error': f'{type(e).__name__}: {e}'[:400]})
        streak += 1
    if streak >= 4: break
json.dump(acked, open(os.environ['REL_ACKED'] + '.' + os.environ.get('REL_STEP', 'full'), 'w'))
emit(step=os.environ.get('REL_STEP', 'full'), acked=len(acked), attempts=len(attempts), first_failures=[a for a in attempts if not a['ok']][:4],
     last_ok=[a for a in attempts if a['ok']][-1:], qdrant_running=qdrant_runner.is_running())
def attempt(name, fn):
    t0 = time.time()
    try:
        out = str(fn())[:300]; emit(step=os.environ.get('REL_STEP', 'full'), call=name, ok=True, s=round(time.time() - t0, 2), out=out)
    except BaseException as e:
        emit(step=os.environ.get('REL_STEP', 'full'), call=name, ok=False, s=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:400])
attempt('search', lambda: [r['id'] for r in __import__('imprint.server').server.search_rows('disk pressure', workspace='default')][:3])
attempt('status', lambda: tool('status')())
attempt('kg_edit', lambda: tool('kg_edit')(op='add', subject='disk', predicate='state', object='full'))
attempt('ingest_content', lambda: tool('ingest_content')(content='A document while the disk is full. ' * 300, name='full-doc'))
st = os.statvfs(os.environ['IMPRINT_DATA_DIR'])
emit(step=os.environ.get('REL_STEP', 'full'), free_kib=round(st.f_bavail * st.f_frsize / 1024, 1))
''',
    'recover': '''
import glob
from imprint import qdrant_runner, vectorstore as vs
t0 = time.time()
was = qdrant_runner.is_running()
def attempt(name, fn):
    t0 = time.time()
    try:
        out = str(fn())[:300]; emit(step='recover', call=name, ok=True, s=round(time.time() - t0, 2), out=out)
    except BaseException as e:
        emit(step='recover', call=name, ok=False, s=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:400])
attempt('store', lambda: tool('store')(content='First note after space was freed.', project='rel'))
attempt('search', lambda: [r['id'] for r in __import__('imprint.server').server.search_rows('space was freed', workspace='default')][:3])
attempt('kg_edit', lambda: tool('kg_edit')(op='add', subject='disk', predicate='state', object='recovered'))
acked = [i for f in glob.glob(os.environ['REL_ACKED'] + '.*') for i in json.load(open(f))]
present = list(vs.retrieve_payloads(acked, ['_mid'])) if acked else []
import sqlite3, glob
checks = {}
for db in sorted(glob.glob(os.path.join(os.environ['IMPRINT_DATA_DIR'], '*.sqlite3'))):
    try:
        checks[os.path.basename(db)] = sqlite3.connect(db).execute('PRAGMA integrity_check').fetchone()[0]
    except Exception as e:
        checks[os.path.basename(db)] = f'{type(e).__name__}: {e}'
facts = [f['object'] for f in __import__('imprint.imprint_graph').imprint_graph.query(subject='disk', limit=20)]
emit(step='recover', sqlite_integrity=checks, facts=facts)
emit(step='recover', qdrant_was_running=was, acked=len(acked), acked_present=len(present),
     count=vs._get_client().count(vs._resolve_collection(), exact=True).count)
''',
    'stop': '''
from imprint import qdrant_runner
emit(step='stop', stopped=qdrant_runner.stop())
''',
}


def exp6_disk_exhaustion() -> dict:
    from .common import PRELUDE, SHARED
    result = {'name': 'exp6_disk_exhaustion', 'cases': {}}
    box = Sandbox('exp6-tmpfs', 17760)
    boxes = [box]
    try:
        steps = box.dir / 'steps'
        steps.mkdir()
        for name, code in DISK_STEPS.items():
            (steps / f'{name}.py').write_text(PRELUDE + code)
        acked = box.dir / 'acked.json'
        size = '400m'
        script = f'''set -u
mount -t tmpfs -o size={size} none "$IMPRINT_DATA_DIR" || exit 9
ln -s {SHARED}/models "$IMPRINT_DATA_DIR/models"; ln -s {SHARED}/qdrant-bin "$IMPRINT_DATA_DIR/qdrant-bin"
for step in seed fill full; do {PYTHON} {steps}/$step.py; echo "STEP-RC $step $?"; done
# Phase 2: no space at all. SQLite writes, snapshot writes and an MCP server start.
dd if=/dev/zero of="$IMPRINT_DATA_DIR/filler2" bs=64k 2>/dev/null; echo "FILLED-TO-ZERO"
REL_STEP=zero {PYTHON} {steps}/full.py; echo "STEP-RC zero $?"
timeout 60 {PYTHON} -m imprint < /dev/null > /dev/null 2> {box.dir}/mcp-start-full.err; echo "STEP-RC mcp-start-on-full-disk $?"
rm -f "$IMPRINT_DATA_DIR/filler" "$IMPRINT_DATA_DIR/filler2"; echo "FILLER-REMOVED"
{PYTHON} {steps}/recover.py; echo "STEP-RC recover $?"
{PYTHON} {steps}/stop.py; echo "STEP-RC stop $?"
'''
        env = box.env(fake_embed=True, REL_LEAVE=str(2 * 1024 * 1024), REL_ACKED=str(acked))
        started = now()
        proc = subprocess.run(['unshare', '-rm', 'bash', '-c', script], env=env, cwd=box.cwd,
                              capture_output=True, timeout=1500, start_new_session=True)
        r = Sandbox._result(proc.returncode, proc.stdout, proc.stderr, now() - started)
        lines = proc.stdout.decode('utf-8', 'replace').splitlines()
        case = {'setup': f'unshare -rm: data dir on a {size} tmpfs (real ENOSPC); seed 5 notes, a document and a fact; '
                         'fill the disk to 2 MiB free',
                'action': 'store ~15 KB notes until 4 failures in a row; search/status/kg_edit/ingest_content while '
                          'full; free the space; a new process stores, searches and checks every acknowledged note',
                'records': r['records'], 'step_rcs': [l for l in lines if l.startswith('STEP-RC')],
                'mcp_start_on_full_disk_stderr': trim((box.dir / 'mcp-start-full.err').read_text(errors='replace')
                                                      if (box.dir / 'mcp-start-full.err').exists() else '', 1200),
                'stderr_tail': r['stderr'][-1500:], 'seconds': r['seconds']}
        logs = sorted(box.dir.glob('qdrant*.log'))
        case['qdrant_processes_left'] = box.qdrant_pids()
        rec = [x for x in r['records'] if x.get('step') == 'recover' and 'acked' in x]
        full = [x for x in r['records'] if x.get('step') in ('full', 'zero') and 'acked' in x]
        if rec and full:
            lost = rec[0]['acked'] - rec[0]['acked_present']
            recovered = all(x['ok'] for x in r['records'] if x.get('step') == 'recover' and 'call' in x)
            case['acknowledged_but_missing_after_recovery'] = lost
            raw = any('UnexpectedResponse' in json.dumps(x) for x in r['records'])
            case['errors_are_raw_qdrant_responses'] = raw
            case['verdict'] = 'FAIL' if lost else ('DEGRADED' if (raw or not recovered) else 'OK')
        else:
            case['verdict'] = 'ERROR'
        result['cases']['A_tmpfs_enospc'] = case

        # B. RLIMIT_FSIZE (ulimit -f): Qdrant inherits it from the process that spawns it.
        box = Sandbox('exp6-fsize', 17762)
        boxes.append(box)
        limit = 8 * 1024 * 1024

        def limited():
            resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
        r1 = box.py('''
def attempt(name, fn):
    t0 = time.time()
    try:
        out = str(fn())[:300]; emit(call=name, ok=True, s=round(time.time() - t0, 2), out=out)
    except BaseException as e:
        emit(call=name, ok=False, s=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:400])
attempt('store', lambda: tool('store')(content='A note under ulimit -f 8 MiB.', project='rel'))
attempt('store_again', lambda: tool('store')(content='A second note under ulimit -f 8 MiB.', project='rel'))
from imprint import qdrant_runner
emit(qdrant_running=qdrant_runner.is_running())
''', fake_embed=True, preexec=limited, timeout=300)
        log1 = box.log_tail(15)
        alive1 = box.qdrant_pids()
        r2 = box.py('''
def attempt(name, fn):
    t0 = time.time()
    try:
        out = str(fn())[:300]; emit(call=name, ok=True, s=round(time.time() - t0, 2), out=out)
    except BaseException as e:
        emit(call=name, ok=False, s=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:400])
attempt('store', lambda: tool('store')(content='A note once the limit is lifted.', project='rel'))
attempt('status', lambda: tool('status')())
''', fake_embed=True, timeout=300)
        case_b = {'setup': 'fresh data dir; the storing process runs under RLIMIT_FSIZE=8 MiB (ulimit -f 8192), '
                           'so the Qdrant it spawns inherits the limit',
                  'limited_run': r1['records'] or {'rc': r1['rc'], 'stderr': r1['stderr'][-600:]},
                  'qdrant_alive_after_limited_run': alive1, 'qdrant_log_tail_limited': log1,
                  'unlimited_run': r2['records'] or {'rc': r2['rc'], 'stderr': r2['stderr'][-600:]},
                  'qdrant_log_tail_after': box.log_tail(8)}
        ok2 = all(c.get('ok') for c in r2['records'] if 'call' in c) if r2['records'] else False
        case_b['verdict'] = 'DEGRADED' if ok2 else 'FAIL'
        result['cases']['B_rlimit_fsize'] = case_b
    finally:
        result['cleanup'] = [b.cleanup() for b in boxes]
    result['verdict'] = worst(*(c['verdict'] for c in result['cases'].values()))
    return result


EXPERIMENTS.update(exp6=exp6_disk_exhaustion)


# ── 7. concurrent writers ──────────────────────────────────────────

WRITER = '''
from imprint import vectorstore as vs
go = os.environ['REL_GO']
while not os.path.exists(go):
    time.sleep(0.005)
ids, errors = [], []
for i in range(int(os.environ.get('REL_N', '20'))):
    content = os.environ['REL_TEMPLATE'].format(i=i)
    try:
        ids.append(vs.store(content=content, project='rel', type='finding'))
    except BaseException as e:
        errors.append(f'{type(e).__name__}: {e}'[:300])
emit(writer=os.environ['REL_WHO'], ids=ids, errors=errors)
'''

REPLACER = '''
go = os.environ['REL_GO']
while not os.path.exists(go):
    time.sleep(0.002)
emit(who=os.environ['REL_WHO'], out=tool('ingest_content')(content=os.environ['REL_BLOB'], name='shared-doc', project='rel'))
'''


def _race(box: Sandbox, code: str, envs: list[dict], fake: bool = True, timeout: float = 300) -> list[dict]:
    go = box.dir / f'go-{time.time_ns()}'
    procs = [box.popen(code, env=box.env(fake_embed=fake, REL_GO=str(go), **e)) for e in envs]
    time.sleep(1.5)  # let both import and spin
    go.touch()
    outs = []
    for p in procs:
        try:
            o, e = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            box.kill(p)
            o, e = p.communicate()
        outs.append(Sandbox._result(p.returncode, o, e, 0))
    return outs


def exp7_concurrent_writers() -> dict:
    result = {'name': 'exp7_concurrent_writers', 'cases': {}}
    boxes = []
    try:
        # A. Cold start: no Qdrant, no collection; two writers x 20 distinct notes at once.
        box = Sandbox('exp7-distinct', 17770); boxes.append(box)
        outs = _race(box, WRITER, [dict(REL_WHO='A', REL_TEMPLATE='Writer A note {i}: distinct finding about concurrency.'),
                                   dict(REL_WHO='B', REL_TEMPLATE='Writer B note {i}: distinct finding about concurrency.')])
        ids = [i for o in outs for r in o['records'] for i in r['ids']]
        errs = [x for o in outs for r in o['records'] for x in r['errors']] + [o['stderr'][-300:] for o in outs if o['rc']]
        summ = index_summary(box)
        log = box.log_tail(300)
        case = {'setup': 'fresh data dir, Qdrant not running: both writers trigger ensure_running and collection creation',
                'acked': len(ids), 'distinct_acked': len(set(ids)), 'errors': errs[:4], 'points': summ['points'],
                'distinct_mids': summ['distinct_mids'], 'all_acked_present': set(ids) <= set(summ['mids']),
                'qdrant_processes': len(box.qdrant_pids()),
                'second_spawn_signs_in_log': sum(1 for l in log.splitlines() if 'already in use' in l)}
        wal = box.data / 'wal.jsonl'
        lines = wal.read_text().splitlines() if wal.exists() else []
        bad = 0
        for l in lines:
            try:
                json.loads(l)
            except ValueError:
                bad += 1
        case['imprint_wal_lines'] = len(lines)
        case['imprint_wal_unparseable_lines'] = bad
        case['verdict'] = 'OK' if (len(ids) == 40 and summ['points'] == 40 and case['all_acked_present'] and not errs) else 'FAIL'
        result['cases']['A_two_writers_distinct_cold_start'] = case

        # B. Same 20 notes from both writers at once.
        outs = _race(box, WRITER, [dict(REL_WHO='A', REL_TEMPLATE='Shared note {i}: both writers send this.'),
                                   dict(REL_WHO='B', REL_TEMPLATE='Shared note {i}: both writers send this.')])
        a, b = (o['records'][0]['ids'] if o['records'] else [] for o in outs)
        summ = index_summary(box)
        case = {'same_ids_returned': a == b, 'acked_each': [len(a), len(b)], 'points_now': summ['points'],
                'expected_points': 60, 'duplicate_positions': summ['duplicate_positions']}
        case['verdict'] = 'OK' if (a == b and summ['points'] == 60) else 'FAIL'
        result['cases']['B_two_writers_identical_notes'] = case

        # C. Identical note twice, sequentially, through the MCP tool function.
        r = box.py('''
from imprint import vectorstore as vs
c0 = vs._get_client().count('memories', exact=True).count
a = tool('store')(content='Idempotency probe: the same note twice.', project='rel', type='finding')
b = tool('store')(content='Idempotency probe: the same note twice.', project='rel', type='finding')
c = tool('store')(content='Idempotency probe: the same note twice.', project='rel', type='decision')
d = tool('store')(content='  Idempotency probe: the same note twice.\\n', project='rel', type='finding')
e = tool('store')(content='Idempotency probe: the same note twice.', project='other', type='finding')
emit(first=a, second=b, other_type=c, whitespace=d, other_project=e, added=vs._get_client().count('memories', exact=True).count - c0)
''', fake_embed=True)
        rec = r['records'][0] if r['records'] else {'stderr': r['stderr']}
        rec['verdict'] = 'OK' if rec.get('first') == rec.get('second') and rec.get('added') in (1, 2) else 'FAIL'
        result['cases']['C_identical_note_sequential'] = rec

        # D. Two processes replace the same ingest_content source at once (no queue lock on this path).
        trials = []
        for t in range(6):
            blob_a = '\n\n'.join(f'Version A trial {t} paragraph {j}. ' + 'alpha words ' * 300 for j in range(6))
            blob_b = '\n\n'.join(f'Version B trial {t} paragraph {j}. ' + 'beta words ' * 300 for j in range(6))
            outs = _race(box, REPLACER, [dict(REL_WHO='A', REL_BLOB=blob_a), dict(REL_WHO='B', REL_BLOB=blob_b)])
            rows = [r for r in (box.payloads(fields=('_mid', 'source', 'content', 'chunk_index')) or [])
                    if r.get('source') == 'shared-doc']
            versions = Counter('A' if f'Version A trial {t}' in (r.get('content') or '') else
                               'B' if f'Version B trial {t}' in (r.get('content') or '') else 'old' for r in rows)
            st = box.py(STATE, fake_embed=True)
            inc = st['records'][0]['incomplete'] if st['records'] else st['stderr'][-300:]
            trials.append({'outputs': [o['records'][0]['out'] if o['records'] else o['stderr'][-200:] for o in outs],
                           'chunks_by_version': dict(versions),
                           'snapshot_manifest_mismatch': inc.get('shared-doc') if isinstance(inc, dict) else inc})
        mixed = sum(1 for t in trials if len([k for k in t['chunks_by_version'] if k != 'old']) > 1 or 'old' in t['chunks_by_version'])
        empty = sum(1 for t in trials if not t['chunks_by_version'])
        mismatch = sum(1 for t in trials if t['snapshot_manifest_mismatch'])
        result['cases']['D_concurrent_replace_same_source'] = {
            'setup': 'two processes call ingest_content(name="shared-doc") with different 6-paragraph blobs at the same instant; 6 trials',
            'trials': trials, 'trials_mixed_versions': mixed, 'trials_source_emptied': empty,
            'trials_snapshot_mismatch': mismatch,
            'verdict': 'FAIL' if (mixed or empty or mismatch) else 'OK'}
    finally:
        result['cleanup'] = [b.cleanup() for b in boxes]
    result['verdict'] = worst(*(c['verdict'] for c in result['cases'].values()))
    result['code_refs'] = ['imprint/vectorstore.py:280-284 (point id = uuid5 of the content id: upserts are idempotent)',
                           'imprint/vectorstore.py:655-727 (replace_source: upsert new, then delete everything else '
                           'of the source; no lock)', 'imprint/server.py:1143-1226 (ingest_content takes no queue lock)',
                           'imprint/qdrant_runner.py:285-294 + 297-304 (start and collection-creation locks)']
    return result


EXPERIMENTS.update(exp7=exp7_concurrent_writers)


# ── 8. large inputs ────────────────────────────────────────────────

LARGE_REAL = '''
import resource
from imprint import server, embeddings
def rss(): return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
def attempt(name, fn):
    t0 = time.time()
    try:
        out = fn(); emit(call=name, ok=True, s=round(time.time() - t0, 2), out=str(out)[:240], peak_rss_mib=rss())
    except BaseException as e:
        emit(call=name, ok=False, s=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:300], peak_rss_mib=rss())
base = 'Large memory sentence number {} explains a decision and its reasons in plain words. '
text = ''.join(base.format(i) for i in range(400))
attempt('warm_up_store', lambda: tool('store')(content='warm up the model', project='rel'))
attempt('store_20000_chars', lambda: tool('store')(content=text[:20000], project='rel'))
attempt('store_20001_chars', lambda: tool('store')(content=text[:20001], project='rel'))
attempt('store_19995_plus_title_and_evidence', lambda: tool('store')(content=text[:19995], title='Headline', evidence='a file', project='rel'))
q = ''.join(base.format(i) for i in range(60))
attempt('search_4000_chars', lambda: len(server.search_rows(q[:4000], workspace='default')))
attempt('search_4001_chars', lambda: server.search_rows(q[:4001], workspace='default'))
attempt('ingest_content_20MB', lambda: tool('ingest_content')(content='z' * 20_000_000, name='big'))
chunks = [(base.format(k) * 80)[:6000] for k in range(4)]
t0 = time.time(); embeddings.embed_documents_batch(chunks)
emit(call='embed_4_chunks_of_6000_chars', s=round(time.time() - t0, 2))
'''

LARGE_FAKE = '''
import resource
from imprint import server
def rss(): return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
def attempt(name, fn):
    t0 = time.time()
    try:
        out = fn(); emit(call=name, ok=True, s=round(time.time() - t0, 2), out=str(out)[:240], peak_rss_mib=rss())
    except BaseException as e:
        emit(call=name, ok=False, s=round(time.time() - t0, 2), error=f'{type(e).__name__}: {e}'[:300], peak_rss_mib=rss())
emit(call='baseline', peak_rss_mib=rss())
para = lambda j: f'Paragraph {j} of the large document. ' + ' '.join(f'word{(j * 37 + k) % 997}' for k in range(120))
prose = '\\n\\n'.join(para(j) for j in range(1400))[:1_000_000]
attempt('ingest_content_1M_prose', lambda: tool('ingest_content')(content=prose, name='prose-1m'))
attempt('ingest_content_1M_prose_again_same_name', lambda: tool('ingest_content')(content=prose, name='prose-1m'))
attempt('ingest_content_1M_no_whitespace', lambda: tool('ingest_content')(content='q' * 1_000_000, name='blob-1m'))
attempt('ingest_content_1M_json', lambda: tool('ingest_content')(content=json.dumps([{'k': i, 'v': 'x' * 40} for i in range(19000)])[:999_000] + ']', name='json-1m', format='json'))
attempt('ingest_content_1000001', lambda: tool('ingest_content')(content='a' * 1_000_001, name='over'))
from imprint import vectorstore as vs
emit(call='points', count=vs._get_client().count('memories', exact=True).count)
'''


def exp8_large_inputs() -> dict:
    result = {'name': 'exp8_large_inputs', 'cases': {}}
    box = Sandbox('exp8', 17780)
    try:
        r = box.py(LARGE_REAL, timeout=900)
        result['cases']['A_in_process_real_embeddings'] = r['records'] or {'rc': r['rc'], 'stderr': r['stderr'][-800:]}
        r = box.py(LARGE_FAKE, fake_embed=True, timeout=1200)
        result['cases']['B_in_process_fake_embeddings'] = r['records'] or {'rc': r['rc'], 'stderr': r['stderr'][-800:]}
        m = McpClient(box, fake_embed=True)
        try:
            m.initialize()
            base_rss = rss_mib(m.proc.pid)
            calls = {
                'store_20001_chars': m.call('store', {'content': 'y' * 20001}),
                'search_4001_chars': m.call('search', {'query': 'q ' * 2001}),
                'ingest_content_20MB': m.call('ingest_content', {'content': 'z' * 20_000_000, 'name': 'big'}, timeout=300),
                'ingest_content_100MB': m.call('ingest_content', {'content': 'z' * 100_000_000, 'name': 'bigger'}, timeout=600),
            }
            calls['status_after'] = m.call('status', {})
            case = {'server_rss_mib_before': base_rss, 'server_rss_mib_after': rss_mib(m.proc.pid), 'calls': calls,
                    'server_alive': m.proc.poll() is None}
        finally:
            m.close()
        case['stderr_tail'] = m.stderr_tail(600)
        result['cases']['C_over_mcp_stdio'] = case
    finally:
        result['cleanup'] = box.cleanup()
    a = {c['call']: c for c in result['cases']['A_in_process_real_embeddings'] if isinstance(c, dict) and 'call' in c} \
        if isinstance(result['cases']['A_in_process_real_embeddings'], list) else {}
    c = result['cases']['C_over_mcp_stdio']['calls']
    rejected = (not a.get('store_20001_chars', {}).get('out', '').startswith('Stored')
                and not a.get('search_4001_chars', {}).get('ok', True) and c['ingest_content_20MB']['is_error'] is not None)
    result['verdict'] = 'OK' if rejected and result['cases']['C_over_mcp_stdio']['server_alive'] else 'DEGRADED'
    result['code_refs'] = ['imprint/server.py:877-920 (store: 20,000-char limit, checked after title/evidence are joined)',
                           'imprint/server.py:624-632 + vectorstore.py:976-977 (4,000-char query limit)',
                           'imprint/server.py:1143-1173 (ingest_content: 1,000,000-char limit, no schema maxLength)']
    return result


# ── 9. interrupted Qdrant start ────────────────────────────────────

def _wait_file(path: Path, timeout: float = 30) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists() and path.read_text().strip():
            return True
        time.sleep(0.005)
    return False


def exp9_interrupted_start() -> dict:
    result = {'name': 'exp9_interrupted_start', 'cases': {}}
    boxes, helpers = [], []
    start_code = 'from imprint import qdrant_runner\nt0 = time.time()\nqdrant_runner.ensure_running()\nemit(s=round(time.time() - t0, 2))'
    try:
        # A. The starting process dies right after spawning the daemon.
        box = Sandbox('exp9-parent-killed', 17790); boxes.append(box)
        p = box.popen(start_code)
        _wait_file(box.data / 'qdrant.pid')
        box.kill(p); p.wait(timeout=10)
        orphan = box.qdrant_pids()
        time.sleep(3)
        nxt = box.py(start_code)
        case = {'orphan_daemons_after_kill': len(orphan), 'orphan_ready_after_3s': box.ready(),
                'next_start': nxt['records'] or nxt['stderr'][-400:], 'daemons_after_next_start': len(box.qdrant_pids()),
                'lock_files': lock_files(box)}
        case['verdict'] = 'OK' if case['daemons_after_next_start'] == 1 and nxt['rc'] == 0 else 'FAIL'
        result['cases']['A_starter_killed_after_spawn'] = case
        box.stop_qdrant()

        # B. Starter and daemon both killed mid-start, on a store that holds data.
        box = Sandbox('exp9-both-killed', 17792); boxes.append(box)
        seeded = box.py(STORE_NOTES, fake_embed=True, env=box.env(fake_embed=True, REL_N=5))
        ids = seeded['records'][0]['ids']
        box.stop_qdrant()
        trials = []
        for delay in (0.0, 0.15, 0.4):
            (box.data / 'qdrant.pid').unlink(missing_ok=True)
            p = box.popen(start_code)
            _wait_file(box.data / 'qdrant.pid')
            time.sleep(delay)
            daemon = int((box.data / 'qdrant.pid').read_text())
            box.kill(p)
            if daemon in box.qdrant_pids():
                os.kill(daemon, signal.SIGKILL)
            p.wait(timeout=10)
            _wait_dead(daemon)
            nxt = box.py(start_code + '\nfrom imprint import vectorstore as vs\nemit(present=len(list(vs.retrieve_payloads(' + repr(ids) + ', ["_mid"]))))',
                         fake_embed=True)
            trials.append({'kill_after_spawn_s': delay, 'stale_pid_file': daemon,
                           'next_start': nxt['records'] or nxt['stderr'][-400:], 'daemons': len(box.qdrant_pids())})
            box.stop_qdrant()
        ok = all(t['daemons'] == 1 or (isinstance(t['next_start'], list) and t['next_start'][-1].get('present') == 5)
                 for t in trials)
        result['cases']['B_starter_and_daemon_killed_mid_start'] = {
            'trials': trials, 'notes_seeded': len(ids),
            'verdict': 'OK' if ok and all(isinstance(t['next_start'], list) and t['next_start'][-1].get('present') == 5 for t in trials) else 'FAIL'}

        # C. A stale qdrant.pid whose PID now belongs to an unrelated process (PID reuse).
        box = Sandbox('exp9-pid-reuse', 17794); boxes.append(box)
        victim = subprocess.Popen(['sleep', '600'], start_new_session=True)
        helpers.append(victim)
        (box.data / 'qdrant.pid').write_text(str(victim.pid))
        r = box.py('from imprint import qdrant_runner\nemit(status=qdrant_runner.status())\nemit(stop=qdrant_runner.stop())')
        time.sleep(0.5)
        case = {'setup': 'Qdrant not running; data/qdrant.pid names an unrelated live process (`sleep 600` we started)',
                'records': r['records'], 'victim_returncode': victim.poll(),
                'victim_killed_by_imprint_stop': victim.poll() == -signal.SIGTERM}
        case['verdict'] = 'FAIL' if case['victim_killed_by_imprint_stop'] else 'OK'
        result['cases']['C_stale_pid_reused_then_stop'] = case

        # D. A process holding qdrant-start.lock is stopped (Ctrl-Z) mid-start.
        box = Sandbox('exp9-lock-held', 17796); boxes.append(box)
        holder = box.popen('''
import signal
from imprint import qdrant_runner
with qdrant_runner._exclusive("qdrant-start.lock", "start Qdrant"):
    emit(holding=True)
    os.kill(os.getpid(), signal.SIGSTOP)
    time.sleep(600)
''')
        _wait_file(box.data / 'qdrant-start.lock', 10)
        time.sleep(2)
        waiter = box.py('''
from imprint import qdrant_runner
t0 = time.time()
try:
    qdrant_runner.ensure_running(); emit(ok=True, s=round(time.time() - t0, 1))
except BaseException as e:
    emit(ok=False, s=round(time.time() - t0, 1), error=f'{type(e).__name__}: {e}')
''', timeout=400)
        box.kill(holder)
        holder.wait(timeout=10)
        after = box.py(start_code)
        result['cases']['D_start_lock_held_by_stopped_process'] = {
            'setup': 'one process holds data/qdrant-start.lock and is SIGSTOPped (like Ctrl-Z); Qdrant is down',
            'waiter': waiter['records'] or waiter['stderr'][-400:], 'after_holder_killed': after['records'] or after['stderr'][-300:],
            # A waiter cannot take a lock a stopped process holds; it should say so at once.
            'verdict': ('OK' if waiter['records'] and not waiter['records'][0]['ok'] and waiter['records'][0]['s'] < 10
                        and 'is stopped' in waiter['records'][0]['error'] and after['rc'] == 0
                        else 'DEGRADED' if waiter['records'] and not waiter['records'][0]['ok'] and after['rc'] == 0
                        else 'FAIL')}
    finally:
        for h in helpers:
            with contextlib.suppress(Exception):
                h.kill(); h.wait(timeout=5)
        result['cleanup'] = [b.cleanup() for b in boxes]
    result['verdict'] = worst(*(c['verdict'] for c in result['cases'].values()))
    result['code_refs'] = ['imprint/qdrant_runner.py:348-359 (stale pid file cleared only when that PID is dead)',
                           'imprint/qdrant_runner.py _exclusive (180 s wait; a stopped holder named after about 2 s)']
    return result


EXPERIMENTS.update(exp8=exp8_large_inputs, exp9=exp9_interrupted_start)
