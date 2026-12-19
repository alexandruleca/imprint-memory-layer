"""Chaquopy entry points. Only the unlocked Activity opens a dashboard.

The foreground service and periodic worker share one sync owner. Neither
needs a WebView, a dashboard credential or an agent-action endpoint. The
recorder service and the alarm receivers call in here too (ADRs 0518, 0519).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import threading
import time


def setup(files_dir, keys, host=None, zone=''):
    # Set these before importing even the config module. The phone cannot
    # transcribe: its recordings travel to a paired device that does (ADR 0512).
    os.environ.update(IMPRINT_DATA_DIR=os.path.join(files_dir, 'istaryo'),
                      IMPRINT_SYNC_SATELLITE='1', IMPRINT_SYNC_RECORDINGS='1', USER='android', HOME=files_dir)
    if zone:
        # Reminders are described, and repeat, in the phone's own time zone.
        os.environ['TZ'] = str(zone)
        if hasattr(time, 'tzset'):
            time.tzset()
    from imprint import sync_pairs
    sync_pairs.set_secret_store(keys)
    if host is not None:
        from imprint import schedule
        schedule.attach(_Alarms(host))
    finish_orphans()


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


def periodic(seconds=120):
    """Give the laptop time to join its room, even if it just checked.
    Whether every active pair finished an exchange that began after the
    call: the worker that sends a stopped recording or a reminder marked
    done tries again later when one did not, say while the network was down."""
    from imprint import sync_pairs
    owner = object()  # A retry may start while an earlier run still waits.
    try:
        start = _sync.acquire(owner)
        until = time.monotonic() + float(seconds)
        while time.monotonic() < until:
            if all((pair.get('last_exchange_began') or 0) >= start
                   for pair in sync_pairs.pairs() if pair['enabled'] and pair['state'] == 'active'):
                return True
            time.sleep(2)
        return False
    finally:
        _sync.release(owner)


# ── Recordings (ADRs 0512, 0518) ─────────────────────────────

def begin_recording(title, consent):
    """A new recording, whose audio the native recorder writes straight into
    its folder: JSON with its id, the audio's path and the size limit."""
    from imprint import recordings
    from imprint.config_schema import resolve
    meta = recordings.start(str(title or ''), others=False, consent=consent is True)
    return json.dumps({'id': meta['id'], 'path': str(recordings.root() / meta['id'] / 'audio.webm'),
                       'limit': int(resolve('audio.max_file_size_mb')[0]) * 1024 * 1024})


def end_recording(recording_id, seconds):
    """Stop a recording the native recorder finished: it names the paired
    device that transcribes it and waits for sync to carry it there. A
    recording that holds no audio is removed."""
    from imprint import recordings, sync_pairs
    meta = recordings.get(str(recording_id))
    if not meta['audio_bytes']:
        _discard(meta['id'])
        return json.dumps({'error': 'Nothing was recorded. Check that Istaryo may use the microphone.'})
    meta = recordings.stop(meta['id'], float(seconds))
    sync_pairs.request_exchange()
    return json.dumps({'id': meta['id'], 'status': meta['status'], 'transcribe_on': meta.get('transcribe_on')})


def _discard(recording_id):
    """Remove a recording that never held audio. It was never listed to a
    paired device, so no deletion needs to travel, and the phone holds none
    of the memories ``recordings.delete`` would remove."""
    import shutil
    from imprint import recordings
    shutil.rmtree(recordings.root() / recording_id, ignore_errors=True)


def finish_orphans():
    """Stop recordings whose recorder ended with the app's process, keeping
    the audio written until then. Called once when the process starts, so no
    recorder of this process is running yet."""
    from imprint import recordings
    for meta in recordings.list_all():
        if meta['status'] != 'recording':
            continue
        audio = recordings.root() / meta['id'] / 'audio.webm'
        if not meta['audio_bytes']:
            _discard(meta['id'])
            continue
        recordings.stop(meta['id'], max(0.0, audio.stat().st_mtime - meta['started_at']))


# ── Reminders (ADRs 0513, 0519) ──────────────────────────────

class _Alarms:
    """Android's exact alarm stands in for the API process's scheduler
    thread: any change, a synced one included, asks the host to read the
    schedule again, on a thread of its own."""

    def __init__(self, host):
        self.host = host

    def poke(self):
        self.host.changed()

    def stop(self):
        pass


# Alerts the phone notifies: a job alerts only where it runs (ADR 0513).
_NOTIFIED_KINDS = ('reminder', 'timer', 'prompt')
_shown_lock = threading.Lock()


def _shown_path():
    from imprint import config
    return config.get_data_dir() / 'phone-alerts.json'


def alarms(fire=False):
    """What the phone shows and when it wakes next, as JSON (ADR 0519).

    With ``fire``, what is due fires first, as the scheduler thread fires it
    on a laptop. ``next`` is the time in milliseconds for the one exact alarm,
    or null. ``alerts`` are those waiting for the person; ``new`` is true for
    one not yet notified at its current ring, which is then counted as shown."""
    from imprint import schedule
    if fire:
        schedule.run_due(schedule.default_act())
    with _shown_lock:
        path = _shown_path()
        try:
            shown = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            shown = {}
        listed, kept = [], {}
        for alert in schedule.alerts():
            if alert['kind'] not in _NOTIFIED_KINDS:
                continue
            new = int(shown.get(alert['id']) or 0) < int(alert['ring'])
            kept[alert['id']] = int(alert['ring'])
            if alert['kind'] == 'prompt' and not schedule.owns(alert):
                text = 'Answered in chat on the device that asked'
            else:
                text = alert['message'] or ('Was due ' if alert['late'] else 'Due ') + alert['when']
            listed.append({'id': alert['id'], 'entry': alert['entry_id'], 'kind': alert['kind'],
                           'title': alert['title'], 'text': text, 'snooze': alert['kind'] in ('reminder', 'timer'),
                           'new': new})
        if kept != shown:
            staged = path.with_suffix('.tmp')
            staged.write_text(json.dumps(kept), encoding='utf-8')
            staged.replace(path)
    upcoming = schedule.next_wake()
    return json.dumps({'next': None if upcoming is None else int(upcoming * 1000), 'alerts': listed})


def alert_action(entry_id, action):
    """Done or snoozed from a notification; the change reaches the other
    devices at the next exchange. An alert already done elsewhere is left."""
    from imprint import schedule, sync_pairs
    try:
        if action == 'done':
            schedule.done(str(entry_id))
        elif action == 'snooze':
            schedule.snooze(str(entry_id), 10)
        else:
            raise ValueError('Unknown alert action')
    except (schedule.ScheduleError, schedule.NotFound):
        pass
    sync_pairs.request_exchange()
    return alarms()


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
