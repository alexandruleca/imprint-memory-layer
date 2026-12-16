"""Notes travel between the person's paired devices: the per-workspace
dataset ``notes`` of the delta sync.

A Note goes as it is, its exact words, versions and Trash included, over the
end-to-end encrypted link, and only to a device whose handshake offers the
dataset. (Its searchable copy is a memory and syncs as one, redacted.)

**Merging.** Each Note carries, per device, when that device last edited its
words (``edits``). When one side has seen every edit of the other, its words
are simply the newer ones. When both hold edits the other has not seen, the
words edited last win and the others become a version, so no words are lost.
Where the Note is (Trash or not), whether its project was picked and its
summary each follow their own latest change. Both devices come to the same
Note whichever merges first. A merge that differs from what arrived counts as
a change, so it goes back; one that does not takes the arriving stamp, and the
two are equal.

**Deleting for good** leaves a marker: which edits the deleted Note had, when
the person last did something else with it, and when it was deleted, so that
the marker ends on every device after ``REMOVED_DAYS``. A Note elsewhere that
the person did nothing more to is deleted too, whatever the local model or a
merge changed since. One they restored or placed later stays, and one with
words the deletion never saw goes to the Trash, unless it changed later still.
"""
from __future__ import annotations

import json
import re
import time

from . import person_notes as notes

CHUNK_BYTES = 4 * 1024 * 1024
# How long a Note that arrived without a title waits before this device titles
# it: the device it was written on usually does.
TITLE_ELSEWHERE_SECONDS = 300
_DEVICE = re.compile(r'[\x21-\x7e]{0,128}')
_TEXT = ('title', 'titled_by', 'body', 'device', 'edited_at')
_VERSION = (*_TEXT, 'kept_at', 'reason')
_REASONS = ('edited', 'tidied', 'restored', notes.ELSEWHERE)


def enabled() -> bool:
    from .config_schema import resolve
    return bool(resolve('sync.notes')[0])


# ── Sending ─────────────────────────────────────────────────────

def manifest(workspace: str) -> dict[str, float]:
    """Every Note, and the marker of every one deleted for good in the last
    ``REMOVED_DAYS``, by its stamp."""
    if not enabled() or not notes._exists(workspace):
        return {}
    with notes._db(workspace) as conn:
        return {row['id']: float(row['stamp']) for row in conn.execute(
            'SELECT id, stamp FROM removed WHERE removed_at>? UNION ALL SELECT id, changed_at AS stamp FROM notes',
            (_markers_since(),))}


def _markers_since() -> float:
    return time.time() - notes.REMOVED_DAYS * 86400


def _state(conn, row) -> dict:
    """A Note as it travels."""
    return {'id': row['id'], 'changed_at': row['changed_at'], **{key: row[key] for key in _TEXT},
            'edits': json.loads(row['edits'] or '{}'), 'made_by': row['made_by'], 'created_at': row['created_at'],
            'trashed_at': row['trashed_at'], 'binned_at': row['binned_at'],
            'picked': bool(row['picked']), 'picked_at': row['picked_at'],
            'summary': row['summary'], 'summary_at': row['summary_at'],
            'summary_current': bool(row['summary']) and row['summary_of'] == row['revision'],
            'versions': sorted(({key: version[key] for key in _VERSION} for version in conn.execute(
                'SELECT * FROM versions WHERE note_id=?', (row['id'],))), key=_version_order, reverse=True)}


def _marker(gone) -> dict:
    """What is left of a Note deleted for good, as it travels."""
    return {'changed_at': gone['stamp'], 'edits': json.loads(gone['edits']), 'acted_at': gone['acted_at'],
            'removed_at': gone['removed_at']}


def _size(record: dict) -> int:
    return len(json.dumps(record).encode('utf-8'))


def export(workspace: str, ids) -> list[list[dict]]:
    """The wanted Notes and markers, in batches of at most ``CHUNK_BYTES``.
    A Note whose versions do not fit goes without its oldest, and says so."""
    batch, size = [], 0
    for note_id in ids:
        with notes._db(workspace) as conn:
            row = conn.execute('SELECT * FROM notes WHERE id=?', (note_id,)).fetchone()
            gone = conn.execute('SELECT * FROM removed WHERE id=?', (note_id,)).fetchone()
            record = _state(conn, row) if row is not None else None
        if record is None:
            if gone is None:
                continue
            record = {'id': note_id, 'removed': True, **_marker(gone)}
        weight = _size(record)
        while weight > CHUNK_BYTES and record.get('versions'):
            record['versions'].pop()
            record['versions_cut'] = True
            weight = _size(record)
        if batch and size + weight > CHUNK_BYTES:
            yield batch
            batch, size = [], 0
        batch.append(record)
        size += weight
    if batch:
        yield batch


