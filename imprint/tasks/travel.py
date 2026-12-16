"""One Task's record between paired devices, ahead of the next sync.

A Dispatched session starts only once its claim has reached the paired
devices and theirs has reached this one (ADR 0224). A sync compares every
memory first, which can take minutes; these are the few records that decide
who holds one Task, which the live link carries in a moment. They are stored
as the same records from a sync are, so the sync that follows finds them
there and has nothing left to do.
"""

from __future__ import annotations

import json
import re

from .merge import _event_record, sync_import
from .store import _reading, _uid
from ..sqlite_rows import fetch

_ID = re.compile(r'[0-9a-f]{32}')


def uid(task: str, workspace: str | None = None) -> str:
    """The identity ``task`` keeps on every device, whatever its id here."""
    with _reading(workspace) as conn:
        return _uid(conn, task)


def _blockers(events) -> set[str]:
    """Every Task that was ever made a Blocker of the one whose events these are."""
    found = set()
    for event in events:
        data = event['data'] if isinstance(event['data'], dict) else json.loads(event['data'])
        for name in ('blockers', 'add_blockers'):
            named = data.get(name)
            found.update(uid for uid in (named if isinstance(named, list) else ()) if isinstance(uid, str))
    return found


def records(task_uid: str, workspace: str | None = None, *, blockers: bool = False) -> list[dict]:
    """Every event of the Task and the lease of each claim on it, as
    ``sync_import`` takes them; empty when this device does not hold it.
    With ``blockers``, those of its Blockers too: whether the Task may start
    depends on them, and one made or reopened here may not have synced yet."""
    with _reading(workspace) as conn:
        if conn is None:
            return []
        every = 'SELECT * FROM events WHERE task IN (SELECT value FROM json_each(?)) ORDER BY hlc, id'
        events = fetch(conn, every, (json.dumps([task_uid]),))
        if blockers:
            events += fetch(conn, every, (json.dumps(sorted(_blockers(events) - {task_uid})),))
        claims = [row['id'] for row in events if row['kind'] == 'claimed']
        leases = fetch(conn, 'SELECT claim, renewed_at, active_at, device, stamped_at FROM leases '
                             'WHERE claim IN (SELECT value FROM json_each(?))', (json.dumps(claims),))
    return ([{'type': 'event', **_event_record(row)} for row in events]
            + [{'type': 'lease', 'claim': row['claim'], 'renewed_at': row['renewed_at'], 'active_at': row['active_at'],
                'device': row['device'],
                **({'stamped_at': row['stamped_at']} if row['stamped_at'] is not None else {})} for row in leases])


def store(task_uid: object, sent: object, workspace: str | None = None, *, blockers: bool = False) -> None:
    """Store another device's records of one Task and, with ``blockers``, of
    the Tasks those name as its Blockers. ValueError, storing nothing, when
    they are not that: an event of another Task, a lease of a claim that is
    not among them, or any other kind of record."""
    if not isinstance(task_uid, str) or not _ID.fullmatch(task_uid) or not isinstance(sent, list):
        raise ValueError('malformed claim')
    if not all(isinstance(record, dict) for record in sent):
        raise ValueError('malformed claim')
    events = [record for record in sent if record.get('type') == 'event']
    if not all(isinstance(event.get('id'), str) and isinstance(event.get('data'), dict) for event in events):
        raise ValueError('malformed claim')
    theirs = {task_uid} | (_blockers(e for e in events if e.get('task') == task_uid) if blockers else set())
    claims = {event['id'] for event in events}
    if any(event.get('task') not in theirs for event in events) or any(
            record.get('type') != 'lease' or not isinstance(record.get('claim'), str) or record['claim'] not in claims
            for record in sent if record.get('type') != 'event'):
        raise ValueError('malformed claim')
    # Both sides send the whole history. What is held already goes no further: storing redacts every
    # event it is given while it holds the Board, seconds each with the Privacy Filter on.
    with _reading(workspace) as conn:
        held = {row['id'] for row in fetch(conn, 'SELECT id FROM events WHERE id IN (SELECT value FROM json_each(?))',
                                           (json.dumps(sorted(claims)),))} if conn is not None else set()
    sync_import([record for record in sent if record['type'] == 'lease' or record['id'] not in held], workspace)
