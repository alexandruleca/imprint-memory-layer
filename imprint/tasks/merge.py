"""The Board between paired devices (ADR 0209): its events merge by union,
each claim's lease keeps its latest renewal, each setting its newest change,
and the user's read marks add up, so nothing the person read or dismissed
on one device comes back from another (ADR 0265). They travel as the
per-workspace dataset ``tasks`` of the delta sync (``imprint.sync_delta``),
keyed so one manifest holds them all: ``e:<event>``, ``l:<claim>``,
``s:<setting>``, ``r:<comment>`` or ``r:dismissed:<row>``.
Agents' names and read state stay on their device."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time

from .. import peer_clock
from .actors import ACTORS, SYSTEM, _actor
from .store import ID_ALPHABET, _append, _project, _reading, _writing
from .validation import _redacted


_EVENT_FIELDS = ('id', 'task', 'kind', 'data', 'hlc', 'device', 'actor', 'recorded_at')


_HLC = re.compile(r'^(\d{13})\.(\d{4})$')


# The user's read marks a device takes from another: a comment read, or a
# Needs-you row dismissed for one version of its reason (ADRs 0241, 0265).
_READ_MARK = re.compile(r'[0-9a-f]{32}|dismissed:[a-z]{1,16}:[A-Za-z0-9:._@-]{1,200}')


def import_events(events: list[dict], workspace: str | None = None) -> int:
    """Keep every event not yet held, recompute the Tasks they touch, and
    move this store's clock past theirs. Returns how many were new. The
    clock never moves past the latest time a peer may send (ADR 0375): an
    event stamped later is kept, but this device's next timestamps do not
    follow it, and its ``recorded_at`` is held to that bound."""
    stored, touched = 0, set()
    latest = peer_clock.latest()
    with _writing(workspace) as conn:
        for event in events:
            if not all(field in event for field in _EVENT_FIELDS) or not isinstance(event['data'], dict):
                continue
            clock = _HLC.match(str(event['hlc']))
            if not clock or event['actor'] not in ACTORS:
                continue
            try:
                recorded = float(event['recorded_at'])
            except (TypeError, ValueError):
                continue
            if not math.isfinite(recorded):
                continue
            event = {**event, 'data': _redacted_data(event['data']), 'recorded_at': min(recorded, latest)}
            cursor = conn.execute(
                'INSERT OR IGNORE INTO events (id, task, kind, data, hlc, device, actor, session, agent, client, recorded_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (str(event['id']), str(event['task']), str(event['kind']), json.dumps(event['data'], ensure_ascii=False),
                 event['hlc'], str(event['device']), event['actor'], event.get('session'), event.get('agent'),
                 event.get('client'), float(event['recorded_at'])))
            if cursor.rowcount:
                stored += 1
                touched.add(str(event['task']))
                wall, counter = int(clock.group(1)), int(clock.group(2))
                row = conn.execute('SELECT wall, counter FROM clock').fetchone()
                if wall <= latest * 1000 and (row is None or (wall, counter) > (row['wall'], row['counter'])):
                    conn.execute('INSERT INTO clock (one, wall, counter) VALUES (1, ?, ?) ON CONFLICT (one) DO UPDATE '
                                 'SET wall = excluded.wall, counter = excluded.counter', (wall, counter))
                # A claim whose lease has not arrived yet still needs a local
                # receive time, or its remote recorded_at looks Stale here.
                if str(event['kind']) == 'claimed':
                    claim_id, recorded = str(event['id']), event['recorded_at']
                    if conn.execute('SELECT 1 FROM leases WHERE claim = ?', (claim_id,)).fetchone() is None:
                        conn.execute(
                            'INSERT INTO leases (claim, renewed_at, active_at, pid, device, received_at, stamped_at) '
                            'VALUES (?, ?, ?, NULL, ?, ?, ?)',
                            (claim_id, recorded, recorded, str(event['device']), time.time(), recorded))
        for uid in touched:
            if conn.execute("SELECT 1 FROM events WHERE task = ? AND kind = 'deleted'", (uid,)).fetchone():
                conn.execute("UPDATE events SET data = '{}' WHERE task = ? AND kind != 'deleted'", (uid,))
            try:
                _project(conn, uid)
            except LookupError:
                pass  # Its creation has not arrived yet.
        if touched:
            _rename_collisions(conn)
    return stored


def _derived_id(uid: str, attempt: int) -> str:
    """An id for a Task drawn from its own identity: every device derives the same one."""
    digest = hashlib.sha256(f'{uid}:{attempt}'.encode()).digest()
    return 'T-' + ''.join(ID_ALPHABET[byte % len(ID_ALPHABET)] for byte in digest[:5])


def _rename_collisions(conn) -> None:
    """Tasks from two devices that drew the same id: the older (by its
    creation's clock, then its identity) keeps it, and each other one is
    renamed to an id derived from its own identity (ADR 0209)."""
    clashes = conn.execute('SELECT id FROM tasks GROUP BY id HAVING COUNT(*) > 1').fetchall()
    for (task_id,) in clashes:
        states = sorted((json.loads(row['state']) for row in conn.execute('SELECT state FROM tasks WHERE id = ?', (task_id,))),
                        key=lambda state: (state['created_hlc'], state['uid']))
        taken = {row['id'] for row in conn.execute('SELECT id FROM tasks')}
        for state in states[1:]:
            attempt, new = 0, _derived_id(state['uid'], 0)
            while new in taken:
                attempt += 1
                new = _derived_id(state['uid'], attempt)
            taken.add(new)
            _append(conn, state['uid'], 'renamed', {'id': new, 'was': task_id}, _actor(SYSTEM))
            _project(conn, state['uid'])



# Fields of an event's data that hold someone's text; they are redacted again
# on arrival, as every write here is (ADR 0060).
_TEXT_FIELDS = ('title', 'description', 'text', 'reason', 'next')


def _redacted_data(data: dict) -> dict:
    data = dict(data)
    fields = [f for f in _TEXT_FIELDS if isinstance(data.get(f), str) and data[f]]
    criteria = data.get('acceptance') if isinstance(data.get('acceptance'), list) else None
    texts = [data[f] for f in fields] + [c for c in (criteria or []) if isinstance(c, str)]
    if not texts:
        return data
    redacted = _redacted(texts)
    for field, text in zip(fields, redacted):
        data[field] = text
    if criteria is not None:
        data['acceptance'] = redacted[len(fields):]
    return data


def sync_manifest(workspace: str | None = None) -> dict[str, float]:
    """Every record of the Board sync can change, by key, with the version
    the importer compares; empty, without making a store, when there is none."""
    with _reading(workspace) as conn:
        if conn is None:
            return {}
        found = {f"e:{row['id']}": 0.0 for row in conn.execute('SELECT id FROM events')}
        found.update({f"l:{row['claim']}": float(row['renewed_at']) for row in conn.execute('SELECT claim, renewed_at FROM leases')})
        found.update({f"s:{row['key']}": float(row['updated_at']) for row in conn.execute('SELECT key, updated_at FROM settings')})
        found.update({f"r:{row['key'][5:]}": 0.0 for row in conn.execute(
            "SELECT key FROM seen WHERE session = 'user' AND key LIKE 'read:%'")})
    return found


def sync_export(keys: list[str], workspace: str | None = None) -> list[dict]:
    """The records ``keys`` name, as the other device's importer takes them."""
    wanted = {kind: {key[2:] for key in keys if key.startswith(f'{kind}:')} for kind in 'elsr'}
    with _reading(workspace) as conn:
        if conn is None:
            return []
        rows = conn.execute('SELECT * FROM events ORDER BY hlc, id')
        records = [{'type': 'event', **event} for event in map(_event_record, rows) if event['id'] in wanted['e']]
        records += [{'type': 'lease', 'claim': row['claim'], 'renewed_at': row['renewed_at'], 'active_at': row['active_at'],
                     'device': row['device'],
                     **({'stamped_at': row['stamped_at']} if row['stamped_at'] is not None else {})}
                    for row in conn.execute('SELECT * FROM leases') if row['claim'] in wanted['l']]
        records += [{'type': 'setting', 'key': row['key'], 'value': row['value'], 'updated_at': row['updated_at']}
                    for row in conn.execute('SELECT * FROM settings') if row['key'] in wanted['s']]
        records += [{'type': 'read', 'id': key} for key in sorted(wanted['r'])]
    return records


def _event_record(row) -> dict:
    event = dict(row)
    event['data'] = json.loads(event['data'])
    return event


def _number(value) -> float:
    if type(value) not in (int, float):
        raise ValueError('not a number')
    return float(value)


def _setting_ok(key: str, value) -> bool:
    """The settings a device takes from another: the workspace's autonomy,
    whether each device's Dispatcher is on (ADR 0220), where each project is
    cloned from (ADR 0253), and a Done Task's landing answer (ADR 0288)."""
    if key == 'autonomy':
        return value in ('off', 'stale', 'ready')
    if re.fullmatch(r'keep:[A-Za-z0-9_-]{8,128}', key):  # a device keeping to itself (ADR 0272)
        return value in ('on', 'off')
    if key.startswith('project:') and 8 < len(key) <= 8 + 256 and isinstance(value, str) and len(value) <= 2048:
        from .work import clean_branch, clean_remote
        try:
            parsed = json.loads(value)
        except ValueError:
            return False
        return isinstance(parsed, dict) and clean_remote(parsed.get('remote')) == parsed.get('remote') \
            and clean_branch(parsed.get('base')) == parsed.get('base')
    if key.startswith('release:') and 8 < len(key) <= 8 + 256:  # a project's release workflow (ADR 0332)
        from ..dispatch.releases import clean_workflow
        return clean_workflow(value) == value
    if re.fullmatch(r'dispatching:[A-Za-z0-9_.-]{1,64}', key) and isinstance(value, str) and len(value) <= 256:
        try:
            parsed = json.loads(value)
        except ValueError:
            return False
        return isinstance(parsed, dict) and isinstance(parsed.get('on'), bool) and isinstance(parsed.get('name'), str)
    if key.startswith('landing:'):
        from .. import landing
        return landing.setting_ok(key, value)
    return False


def sync_import(records: list[dict], workspace: str | None = None) -> dict[str, int]:
    """Store what a paired device sent: new events, newer lease renewals and
    settings, and the user's read marks, which are only ever added. Malformed
    records are skipped."""
    stats = {'inserted': 0, 'updated': 0, 'skipped': 0}
    events = [r for r in records if isinstance(r, dict) and r.get('type') == 'event']
    good = [{k: v for k, v in e.items() if k != 'type'} for e in events
            if all(field in e for field in _EVENT_FIELDS) and isinstance(e.get('data'), dict)
            and isinstance(e.get('id'), str) and re.fullmatch(r'[0-9a-f]{32}', e['id'])]
    stored = import_events(good, workspace=workspace) if good else 0
    stats['inserted'] += stored
    stats['skipped'] += len(events) - stored
    rest = [r for r in records if not (isinstance(r, dict) and r.get('type') == 'event')]
    if not rest:
        return stats
    with _writing(workspace) as conn:
        for record in rest:
            try:
                kind = record.get('type') if isinstance(record, dict) else None
                if kind == 'lease':
                    claim, renewed = str(record['claim']), _number(record['renewed_at'])
                    active = _number(record['active_at']) if record.get('active_at') is not None else None
                    if not math.isfinite(renewed):
                        raise ValueError(claim)
                    # Earlier releases send no stamp: their renewed_at is the holder's clock.
                    stamped = _number(record['stamped_at']) if record.get('stamped_at') is not None else None
                    # A renewal stamps the holder's clock and versions the lease at
                    # that time or later, so a stamp past its version is no renewal.
                    if stamped is not None and not (math.isfinite(stamped) and stamped <= renewed):
                        stats['skipped'] += 1
                        continue
                    # Progress made after the renewal's own stamp is no progress (ADR 0375).
                    if active is not None:
                        active = min(active, stamped if stamped is not None else renewed) if math.isfinite(active) else None
                    # The version is held to the latest time a peer may send (ADR 0375), so a
                    # version from a clock far ahead cannot hold back the renewals after it;
                    # one held from before that bound gives way to the next renewal.
                    latest = peer_clock.latest()
                    renewed = min(renewed, latest)
                    held = conn.execute('SELECT renewed_at FROM leases WHERE claim = ?', (claim,)).fetchone()
                    if held is not None and latest >= held['renewed_at'] >= renewed:
                        stats['skipped'] += 1
                        continue
                    conn.execute(
                        'INSERT INTO leases (claim, renewed_at, active_at, pid, device, received_at, stamped_at) '
                        'VALUES (?, ?, ?, NULL, ?, ?, ?) '
                        'ON CONFLICT (claim) DO UPDATE SET renewed_at = excluded.renewed_at, '
                        'active_at = MAX(COALESCE(active_at, 0), COALESCE(excluded.active_at, 0)), '
                        'pid = NULL, device = excluded.device, received_at = excluded.received_at, '
                        'stamped_at = excluded.stamped_at',
                        (claim, renewed, active, str(record.get('device') or ''), time.time(), stamped))
                    stats['updated' if held is not None else 'inserted'] += 1
                elif kind == 'setting':
                    key, value, at = str(record['key']), record['value'], _number(record['updated_at'])
                    if not _setting_ok(key, value):
                        raise ValueError(key)
                    held = conn.execute('SELECT updated_at FROM settings WHERE key = ?', (key,)).fetchone()
                    if held is not None and held['updated_at'] >= at:
                        stats['skipped'] += 1
                        continue
                    conn.execute('INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT (key) '
                                 'DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at', (key, value, at))
                    stats['updated' if held is not None else 'inserted'] += 1
                elif kind == 'read':
                    mark = str(record['id'])
                    if not _READ_MARK.fullmatch(mark):
                        raise ValueError(mark)
                    added = conn.execute("INSERT OR IGNORE INTO seen (session, key) VALUES ('user', ?)",
                                         (f'read:{mark}',)).rowcount
                    stats['inserted' if added else 'skipped'] += 1
                else:
                    raise ValueError(kind)
            except (KeyError, TypeError, ValueError):
                stats['skipped'] += 1
    return stats