# ── Receiving ───────────────────────────────────────────────────

def _time(value, *, optional: bool = False):
    if value is None and optional:
        return None
    # Up to the year 2286. Much later, a stamp is too large a number to move by a millisecond.
    if type(value) not in (int, float) or not 0 <= value < 1e10:
        raise ValueError('time')
    return float(value)


def _name(value) -> str:
    if not isinstance(value, str) or not _DEVICE.fullmatch(value):
        raise ValueError('device')
    return value


def _one_of(value, allowed):
    if value not in allowed:
        raise ValueError(f'{value!r} is not one of {allowed}')
    return value


def _words(record) -> dict:
    return {'title': notes._clean_title(record['title']), 'titled_by': _one_of(record['titled_by'], ('', 'person', 'model')),
            'body': notes._clean_body(record['body']), 'device': _name(record['device']),
            'edited_at': _time(record['edited_at'])}


def _checked(record) -> dict:
    """A record from a peer; ValueError, KeyError or TypeError when it is not one."""
    note_id, edits = record['id'], record['edits']
    if not isinstance(note_id, str) or not notes._ID.fullmatch(note_id) or not isinstance(edits, dict) or len(edits) > 100:
        raise ValueError('not a note')
    base = {'id': note_id, 'changed_at': _time(record['changed_at']),
            'edits': {_name(device): _time(at) for device, at in edits.items()}}
    if record.get('removed') is True:
        return {**base, 'removed': True, 'acted_at': _time(record['acted_at']), 'removed_at': _time(record['removed_at'])}
    versions, summary = record['versions'], record['summary']
    if not isinstance(versions, list) or not isinstance(summary, str):
        raise ValueError('not a note')
    return {**base, **_words(record), 'made_by': _one_of(record['made_by'], notes.MAKERS),
            'created_at': _time(record['created_at']), 'trashed_at': _time(record['trashed_at'], optional=True),
            'binned_at': _time(record['binned_at']), 'picked': record['picked'] is True,
            'picked_at': _time(record['picked_at']), 'summary': notes._clean_body(summary),
            'summary_at': _time(record['summary_at']), 'summary_current': record['summary_current'] is True,
            'versions': [{**_words(version), 'kept_at': _time(version['kept_at']),
                          'reason': _one_of(version['reason'], _REASONS)} for version in versions[:notes.VERSIONS]],
            'versions_cut': record.get('versions_cut') is True}


def _covers(one: dict, other: dict) -> bool:
    """Whether ``one`` has seen every edit in ``other``."""
    return all(one.get(device, 0) >= at for device, at in other.items())


def _saw(marker: dict, note: dict) -> bool:
    """Whether a deletion for good had seen all the person did to this Note."""
    return _covers(marker['edits'], note['edits']) and notes.acted_at(note) <= marker['acted_at']


def _version_order(version: dict):
    return version['kept_at'], version['edited_at'], version['title'], version['body']


def _text_of(version) -> tuple:
    """What makes two versions the same one."""
    return version['edited_at'], version['title'], version['body']


