"""Chaquopy entry points. Only the unlocked Activity opens a dashboard.

The foreground service and periodic worker share one sync owner. Neither
needs a WebView, a dashboard credential or an agent-action endpoint.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import threading
import time


def setup(files_dir, keys):
    # Set these before importing even the config module.
    os.environ.update(IMPRINT_DATA_DIR=os.path.join(files_dir, 'istaryo'),
                      IMPRINT_SYNC_SATELLITE='1', USER='android', HOME=files_dir)
    from imprint import sync_pairs
    sync_pairs.set_secret_store(keys)


class Sync:
    def __init__(self):
        self.lock = threading.Lock()
        self.users = set()
        self.thread = None

    def _run(self):
        async def watch():
            from imprint import sync_pairs, live_link
            self.loop = asyncio.get_running_loop()
            self.stop = asyncio.Event()
            self.ready.set()
            # This device never hosts agents or inspects local clients.
            async with asyncio.TaskGroup() as group:
                links = group.create_task(live_link.run(report=lambda: {'agents': []}))
                pairs = group.create_task(sync_pairs.run())
                await self.stop.wait()
                links.cancel()
                pairs.cancel()
        asyncio.run(watch())

    def acquire(self, owner):
        from imprint import sync_pairs
        with self.lock:
            if not self.thread or not self.thread.is_alive():
                self.ready = threading.Event()
                self.thread = threading.Thread(target=self._run, daemon=True, name='paired-sync')
                self.thread.start()
                if not self.ready.wait(10):
                    raise RuntimeError('Could not start sync')
            self.users.add(owner)
            return sync_pairs.request_exchange()

    def release(self, owner):
        with self.lock:
            self.users.discard(owner)
            if not self.users and self.thread and self.thread.is_alive():
                self.loop.call_soon_threadsafe(self.stop.set)
                self.thread.join()


_sync = Sync()


def foreground(active):
    if active:
        _sync.acquire('service')
    else:
        _sync.release('service')


def periodic():
    """Give the laptop time to join its room, even if it just checked."""
    from imprint import sync_pairs
    try:
        start = _sync.acquire('periodic')
        until = time.monotonic() + 120
        while time.monotonic() < until:
            if all((pair.get('last_exchange_began') or 0) >= start
                   for pair in sync_pairs.pairs() if pair['enabled'] and pair['state'] == 'active'):
                return
            time.sleep(2)
    finally:
        _sync.release('periodic')


class Pairing:
    """One offer at a time. Display the authenticated peer before consenting."""

    def __init__(self):
        self.state = {}
        self.lock = threading.Lock()
        self.pending = None
        self.decision = threading.Event()
        self.closed = False

    def start(self, code):
        from imprint import sync_ws
        target = sync_ws.parse_code(code)
        with self.lock:
            if self.pending or self.closed:
                raise ValueError('Pairing already in progress or dashboard locked')
            self.state = {'stage': 'waiting'}
            self.decision.clear()
            self.pending = threading.Thread(target=self._join, args=(target,), daemon=True)
            self.pending.start()

    def confirm(self, session):
        with self.lock:
            if self.closed or not session or self.state.get('session') != session:
                raise ValueError('That pairing request has expired')
            self.decision.set()

    def cancel(self):
        with self.lock:
            self.decision.set()
            if self.pending:
                self.state = {'stage': 'cancelled'}
                if hasattr(self, 'loop') and self.loop.is_running():
                    self.loop.call_soon_threadsafe(self.joining.cancel)

    def _join(self, target):
        try:
            asyncio.run(asyncio.wait_for(self.join(target), timeout=180))
            result = {'stage': 'paired'}
        except asyncio.CancelledError:
            result = {}
        except (RuntimeError, ValueError) as error:
            result = {'stage': 'error', 'error': str(error)}
        except Exception:
            result = {'stage': 'error', 'error': 'Could not pair. Check the connection and use a new code.'}
        with self.lock:
            self.state = result
            self.pending = None

    async def join(self, target):
        from imprint import sync_ws, sync_pairs, live_link
        with self.lock:
            if self.closed or self.decision.is_set():
                raise asyncio.CancelledError
            self.loop = asyncio.get_running_loop()
            self.joining = asyncio.current_task()
        session = sync_ws.receive_session(*target, 'default', sync_ws.SyncPolicy.parse('both'), remember=True)
        async with contextlib.aclosing(session):
            async for event in session:
                kind = event['type']
                if kind == 'session':
                    sid = event['session_id']
                elif kind == 'confirm_push':
                    self.state = {'stage': 'confirm', 'session': sid, 'name': event['hostname'],
                                  'fingerprint': event['fingerprint']}
                    while not self.decision.is_set():
                        await asyncio.sleep(.1)
                    if self.closed or self.state.get('session') != sid:
                        raise asyncio.CancelledError
                    self.state = {'stage': 'connecting'}
                    sync_ws.submit_approval(sid, 'accept')
                elif kind == 'plan' and not (event['pull'] and event['push']):
                    # Stop before receive_session can persist a one-way offer.
                    raise ValueError('Select both directions on the laptop and start a new code.')
                elif kind == 'warning':
                    raise ValueError('Enable automatic sync on the laptop and start a new code.')
                elif kind == 'error':
                    raise ValueError('Pairing failed. Check the code and approve this phone on the laptop.')
                elif kind == 'paired':
                    sync_pairs.request_exchange([event['pair_id']])
                    live_link.recheck()
                    return
        raise ValueError('The laptop did not confirm pairing.')


def confirmed_action(payload):
    """Native-only entry point after a fresh authentication for this payload."""
    from imprint import live_link
    request = json.loads(payload)
    op = request['op']
    if op not in ('answer', 'message', 'stop'):
        raise ValueError('Unknown agent action')
    try:
        return json.dumps(live_link.call(request['fingerprint'], op, request['body']))
    except (live_link.LinkError, TimeoutError) as error:
        return json.dumps({'error': str(error) or 'The laptop did not respond.'})


def open_dashboard(assets):
    from satellite_http import Dashboard
    return Dashboard(assets, Pairing())
