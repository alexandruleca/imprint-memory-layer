"""Notify a paired phone about local Board events after commit (ADR 0508)."""
from __future__ import annotations

import logging
import queue
import threading

from .. import config

log = logging.getLogger(__name__)
_pending = queue.Queue(maxsize=128)
_lock = threading.Lock()
_worker = None


def enqueue(workspace: str, notices: list) -> None:
    """Never wait for a push service or an opening in the queue."""
    global _worker
    directory = config.get_data_dir()
    if not (directory / 'sync-pairs.sqlite3').exists():
        return
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_run, name='board-push', daemon=True)
            _worker.start()
    for notice in notices:
        try:
            _pending.put_nowait((directory, workspace, notice))
        except queue.Full:
            log.warning('Board notification queue full')
            break


def _run() -> None:
    while True:
        directory, workspace, notice = _pending.get()
        try:
            if directory == config.get_data_dir():
                _deliver(workspace, notice)
        except Exception:
            log.warning('Could not prepare Board notification')
        finally:
            _pending.task_done()


def _payload(workspace, uid, kind, event_id, at):
    """Check that the event still waits for the person, as on Needs you."""
    from .. import needs_you, redaction
    from . import questions, store
    with store._reading(workspace) as conn:
        if conn is None:
            return None
        state = store._state(conn, uid)
    if state['status'] == 'cancelled':
        return None
    if kind == 'moved':
        # Reordering a Task already in Review leaves status_at unchanged.
        if (state['status'] != 'review' or state['status_at'] != at or state['holder']
                or 'user' in state['assignees'] or needs_you._reviewed_somewhere(workspace)):
            return None
        kind = 'review'
    elif kind == 'blocked':
        asked = questions.pending(state)
        if not asked or asked['id'] != event_id or state['status'] == 'done' and not asked.get('landing'):
            return None
        kind = 'question'
    elif kind != 'comment' or state['status'] == 'done':
        return None
    return {'kind': kind, 'title': redaction.redact(state['title'])[:200],
            'task': state['id'], 'uid': uid, 'event': event_id}


def _deliver(workspace: str, notice: tuple) -> None:
    from .. import sync_pairs, web_push
    from ..config_schema import resolve
    if not resolve('sync.push')[0]:
        return
    sent = set()
    payload = None
    for pair in sync_pairs.pairs():
        if (pair['workspace'] != workspace or pair['state'] != 'active' or not pair['enabled']
                or pair.get('peer_paused') or pair['direction'] not in ('both', 'send')):
            continue
        target = web_push.subscription(pair.get('peer_push'), paired=True)
        if not target or target['endpoint'] in sent:
            continue
        if payload is None:
            payload = _payload(workspace, *notice)
            if not payload:
                return
        sent.add(target['endpoint'])
        try:
            status = web_push.send(target['endpoint'], target['keys'], payload, urgency='high')
            if not 200 <= status < 300:
                log.warning('Board notification refused (HTTP %d)', status)
        except Exception:
            # Even a transport's exception text can carry the full URL.
            log.warning('Board notification delivery failed')
