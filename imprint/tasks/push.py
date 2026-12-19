"""Notify a paired phone about local Board events after commit, and about
an agent on this device that waits for the person's answer (ADR 0511)."""
from __future__ import annotations

import logging
import queue
import threading
import time
from pathlib import Path

from .. import config

log = logging.getLogger(__name__)
_pending = queue.Queue(maxsize=128)
_lock = threading.Lock()
_worker = None

# A prompt answered at the terminal within this long sends nothing; one still
# waiting then is a Needs you row the person is not looking at.
PROMPT_GRACE = 15.0
_CLIENTS = {'cursor': 'Cursor', 'codex': 'Codex', 'grok': 'Grok', 'opencode': 'OpenCode'}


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


def _targets(workspace: str | None):
    """The phones to notify, each endpoint once: those of active, unpaused
    pairs that send to the phone, of ``workspace`` or, for None, of any."""
    from .. import sync_pairs, web_push
    sent = set()
    for pair in sync_pairs.pairs():
        if ((workspace is not None and pair['workspace'] != workspace) or pair['state'] != 'active'
                or not pair['enabled'] or pair.get('peer_paused') or pair['direction'] not in ('both', 'send')):
            continue
        target = web_push.subscription(pair.get('peer_push'), paired=True)
        if target and target['endpoint'] not in sent:
            sent.add(target['endpoint'])
            yield target


def _send(target: dict, payload: dict, what: str) -> None:
    from .. import web_push
    try:
        status = web_push.send(target['endpoint'], target['keys'], payload, urgency='high')
        if not 200 <= status < 300:
            log.warning('%s notification refused (HTTP %d)', what, status)
    except Exception:
        # Even a transport's exception text can carry the full URL.
        log.warning('%s notification delivery failed', what)


def _deliver(workspace: str, notice: tuple) -> None:
    from ..config_schema import resolve
    if not resolve('sync.push')[0]:
        return
    payload = None
    for target in _targets(workspace):
        if payload is None:
            payload = _payload(workspace, *notice)
            if not payload:
                return
        _send(target, payload, 'Board')


def prompt_waiting(path, record: dict, grace: float | None = None) -> None:
    """An agent on this device waits for the person's answer at ``path``:
    if it still waits after ``grace`` seconds, tell every phone paired with
    this device, once. Never waits and never raises, for a hook must not."""
    try:
        if not (config.get_data_dir() / 'sync-pairs.sqlite3').exists():
            return
        timer = threading.Timer(PROMPT_GRACE if grace is None else grace, _deliver_prompt,
                                args=(Path(path), dict(record)))
        timer.daemon = True
        timer.name = 'prompt-push'
        timer.start()
    except Exception:
        log.warning('Could not schedule an agent notification')


def _prompt_payload(record: dict) -> dict:
    """Which client asks and what kind of answer: never the command, the
    question or the folder, which the phone reads over the pair if allowed."""
    client = _CLIENTS.get(record.get('client'), 'Claude Code')
    asks = 'asks you a question' if record.get('kind') == 'question' else 'asks for your permission'
    return {'kind': 'agent', 'title': f'{client} {asks}', 'prompt': record['id'], 'event': record['id']}


def _deliver_prompt(path: Path, record: dict) -> None:
    from ..config_schema import resolve
    try:
        expires = record.get('expires_at')
        if (not resolve('sync.push')[0] or not path.exists()
                or isinstance(expires, (int, float)) and expires <= time.time()):
            return  # answered, ended or expired meanwhile
        payload = _prompt_payload(record)
        for target in _targets(None):
            _send(target, payload, 'Agent')
    except Exception:
        log.warning('Could not send an agent notification')