def _merged(a: dict, b: dict) -> dict:
    """The one Note two devices' copies come to, the same whichever is ``a``."""
    sees_b, sees_a = _covers(a['edits'], b['edits']), _covers(b['edits'], a['edits'])
    versions = [*a['versions'], *b['versions']]
    if sees_b != sees_a:
        words = a if sees_b else b
    elif (a['body'], a['edited_at']) == (b['body'], b['edited_at']):
        # The same words: a title the person typed, then any title, stays.
        words = max(a, b, key=lambda note: (note['titled_by'] == 'person', bool(note['title']), note['title']))
    else:
        words, other = sorted((a, b), key=lambda note: (note['edited_at'], note['body'], note['title']), reverse=True)
        if other['body'].strip() or other['title']:
            versions.append({**{key: other[key] for key in _TEXT}, 'kept_at': words['edited_at'], 'reason': notes.ELSEWHERE})
    unique = {_text_of(version): version for version in sorted(versions, key=_version_order)}
    trash = max(a, b, key=lambda note: (note['binned_at'], note['trashed_at'] or 0))
    picked = max(a, b, key=lambda note: (note['picked_at'], note['picked']))
    summed = max(a, b, key=lambda note: (note['summary_at'], note['summary'], note['summary_current']))
    first = min(a, b, key=lambda note: (note['created_at'], note['made_by']))
    return {'id': a['id'], **{key: words[key] for key in _TEXT},
            'edits': {device: max(a['edits'].get(device, 0), b['edits'].get(device, 0))
                      for device in sorted({*a['edits'], *b['edits']})},
            'made_by': first['made_by'], 'created_at': first['created_at'],
            'trashed_at': trash['trashed_at'], 'binned_at': trash['binned_at'],
            'picked': picked['picked'], 'picked_at': picked['picked_at'],
            'summary': summed['summary'], 'summary_at': summed['summary_at'],
            'summary_current': summed['summary_current'] and summed['body'] == words['body'],
            'versions': sorted(unique.values(), key=_version_order, reverse=True)[:notes.VERSIONS]}


def _same(merged: dict, record: dict) -> bool:
    """Whether a merge is what ``record`` already says; versions that did not
    fit in it do not count."""
    skip = {'changed_at', 'versions_cut', *(('versions',) if record.get('versions_cut') else ())}
    return all(value == record[key] for key, value in merged.items() if key not in skip)


def _store(conn, held, note: dict, stamp: float) -> None:
    """Write a merged Note. The revision moves when what the person edits did,
    so that a window open on it notices; not for the title the local model
    gives a Note without one."""
    now = time.time()
    edited = held is None or (held['body'], held['trashed_at']) != (note['body'], note['trashed_at']) or (
        held['title'] != note['title'] and (held['title'] or note['titled_by'] != 'model'))
    revision = (held['revision'] + 1 if edited else held['revision']) if held is not None else 1
    retitled = held is not None and held['title'] != note['title']
    # Trashed once more since, its days start again.
    trashed_here = held['trashed_here'] if held is not None and held['binned_at'] == note['binned_at'] else None
    values = {**{key: note[key] for key in _TEXT}, 'edits': json.dumps(note['edits']), 'made_by': note['made_by'],
              'created_at': note['created_at'], 'changed_at': stamp, 'trashed_at': note['trashed_at'],
              'trashed_here': (trashed_here or now) if note['trashed_at'] else None,
              'binned_at': note['binned_at'], 'picked': int(note['picked']), 'picked_at': note['picked_at'],
              'summary': note['summary'], 'summary_at': note['summary_at'],
              'summary_of': revision if note['summary_current'] else 0, 'revision': revision,
              'indexed': 0 if held is None or retitled else held['indexed'], 'index_at': now,
              'gone_at': None if edited or retitled else held['gone_at'],
              'renewed': held['renewed'] + int(retitled) if held is not None else 0,
              'fullest': '' if edited else held['fullest'],
              'settled': held['settled'] if held is not None else 0,
              'settle_at': now + (TITLE_ELSEWHERE_SECONDS if edited else 0),
              # What arrived is where this device's next sitting starts, so its words are kept.
              'sitting_at': 0 if edited else held['sitting_at'],
              'saved_here': held['saved_here'] if held is not None else 0, 'error': held['error'] if held is not None else ''}
    conn.execute(f'INSERT OR REPLACE INTO notes (id, {", ".join(values)}) VALUES (?, {", ".join("?" * len(values))})',
                 (note['id'], *values.values()))
    _store_versions(conn, note)
    conn.execute('DELETE FROM removed WHERE id=?', (note['id'],))


def _store_versions(conn, note: dict) -> None:
    """Write a merged Note's versions. One that was here keeps its number: an
    open page restores it by that."""
    numbers = {_text_of(row): row['number'] for row in conn.execute('SELECT * FROM versions WHERE note_id=?', (note['id'],))}
    stay = [(version, numbers.get(_text_of(version))) for version in reversed(note['versions'])]
    conn.execute(f'DELETE FROM versions WHERE note_id=? AND number NOT IN ({", ".join("?" * len(stay))})',
                 (note['id'], *(number or 0 for _, number in stay)))
    conn.executemany(f'INSERT OR REPLACE INTO versions (number, note_id, {", ".join(_VERSION)}) '
                     f'VALUES (?, ?, {", ".join("?" * len(_VERSION))})',
                     [(number, note['id'], *(version[key] for key in _VERSION)) for version, number in stay])


