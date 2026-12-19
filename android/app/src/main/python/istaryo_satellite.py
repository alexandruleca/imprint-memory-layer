"""The Android spike's bridge to Istaryo's Python sync core (T-cx0ya).

Kotlin calls these functions through Chaquopy. They run the same session
code as a laptop (``imprint.sync_ws``, ``imprint.sync_pairs``) with the
throwaway satellite flag on, so the phone keeps only the Board, Notes and
the other small datasets. Every step logs one ``ISTARYO`` line with a
wall-clock timestamp; the spike's measurements read them from logcat.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
import time

_state = {'workspace': 'default', 'worker': None, 'ready_at': None, 'started_at': time.time()}


def log(event: str, **fields) -> None:
    """One line for logcat (Chaquopy sends stdout to the ``python.stdout`` tag)."""
    print(f"ISTARYO {time.time():.3f} {event} {json.dumps(fields, default=str, sort_keys=True)}", flush=True)


def setup(files_dir: str, workspace: str = 'default') -> dict:
    """Point Istaryo at the app's private storage and turn the satellite on.

    Must run before anything imports ``imprint``: its config reads the data
    directory when it is first imported."""
    started = time.time()
    os.environ['IMPRINT_DATA_DIR'] = os.path.join(files_dir, 'istaryo')
    # IMPRINT_SATELLITE is the spike's throwaway switch; IMPRINT_SYNC_SATELLITE
    # is sync.satellite, the real one of ADR 0508 on the Feature branch.
    os.environ['IMPRINT_SATELLITE'] = '1'
    os.environ['IMPRINT_SYNC_SATELLITE'] = '1'
    os.environ.setdefault('USER', 'android')
    os.environ.setdefault('HOME', files_dir)
    _state['workspace'] = workspace
    from imprint import config, sync_pairs, sync_ws  # noqa: F401  (the import cost is part of start-up)
    identity = sync_ws.get_device_identity()
    _state['ready_at'] = time.time()
    log('python_ready', seconds=round(_state['ready_at'] - started, 3), fingerprint=identity['fingerprint'],
        data_dir=os.environ['IMPRINT_DATA_DIR'], pairs=len(sync_pairs.pairs()))
    return {'fingerprint': identity['fingerprint'], 'pairs': len(sync_pairs.pairs())}


def pair(code: str, workspace: str | None = None) -> str:
    """Join a laptop's ``istaryo sync serve --remember`` session two-way and
    pair with it. The spike accepts the send confirmation itself; the app
    will ask the person. Returns the pairing's id or raises."""
    from imprint import sync_ws
    workspace = workspace or _state['workspace']
    relay, room, pin = sync_ws.parse_code(code)
    log('pair_start', relay=str(relay), workspace=workspace)

    async def run() -> str:
        sid, pair_id, errors = None, None, []
        session = sync_ws.receive_session(relay, room, pin, workspace, sync_ws.SyncPolicy.parse('both'), remember=True)
        async for event in session:
            kind = event['type']
            if kind == 'session':
                sid = event['session_id']
            elif kind == 'confirm_push':
                log('confirm_push', hostname=event.get('hostname'), fingerprint=event.get('fingerprint'))
                sync_ws.submit_approval(sid, 'accept')
            elif kind == 'paired':
                pair_id = event['pair_id']
            elif kind in ('error', 'warning'):
                errors.append(event.get('message'))
            if kind != 'progress':
                log('pair_event', type=kind, **{k: v for k, v in event.items() if k in ('status', 'message', 'pull', 'push')})
        if not pair_id:
            raise RuntimeError('; '.join(filter(None, errors)) or 'pairing did not complete')
        return pair_id

    pair_id = asyncio.run(run())
    log('paired', pair_id=pair_id)
    return pair_id


