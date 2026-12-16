"""Board reservations for Task symptoms, independent of Task claims and Handoffs."""

from __future__ import annotations

import time
from math import inf

from .actors import SYSTEM, _actor
from .store import _append, _events, _uid, _writing
from .validation import _redacted
from .view import history

RESULT_AGE = 7 * 24 * 3600


def _attempts(events: list[dict], key: str, now: float, kept: float | None = RESULT_AGE) -> list[dict]:
    """Replay the first reservation in Board order, then one retry after a failure.
    A result stands for ``kept`` seconds, or for good when None."""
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
                                    deadline=inf if kept is None else event['recorded_at'] + kept,
                                    left=bool(data.get('left')))
    return _current(attempts, now)


def _current(attempts: list[dict], now: float) -> list[dict]:
    return [attempt for attempt in attempts if attempt['deadline'] > now]


def _available(attempts: list[dict]) -> bool:
    return not attempts or (len(attempts) == 1 and attempts[0]['outcome'] == 'failed')


def attempts(task: str, key: str, workspace: str, *, kept: float | None = RESULT_AGE) -> list[dict]:
    return _attempts(history(task, workspace=workspace), key, time.time(), kept)


def available(task: str, key: str, workspace: str) -> bool:
    return _available(attempts(task, key, workspace))


def attempts_in(events: list[dict], key: str, *, now: float, kept: float | None = RESULT_AGE) -> list[dict]:
    """``attempts`` for a Task whose ``events`` the caller has read."""
    return _attempts(events, key, now, kept)


def available_in(events: list[dict], key: str, *, kept: float | None = RESULT_AGE) -> bool:
    """``available`` for a Task whose ``events`` the caller has read."""
    return _available(_attempts(events, key, time.time(), kept))


def under_way(events: list[dict]) -> bool:
    """Whether a mending holds a reservation on the Task of ``events`` now, whatever it is for."""
    now = time.time()
    keys = {event['data'].get('key') for event in events if event['kind'] == 'mend_claimed'}
    return any((found := _attempts(events, key, now)) and found[-1]['outcome'] is None for key in keys)


def claim(task: str, key: str, workspace: str, *, duration: float, kept: float | None = RESULT_AGE) -> dict | None:
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        now = time.time()
        if not _available(_attempts(_events(conn, uid), key, now, kept)):
            return None
        return _append(conn, uid, 'mend_claimed', {'key': key, 'deadline': now + duration}, _actor(SYSTEM))


def holds(task: str, key: str, workspace: str, claim_id: str) -> bool:
    found = attempts(task, key, workspace)
    return bool(found and found[-1]['id'] == claim_id and found[-1]['outcome'] is None)


def finish(task: str, key: str, workspace: str, claim_id: str, outcome: str, diagnosis: str, *,
           kept: float | None = RESULT_AGE, left: bool = False) -> bool:
    """End a reservation with what came of it; False when it had ended or lost.
    ``left``: the mending left the matter with the person, and ``diagnosis`` says why."""
    text = _redacted([diagnosis[:4000]])[0]
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        events = _events(conn, uid)
        found = _attempts(events, key, time.time(), kept)
        standing = bool(found and found[-1]['id'] == claim_id and found[-1]['outcome'] is None)
        if standing:
            _append(conn, uid, 'mend_finished',
                    {'key': key, 'claim': claim_id, 'outcome': outcome, 'text': text, **({'left': True} if left else {})},
                    _actor(SYSTEM))
    return standing