def _take(workspace: str, record: dict) -> str:
    """Merge one Note into this device's; returns what it counts as."""
    with notes._db(workspace) as conn:
        conn.execute('BEGIN IMMEDIATE')
        held = conn.execute('SELECT * FROM notes WHERE id=?', (record['id'],)).fetchone()
        gone = conn.execute('SELECT * FROM removed WHERE id=?', (record['id'],)).fetchone()
        if held is None:
            return _take_back(conn, record, _marker(gone) if gone is not None else None)
        local = _state(conn, held)
        merged = _merged(local, record)
        if _same(merged, record):
            if record['changed_at'] <= held['changed_at'] and _same(merged, local):
                return 'skipped'
            _store(conn, held, merged, max(record['changed_at'], held['changed_at']))
        elif _same(merged, local) and held['changed_at'] > record['changed_at']:
            return 'skipped'  # It goes to the other device as the newer one.
        else:
            _store(conn, held, merged, notes._stamp(max(record['changed_at'], held['changed_at'])))
    return 'updated'


def _take_back(conn, record: dict, marker: dict | None) -> str:
    """A Note that is not here: new, or deleted for good here before."""
    stamp = record['changed_at']
    if marker is not None and _saw(marker, record):
        if marker['changed_at'] >= stamp:
            return 'skipped'
        # Only the local model or a merge changed it since: the deletion goes back as the later change.
        notes._mark_removed(conn, record['id'], {**marker, 'changed_at': notes._stamp(stamp)})
        return 'updated'
    if marker is not None and marker['changed_at'] >= stamp:
        stamp = notes._stamp(marker['changed_at'])
        if not _covers(marker['edits'], record['edits']):
            # Words the deletion never saw: back, into the Trash.
            record = {**record, 'trashed_at': record['trashed_at'] or stamp, 'binned_at': stamp}
    _store(conn, None, record, stamp)
    return 'inserted'


def _take_removal(workspace: str, record: dict) -> str:
    """Delete for good here what was deleted for good there."""
    with notes._db(workspace) as conn:
        conn.execute('BEGIN IMMEDIATE')
        held = conn.execute('SELECT * FROM notes WHERE id=?', (record['id'],)).fetchone()
        if held is None:
            if record['removed_at'] <= _markers_since():
                return 'skipped'  # An ended marker, from a device with another clock.
            gone = conn.execute('SELECT stamp FROM removed WHERE id=?', (record['id'],)).fetchone()
            if gone is not None and gone['stamp'] >= record['changed_at']:
                return 'skipped'
            notes._mark_removed(conn, record['id'], record)
            return 'updated'
        if held['changed_at'] > record['changed_at']:
            return 'skipped'  # Changed since: it goes to the other device, which decides (``_take_back``).
        local = _state(conn, held)
        if not _saw(record, local):
            now, stamp = time.time(), notes._stamp(record['changed_at'])
            if _covers(record['edits'], local['edits']):
                # Restored or placed since the deletion: it stays, and goes back as the later change.
                conn.execute('UPDATE notes SET changed_at=? WHERE id=?', (stamp, record['id']))
            else:
                # Words the deletion never saw go to the Trash instead.
                conn.execute('UPDATE notes SET trashed_at=COALESCE(trashed_at, ?), trashed_here=COALESCE(trashed_here, ?), '
                             'binned_at=?, changed_at=?, revision=revision+1, index_at=? WHERE id=?',
                             (stamp, now, stamp, stamp, now, record['id']))
            return 'updated'
    return 'updated' if notes.erase(workspace, record['id'], record) else 'skipped'


def import_records(records: list, workspace: str) -> dict[str, int]:
    """Merge what a paired device sent; what is not a Note is skipped."""
    stats = {'inserted': 0, 'updated': 0, 'skipped': 0}
    for record in records:
        try:
            checked = _checked(record)
        except (KeyError, TypeError, ValueError):
            stats['skipped'] += 1
            continue
        stats[(_take_removal if checked.get('removed') else _take)(workspace, checked)] += 1
    notes.poke()
    return stats