def _logged_attempts(sync_pairs) -> None:
    """Log each paired exchange the worker runs, with how long it took: the
    spike's timings come from these lines."""
    if getattr(sync_pairs._attempt, 'logged', False):
        return
    attempt = sync_pairs._attempt

    async def logged(pair):
        began, cpu = time.time(), time.process_time()
        log('exchange_start', pair=pair['id'][:8])
        try:
            await attempt(pair)
        except BaseException as error:
            log('exchange_failed', pair=pair['id'][:8], seconds=round(time.time() - began, 3), error=str(error)[:200],
                kind=type(error).__name__, cpu_s=round(time.process_time() - cpu, 3), rss_kb=rss_kb())
            raise
        record = sync_pairs.get(pair['id'])
        synced = (record.get('last_sync') or 0) >= began
        log('exchange_done', pair=pair['id'][:8], seconds=round(time.time() - began, 3),
            since_start=round(time.time() - _state['started_at'], 3), changed=synced,
            result=record.get('last_result') if synced else None, cpu_s=round(time.process_time() - cpu, 3),
            rss_kb=rss_kb())

    logged.logged = True
    sync_pairs._attempt = logged


def start_worker() -> None:
    """Run the paired-sync worker (``imprint.sync_pairs.run``) on a thread:
    an exchange with each paired laptop about once a minute."""
    if _state['worker'] is not None:
        return
    from imprint import sync_pairs
    _logged_attempts(sync_pairs)

    def run() -> None:
        try:
            asyncio.run(sync_pairs.run())
        except Exception as error:
            log('worker_died', error=repr(error))

    worker = threading.Thread(target=run, name='istaryo-sync', daemon=True)
    worker.start()
    _state['worker'] = worker
    log('worker_started')


def exchange_now() -> None:
    """Ask the worker to exchange at once (as the Dispatcher does, ADR 0224)."""
    from imprint import sync_pairs
    sync_pairs.request_exchange()
    log('exchange_requested')


def create_task(title: str) -> str:
    """Put a Task on the paired workspace's Board, made on the phone."""
    from imprint import tasks
    task = tasks.create(title, project='android-spike', description='Created on the Android spike app.',
                        workspace=_state['workspace'])
    log('task_created', id=task.get('id'), title=title)
    exchange_now()
    return task.get('id')


def summary() -> str:
    """What the screen shows: pairings, the Board and the Notes."""
    from imprint import person_notes, sync_pairs, tasks
    ws = _state['workspace']
    lines = []
    for record in sync_pairs.pairs(public=True):
        peer = record.get('peer') or {}
        lines.append(f"Paired with {peer.get('hostname')} ({peer.get('fingerprint')}) ws={record.get('remote_workspace')}"
                     f" last_sync={_when(record.get('last_sync'))} error={record.get('last_error') or '-'}")
    try:
        board = tasks.listing(workspace=ws)
    except Exception as error:
        board, lines = [], lines + [f'Board unreadable: {error}']
    lines.append(f'Board ({len(board)}):')
    lines += [f"  {t.get('id')} [{t.get('status')}] {t.get('title')}" for t in board]
    try:
        notes = person_notes.list_notes(ws)
        notes = notes.get('notes', notes) if isinstance(notes, dict) else notes
    except Exception as error:
        notes, lines = [], lines + [f'Notes unreadable: {error}']
    lines.append(f'Notes ({len(notes)}):')
    lines += [f"  {n.get('title') or '(untitled)'}" for n in notes]
    lines.append(f'RSS {rss_kb()} kB')
    return '\n'.join(lines)


def dump() -> None:
    """Log the summary, for adb-driven checks."""
    for line in summary().splitlines():
        log('summary', line=line)


def rss_kb() -> int:
    """Resident set size now, from /proc (peak from getrusage as a fallback)."""
    try:
        with open('/proc/self/status', encoding='utf-8') as status:
            for line in status:
                if line.startswith('VmRSS:'):
                    return int(line.split()[1])
    except OSError:
        pass
    import resource
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss


def _when(value) -> str:
    return time.strftime('%H:%M:%S', time.localtime(value)) if value else 'never'


def modules() -> None:
    """Log which modules this process imported: the ``imprint`` modules the
    phone really needs, and every package beyond the standard library."""
    import sys
    try:
        import imprint.live_link  # noqa: F401  (the live link must import too, for Android 04)
        live_link = 'imports'
    except Exception as error:
        live_link = repr(error)
    names = sorted(name for name in sys.modules if name == 'imprint' or name.startswith('imprint.'))
    third = sorted({name.split('.')[0] for name in sys.modules} - set(sys.stdlib_module_names) - {'imprint', '__main__'})
    log('modules', count=len(names), live_link=live_link, third_party=third)
    for name in names:
        log('module', name=name)


