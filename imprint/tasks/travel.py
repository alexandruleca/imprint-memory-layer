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

_ID = re.compile(r'[0-9a-f]{32}')


def uid(task: str, workspace: str | None = None) -> str:
    """The identity ``task`` keeps on every device, whatever its id here."""
    with _reading(workspace) as conn:
        return _uid(conn, task)


def records(task_uid: str, workspace: str | None = None) -> list[dict]:
    """Every event of the Task and the lease of each claim on it, as
    ``sync_import`` takes them; empty when this device does not hold it."""
    with _reading(workspace) as conn:
        if conn is None:
            return []
        events = conn.execute('SELECT * FROM events WHERE task = ? ORDER BY hlc, id', (task_uid,)).fetchall()
        claims = [row['id'] for row in events if row['kind'] == 'claimed']
        leases = conn.execute('SELECT claim, renewed_at, active_at, device, stamped_at FROM leases '
                              'WHERE claim IN (SELECT value FROM json_each(?))', (json.dumps(claims),)).fetchall()
    return ([{'type': 'event', **_event_record(row)} for row in events]
            + [{'type': 'lease', 'claim': row['claim'], 'renewed_at': row['renewed_at'], 'active_at': row['active_at'],
                'device': row['device'],
                **({'stamped_at': row['stamped_at']} if row['stamped_at'] is not None else {})} for row in leases])


def store(task_uid: object, sent: object, workspace: str | None = None) -> None:
    """Store another device's records of one Task. ValueError, storing
    nothing, when they are not that: an event of another Task, a lease of a
    claim that is not among them, or any other kind of record."""
    if not isinstance(task_uid, str) or not _ID.fullmatch(task_uid) or not isinstance(sent, list):
        raise ValueError('malformed claim')
    claims = set()
    for record in sent:
        kind = record.get('type') if isinstance(record, dict) else None
        if kind == 'event' and record.get('task') == task_uid:
            claims.add(record.get('id'))
        elif kind != 'lease' or record.get('claim') not in claims:
            raise ValueError('malformed claim')
    sync_import(sent, workspace)
