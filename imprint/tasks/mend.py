"""Board reservations for Task symptoms, independent of Task claims and Handoffs."""

from __future__ import annotations

import time

from .actors import SYSTEM, _actor
from .store import _append, _events, _uid, _writing
from .validation import _redacted
from .view import history

RESULT_AGE = 7 * 24 * 3600


def _attempts(events: list[dict], key: str, now: float) -> list[dict]:
    """Replay the first reservation in Board order, then one retry after a failure."""
    attempts = []
    for event in events:
        data = event['data']
        if data.get('key') != key or event['actor'] != 'system':
            continue
        if event['kind'] == 'mend_claimed' and isinstance(data.get('deadline'), (float, int)):
            attempts = _current(attempts, event['recorded_at'])
            if _available(attempts):
                attempts.append({'id': event['id'], 'deadline': data['deadline'], 'outcome': None})
        elif (event['kind'] == 'mend_finished' and attempts and attempts[-1]['outcome'] is None
              and attempts[-1]['id'] == data.get('claim')):
            outcome = data.get('outcome')
            if outcome == 'stopped':
                attempts.pop()
            elif outcome in ('failed', 'mended') and isinstance(data.get('text'), str):
                attempts[-1].update(outcome=outcome, diagnosis=data['text'],
                                    deadline=event['recorded_at'] + RESULT_AGE)
    return _current(attempts, now)


def _current(attempts: list[dict], now: float) -> list[dict]:
    return [attempt for attempt in attempts if attempt['deadline'] > now]


def _available(attempts: list[dict]) -> bool:
    return not attempts or (len(attempts) == 1 and attempts[0]['outcome'] == 'failed')


def attempts(task: str, key: str, workspace: str) -> list[dict]:
    return _attempts(history(task, workspace=workspace), key, time.time())


def available(task: str, key: str, workspace: str) -> bool:
    return _available(attempts(task, key, workspace))


def claim(task: str, key: str, workspace: str, *, duration: float) -> dict | None:
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        now = time.time()
        if not _available(_attempts(_events(conn, uid), key, now)):
            return None
        return _append(conn, uid, 'mend_claimed', {'key': key, 'deadline': now + duration}, _actor(SYSTEM))


def holds(task: str, key: str, workspace: str, claim_id: str) -> bool:
    found = attempts(task, key, workspace)
    return bool(found and found[-1]['id'] == claim_id and found[-1]['outcome'] is None)


def finish(task: str, key: str, workspace: str, claim_id: str, outcome: str, diagnosis: str) -> None:
    text = _redacted([diagnosis[:4000]])[0]
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        events = _events(conn, uid)
        found = _attempts(events, key, time.time())
        if found and found[-1]['id'] == claim_id and found[-1]['outcome'] is None:
            _append(conn, uid, 'mend_finished',
                    {'key': key, 'claim': claim_id, 'outcome': outcome, 'text': text}, _actor(SYSTEM))