def tls_check(url: str = 'https://sync.quentistaryo.com/health') -> None:
    """Whether Python's default TLS context trusts the public relay, as a
    ``wss://`` connection to it would need."""
    import ssl
    import urllib.request
    try:
        with urllib.request.urlopen(url, context=ssl.create_default_context(), timeout=15) as reply:
            log('tls_ok', url=url, status=reply.status, cafile=ssl.get_default_verify_paths().cafile)
    except Exception as error:
        log('tls_failed', url=url, error=repr(error))


def bench() -> None:
    """CPU time of the work the app repeats: the worker's management tick
    reads every pairing each 2 seconds, the screen refreshes its summary,
    and each exchange builds the manifest."""
    from imprint import sync_delta, sync_pairs

    def cpu(call, times):
        started = time.process_time()
        for _ in range(times):
            call()
        return round((time.process_time() - started) / times * 1000, 3)

    def key_exchange():
        from imprint.sync_crypto import KeyExchange
        provider, consumer = KeyExchange('provider', 'Ab3xY9Kq', 'room'), KeyExchange('consumer', 'Ab3xY9Kq', 'room')
        provider.finish(consumer.message)
        consumer.finish(provider.message)

    log('bench', pairs_ms=cpu(sync_pairs.pairs, 200), summary_ms=cpu(summary, 20),
        manifest_ms=cpu(lambda: sync_delta.manifest(_state['workspace']), 20),
        spake2_both_sides_ms=cpu(key_exchange, 10))


def profile(seconds: float = 130.0) -> None:
    """Sample the sync worker's stack every 5 ms for ``seconds`` on a thread
    and log where it spent its time, the longest gaps between samples (when
    something held the GIL) and every garbage collection over 10 ms."""
    import collections
    import gc
    import sys
    worker = _state['worker']
    if worker is None:
        log('profile_failed', error='the worker is not running')
        return
    collections_seen = []

    def on_gc(phase, info, started={}):
        if phase == 'start':
            started['t'] = time.perf_counter()
        elif 't' in started:
            took = time.perf_counter() - started.pop('t')
            if took > 0.01:
                collections_seen.append((round(time.time(), 3), info.get('generation'), round(took * 1000, 1)))

    def stack_of(frame):
        stack = []
        while frame is not None and len(stack) < 7:
            code = frame.f_code
            stack.append(f"{code.co_filename.rsplit('/', 2)[-1]}:{code.co_name}:{frame.f_lineno}")
            frame = frame.f_back
        return ' < '.join(stack)

    def run() -> None:
        gc.callbacks.append(on_gc)
        me = threading.get_ident()
        names = {thread.ident: thread.name for thread in threading.enumerate()}
        counts, gaps, samples = collections.Counter(), [], 0
        deadline, last, before = time.time() + seconds, time.perf_counter(), {}
        while time.time() < deadline:
            now = time.perf_counter()
            frames = {ident: stack_of(frame) for ident, frame in sys._current_frames().items() if ident != me}
            if now - last > 0.02:
                busy = {names.get(i, str(i)): st for i, st in frames.items() if before.get(i) != st}
                gaps.append((round(now - last, 3), round(time.time(), 3), busy))
            for ident, stack in frames.items():
                if not stack.startswith(('selectors.py:select', 'base_events.py:_run_once', 'threading.py:wait',
                                         'threading.py:_wait_for_tstate_lock')) and stack:
                    counts[f'{names.get(ident, ident)} | {stack}'] += 1
            samples, last, before = samples + 1, now, frames
            time.sleep(0.005)
        gc.callbacks.remove(on_gc)
        log('profile', samples=samples, busy=sum(counts.values()), gc_over_10ms=collections_seen)
        for stack, count in counts.most_common(10):
            log('profile_stack', count=count, stack=stack)
        for gap in sorted(gaps, key=lambda g: g[0], reverse=True)[:6]:
            log('profile_gap', seconds=gap[0], at=gap[1], changed=gap[2])

    threading.Thread(target=run, name='istaryo-profile', daemon=True).start()
