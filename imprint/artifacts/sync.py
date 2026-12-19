"""Artifacts between paired devices (ADR 0408).

Each Workspace's Artifacts travel as the delta sync's dataset ``artifacts``
(``imprint.sync_delta``) while ``artifacts.sync`` is on, as it is by
default. Its manifest lists every event as ``e:<event>``, and every file a
kept Version needs here as ``f:<sha256>`` with the bytes this device holds
of it: its size when whole, what a download in progress holds, or ``NONE``.
Files of pruned Versions and deleted Artifacts are never listed, so no
device asks for them.

Events merge by union, as the Board's do (ADR 0209): a device keeps every
event it lacks, moves its clock past theirs and recomputes the Artifacts
they touch, so devices that hold the same events show the same Artifacts,
Versions published at once on two devices included. Two Artifacts given one
id on two devices are told apart as Tasks are (ADR 0218).

A device sends the files the other device's manifest asks for, from the
offset it holds, and those of the Versions and thumbnails among the events it
sends. They go in pieces of at most ``PIECE`` bytes, and each stream, which
the other device stores and acknowledges before the next (ADR 0116), holds
at most ``PIECE`` bytes of them: one piece of a large file, or several small
files whole. The receiving device appends a piece to a partial file only
where that file ends and keeps the file only when its size and SHA-256
match, so an interrupted download resumes where it stopped. A piece of a
file no kept Version needs here is dropped.

A delete is an event and never expires. An exchange may delete at most half
of a Workspace's Artifacts, unless fewer than ``sync_deletions.MASS_MIN``
(ADR 0176): the sender sends an exchange's deletions together, before its
other events, and the receiving device refuses every one of them that would
remove an Artifact it holds when they are more.

Comments (ADR 0417) come only in their one form, written by whoever may
write each event (``comments.valid_event``), and only about what exists
here: a Comment on a Version this device holds the publishing of (a
visitor's through one of the Artifact's links), and the addressing,
resolving, reopening or deleting of a Comment it holds or held.

A Demo's Versions (ADR 0419) come only from the person: a ``published``
event of Kind ``demo``, or naming what it ``presents``, or of any Kind about
an Artifact that is a Demo, from anyone else is refused, as is a
``demo_ref`` not by the person or Imprint.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import os
import re
import threading

from .. import event_clock, peer_clock
from .. import public_link
from ..sqlite_rows import fetch
from ..tasks.actors import ACTORS, SYSTEM, _actor
from . import comments as C, deck, demos as D, files as F
from .bundle import link_id, unb64
from .links import SHARE_HOST
from .state import COMMENT_ACTORS, DEMO_REF_ACTORS
from .store import ARTIFACT_ID, ID_ALPHABET, ID_LENGTH, VERSION_ID, append, file_path, has_file, part_path, \
    project, reading, remove_unneeded, state_of, writing


PIECE = 1024 * 1024
# The bytes held of a file this device needs and holds nothing of.
NONE = -1.0

_FIELDS = ('id', 'artifact', 'kind', 'data', 'hlc', 'device', 'actor', 'recorded_at')
_HEX32 = re.compile(r'[0-9a-f]{32}')
_SHA = re.compile(r'[0-9a-f]{64}')
_KIND = re.compile(r'[a-z][a-z_]{0,31}')
_TEXT = 64 * 1024
# Public links (ADR 0412): a link id is 24 base32 characters, a key or proof
# 32 bytes in base64url, a share host as links.SHARE_HOST gives it.
_LINK = re.compile(r'[a-z2-7]{24}')
_SECRET = re.compile(r'[A-Za-z0-9_-]{43}')
# Who may write each link event, and how far ahead a link may expire.
_LINK_ACTORS = {'shared': {'user'}, 'shared_external': {'user'}, 'unshared': {'user', 'system'}, 'share_views': {'system'}}
_LONGEST_LINK = 7 * 86400 + 300

log = logging.getLogger(__name__)


def enabled() -> bool:
    from ..config_schema import resolve
    return bool(resolve('artifacts.sync')[0])


# ── What a device holds ──

def _whole(workspace: str, sha: str) -> int | None:
    try:
        return file_path(workspace, sha).stat().st_size
    except FileNotFoundError:
        return None


def _held(workspace: str, sha: str) -> float:
    size = _whole(workspace, sha)
    if size is not None:
        return float(size)
    try:
        partial = part_path(workspace, sha).stat().st_size
    except FileNotFoundError:
        return NONE
    if not partial:
        return NONE
    settled = _settle(workspace, sha)
    return float(settled) if settled else NONE


def _settle(workspace: str, sha: str) -> int:
    """The bytes a partial download holds that the next exchange can resume
    from. A partial that already matches its SHA-256, kept back when its
    last piece arrived (the process stopped, or the replace failed), is the
    file now; one that cannot grow into the file is dropped, so the device
    asks for the file again instead of listing bytes no sender tops up."""
    part = part_path(workspace, sha)
    with _piece_lock(workspace):
        try:
            partial = part.stat().st_size
        except FileNotFoundError:
            return 0
        needed, known = _needs(workspace, sha)
        if needed and _sha256(part) == sha:
            return partial if _promote(workspace, sha, partial) == 'files' else 0
        if not needed or (known is not None and partial >= known):
            part.unlink(missing_ok=True)
            return 0
        return partial


def manifest(workspace: str) -> dict[str, float]:
    """Every event, and every file a kept Version needs with the bytes held
    of it, when this device syncs Artifacts; empty, without making a store,
    when there is none."""
    if not enabled():
        return {}
    with reading(workspace) as conn:
        if conn is None:
            return {}
        found = {f"e:{row['id']}": 0.0 for row in fetch(conn, 'SELECT id FROM events')}
        needed = [row['sha'] for row in fetch(conn, 'SELECT DISTINCT sha FROM refs')]
    found.update({f'f:{sha}': _held(workspace, sha) for sha in needed})
    return found


# ── Sending ──

def _entry(key: str) -> tuple[str, int]:
    sha, _, offset = key[2:].partition('@')
    try:
        return sha, max(0, int(offset or 0))
    except ValueError:
        return sha, 0


def _brought(workspace: str, ids: set[str]) -> set[str]:
    """The files of the Versions and thumbnails among the events ``ids``."""
    found: set[str] = set()
    if not ids:
        return found
    with reading(workspace) as conn:
        if conn is None:
            return found
        for row in conn.execute("SELECT id, kind, data FROM events WHERE kind IN ('published', 'thumbnail')"):
            if row['id'] in ids:
                data = json.loads(row['data'])
                if row['kind'] == 'published':
                    found.update(item['sha256'] for item in deck.every_file(data))
                else:
                    found.add(data['sha256'])
    return found


def plan(workspace: str, keys: list[str], remote: dict[str, float]) -> list[str]:
    """What to send of the wanted ``keys``, by the other device's manifest
    ``remote``: the events, then each file held whole here that the other
    device asks for or that comes with a Version or thumbnail among those
    events, as ``f:<sha256>@<offset>``, from the bytes it holds."""
    events = sorted(key for key in keys if key.startswith('e:'))
    shas = sorted({key[2:] for key in keys if key.startswith('f:')})
    brought = _brought(workspace, {key[2:] for key in events}) if shas else set()
    planned = []
    for sha in shas:
        size = _whole(workspace, sha)
        theirs = remote.get(f'f:{sha}')
        if size is None or (theirs is None and sha not in brought):
            continue  # not held whole here, or not asked for: pruned or deleted there
        offset = int(theirs) if theirs is not None and 0 < theirs < size else 0
        planned.append(f'f:{sha}@{offset}')
    return events + planned


def pending(workspace: str, planned: list[str]) -> int:
    """How many records the planned keys send: one per event and one per piece."""
    total = 0
    for key in planned:
        if key.startswith('e:'):
            total += 1
        elif key.startswith('f:'):
            sha, offset = _entry(key)
            size = _whole(workspace, sha)
            if size is not None:
                start = offset if offset < size else 0
                total += max(1, math.ceil((size - start) / PIECE))
    return total


def _record(row) -> dict:
    return {'type': 'event', **dict(row), 'data': json.loads(row['data'])}


def export(workspace: str, planned: list[str], chunk: int):
    """The planned records, a list per stream: the deletions together, so
    the other device weighs them at once; the other events oldest first,
    ``chunk`` at a time; then the files' pieces, at most ``PIECE`` bytes of
    them a stream."""
    ids = {key[2:] for key in planned if key.startswith('e:')}
    if ids:
        with reading(workspace) as conn:
            rows = [] if conn is None else [_record(row) for row in conn.execute(
                'SELECT * FROM events ORDER BY hlc, id') if row['id'] in ids]
        deletions = [row for row in rows if row['kind'] == 'deleted']
        if deletions:
            yield deletions
        rest = [row for row in rows if row['kind'] != 'deleted']
        for start in range(0, len(rest), chunk):
            yield rest[start:start + chunk]
    batch, held = [], 0
    for key in planned:
        if not key.startswith('f:'):
            continue
        for record, length in _pieces(workspace, *_entry(key)):
            if batch and held + length > PIECE:
                yield batch
                batch, held = [], 0
            batch.append(record)
            held += length
    if batch:
        yield batch


def _pieces(workspace: str, sha: str, offset: int):
    """A file from ``offset`` in pieces, with their lengths, each read when
    its turn comes, so no file stays open while the other device stores one.
    Nothing when the file went since the plan."""
    path = file_path(workspace, sha)
    at = None
    while True:
        try:
            with open(path, 'rb') as handle:
                size = os.fstat(handle.fileno()).st_size
                if at is None:
                    at = offset if offset < size else 0
                handle.seek(at)
                piece = handle.read(min(PIECE, size - at))
        except FileNotFoundError:
            return
        yield {'type': 'piece', 'sha256': sha, 'size': size, 'offset': at,
               'data': base64.b64encode(piece).decode('ascii')}, len(piece)
        at += len(piece)
        if at >= size or not piece:
            return


# ── Receiving ──

def import_records(records: list[dict], workspace: str) -> dict[str, int]:
    """Store what a paired device sent: events it lacked, merged by union,
    and pieces of files. Malformed records, pieces of files no kept Version
    needs here and deletions refused as too many are skipped. When
    deletions are refused, ``deletions_refused`` and ``held`` say how many
    of how many Artifacts."""
    stats = {'inserted': 0, 'pieces': 0, 'files': 0, 'skipped': 0}
    if not enabled():
        stats['skipped'] = len(records)
        return stats
    events = [r for r in records if isinstance(r, dict) and r.get('type') == 'event']
    pieces = [r for r in records if isinstance(r, dict) and r.get('type') == 'piece']
    stats['skipped'] += len(records) - len(events) - len(pieces)
    if events:
        _merge(events, workspace, stats)
    for piece in pieces:
        stats[_store_piece(piece, workspace)] += 1
    return stats


def too_many(asked: int, held: int) -> bool:
    """Whether one exchange may not delete ``asked`` of the ``held`` Artifacts."""
    from ..sync_deletions import MASS_MIN, MASS_SHARE
    return asked >= MASS_MIN and asked > MASS_SHARE * held


def refusal(asked: int, held: int) -> str:
    return (f'The other device asked to delete {asked:,} of the {held:,} Artifacts here; one sync deletes at most '
            f'half of a Workspace\'s Artifacts, so they were kept')


def _merge(records: list[dict], workspace: str, stats: dict) -> None:
    good = []
    for record in records:
        event = _checked(record)
        if event is None:
            stats['skipped'] += 1
        else:
            good.append(event)
    released: set[str] = set()
    latest = peer_clock.latest()
    with writing(workspace) as conn:
        refused = _doomed(conn, good)
        held = conn.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0]
        if too_many(len(refused), held):
            stats.update(deletions_refused=len(refused), held=held)
            log.warning('%s', refusal(len(refused), held))
        else:
            refused = set()
        touched, commented = set(), {}
        demos = _demos_among(conn, good)
        # Events about a Comment wait until the Comments among these events
        # are folded, so they are checked against the Artifact as it is then.
        about = [event for event in good if event['kind'] in COMMENT_ACTORS and event['kind'] != 'commented']
        waiting = {event['id'] for event in about}
        for event in good:
            if event['kind'] == 'deleted' and event['artifact'] in refused:
                stats['skipped'] += 1
                continue
            if event['id'] in waiting:
                continue
            if event['kind'] == 'commented' and not _commentable(conn, event, good):
                stats['skipped'] += 1
                continue
            if event['kind'] == 'published' and event['actor'] != 'user' and event['artifact'] in demos:
                stats['skipped'] += 1  # only the person saves a Demo's Versions (ADR 0419)
                continue
            if _insert(conn, event, stats, latest):
                touched.add(event['artifact'])
                if event['kind'] == 'commented':
                    commented.setdefault(event['artifact'], []).append(event['data']['version'])
        for uid in sorted(touched):
            project(conn, uid, released)
        later = set()
        for event in about:
            if not _comment_known(conn, event):
                stats['skipped'] += 1
            elif _insert(conn, event, stats, latest):
                later.add(event['artifact'])
        for uid in sorted(later):
            project(conn, uid, released)
        touched |= later
        if touched:
            _tell_apart(conn, released)
        new_comments = {uid: state_of(conn, uid) for uid in commented
                        if conn.execute('SELECT 1 FROM artifacts WHERE uid = ?', (uid,)).fetchone()}
    remove_unneeded(workspace, released)
    for uid, state in new_comments.items():
        C.poke(state, commented[uid])


def _demos_among(conn, events: list[dict]) -> set[str]:
    """The Artifacts among ``events`` that are Demos, here or by a
    Version of Kind demo among them."""
    uids = {event['artifact'] for event in events if event['kind'] == 'published'}
    found = {event['artifact'] for event in events if event['kind'] == 'published' and event['data']['kind'] == D.KIND}
    for uid in uids - found:
        row = conn.execute('SELECT state FROM artifacts WHERE uid = ?', (uid,)).fetchone()
        if row is not None and json.loads(row['state']).get('kind') == D.KIND:
            found.add(uid)
    return found


def _insert(conn, event: dict, stats: dict, latest) -> bool:
    cursor = conn.execute(
        'INSERT OR IGNORE INTO events (id, artifact, kind, data, hlc, device, actor, session, agent, client, '
        'recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (event['id'], event['artifact'], event['kind'], json.dumps(event['data'], ensure_ascii=False),
         event['hlc'], event['device'], event['actor'], event['session'], event['agent'], event['client'],
         event['recorded_at']))
    if not cursor.rowcount:
        stats['skipped'] += 1
        return False
    stats['inserted'] += 1
    event_clock.observe(conn, event['hlc'], latest)
    return True


def _logged(conn, artifact: str, kind: str, field: str, value: str, batch: list[dict]) -> bool:
    """Whether the Artifact's log here, or the events arriving with it,
    holds a ``kind`` event whose ``field`` is ``value``."""
    if any(event['artifact'] == artifact and event['kind'] == kind and event['data'].get(field) == value
           for event in batch):
        return True
    return conn.execute(f"SELECT 1 FROM events WHERE artifact = ? AND kind = ? AND json_extract(data, '$.{field}') = ?",
                        (artifact, kind, value)).fetchone() is not None


def _commentable(conn, event: dict, batch: list[dict]) -> bool:
    """A Comment is on a Version whose publishing this device holds or
    receives now; a visitor's came through one of the Artifact's links."""
    data, artifact = event['data'], event['artifact']
    if not _logged(conn, artifact, 'published', 'version', data['version'], batch):
        return False
    return data['author']['kind'] != 'visitor' or any(
        _logged(conn, artifact, kind, 'link', data['author']['link'], batch) for kind in ('shared', 'shared_external'))


def _comment_known(conn, event: dict) -> bool:
    """An event about a Comment names one the Artifact holds or held here
    (its id as the fold gives it), or one of an Artifact deleted here; an
    addressing names a Version published here."""
    row = conn.execute('SELECT state FROM artifacts WHERE uid = ?', (event['artifact'],)).fetchone()
    if row is None:
        return conn.execute("SELECT 1 FROM events WHERE artifact = ? AND kind = 'deleted'",
                            (event['artifact'],)).fetchone() is not None
    state = json.loads(row['state'])
    known = {comment['id'] for comment in state.get('comments') or []} | set(state.get('comments_deleted') or [])
    if event['data']['comment'] not in known:
        return False
    return event['kind'] != 'comment_addressed' or any(version['id'] == event['data']['version']
                                                        for version in state.get('versions') or [])


def _doomed(conn, events: list[dict]) -> set[str]:
    """The Artifacts held here that deletions new to this device remove."""
    uids = {event['artifact'] for event in events if event['kind'] == 'deleted'
            and conn.execute('SELECT 1 FROM events WHERE id = ?', (event['id'],)).fetchone() is None}
    return {uid for uid in uids if conn.execute('SELECT 1 FROM artifacts WHERE uid = ?', (uid,)).fetchone()}


def _derived_id(uid: str, attempt: int) -> str:
    """An id drawn from an Artifact's own identity: every device derives the same one."""
    digest = hashlib.sha256(f'{uid}:{attempt}'.encode()).digest()
    return 'A-' + ''.join(ID_ALPHABET[byte % len(ID_ALPHABET)] for byte in digest[:ID_LENGTH])


def _tell_apart(conn, released: set[str]) -> None:
    """Artifacts from two devices that drew the same id: the older (by its
    creation's clock, then its identity) keeps it, and each other one takes
    an id derived from its own identity, recorded by Imprint (as ADR 0218
    does for Tasks)."""
    def created(uid: str) -> str:
        row = conn.execute("SELECT hlc FROM events WHERE artifact = ? AND kind = 'created' ORDER BY hlc, id LIMIT 1",
                           (uid,)).fetchone()
        return row['hlc'] if row else ''

    for (artifact_id,) in conn.execute('SELECT id FROM artifacts GROUP BY id HAVING COUNT(*) > 1').fetchall():
        uids = sorted((row['uid'] for row in conn.execute('SELECT uid FROM artifacts WHERE id = ?', (artifact_id,))),
                      key=lambda uid: (created(uid), uid))
        taken = {row['id'] for row in conn.execute('SELECT id FROM artifacts')}
        for uid in uids[1:]:
            attempt, new = 0, _derived_id(uid, 0)
            while new in taken:
                attempt += 1
                new = _derived_id(uid, attempt)
            taken.add(new)
            append(conn, uid, 'reidentified', {'id': new, 'was': artifact_id}, _actor(SYSTEM))
            project(conn, uid, released)


def _text(value, *, optional: bool = False) -> bool:
    return (optional and value is None) or (isinstance(value, str) and len(value) <= _TEXT)


def _tags(value) -> bool:
    return value is None or (isinstance(value, list) and len(value) <= 100 and all(_text(tag) for tag in value))


def _version_files(files) -> bool:
    if not isinstance(files, list) or not all(isinstance(item, dict) for item in files):
        return False
    sizes = {}
    for item in files:
        path, sha, size = item.get('path'), item.get('sha256'), item.get('size')
        if not (isinstance(path, str) and isinstance(sha, str) and _SHA.fullmatch(sha) and type(size) is int
                and size >= 0 and isinstance(item.get('type'), str) and F.MEDIA_TYPE.fullmatch(item['type'])
                and path not in sizes):
            return False
        try:
            if F.clean_path(path) != path:
                return False
        except ValueError:
            return False
        sizes[path] = size
    try:
        F.check_limits(sizes)
    except ValueError:
        return False
    return True


def _notes(value) -> bool:
    """A deck's speaker notes, which its Version names apart from its files (ADR 0457)."""
    return value is None or (isinstance(value, dict) and isinstance(value.get('sha256'), str)
                             and bool(_SHA.fullmatch(value['sha256'])) and type(value.get('size')) is int
                             and 0 <= value['size'] <= F.MAX_FILE)


def _published(data: dict) -> bool:
    return (isinstance(data.get('version'), str) and bool(VERSION_ID.fullmatch(data['version']))
            and type(data.get('number')) is int
            and data['number'] >= 1 and _text(data.get('parent'), optional=True) and _text(data.get('kind'))
            and _version_files(data.get('files'))
            and isinstance(data.get('entry'), str) and data['entry'] in {item['path'] for item in data['files']}
            and all(_text(data.get(key), optional=True) for key in ('note', 'task', 'restored_from'))
            and D.valid_presents(data.get('presents')) and _notes(data.get('notes')))


# What each event the fold reads needs in its data; an event of a kind a
# newer release writes is kept as sent, and the fold leaves it.
def _number(value) -> bool:
    """A finite JSON number a float holds exactly enough: an integer above
    2**53 would make math.isfinite raise, not answer."""
    return (type(value) is float and math.isfinite(value)) or (type(value) is int and abs(value) < 2 ** 53)


def _link_of(proof: str) -> str | None:
    """The link id a proof gives, or None when the proof is not one
    spelling of 32 bytes."""
    try:
        return link_id(unb64(proof))
    except ValueError:
        return None


_DATA = {
    'created': lambda d: (isinstance(d.get('id'), str) and bool(ARTIFACT_ID.fullmatch(d['id']))
                          and _text(d.get('title')) and _text(d.get('description'))
                          and _text(d.get('project'), optional=True) and _tags(d.get('tags'))),
    'published': _published,
    'kept': lambda d: _text(d.get('version')) and isinstance(d.get('kept'), bool),
    'thumbnail': lambda d: _text(d.get('version')) and isinstance(d.get('sha256'), str)
    and bool(_SHA.fullmatch(d['sha256'])),
    'renamed': lambda d: _text(d.get('title')),
    'described': lambda d: _text(d.get('description')),
    'moved': lambda d: _text(d.get('project'), optional=True),
    'tagged': lambda d: _tags(d.get('tags')),
    'pinned': lambda d: isinstance(d.get('pinned'), bool),
    'reidentified': lambda d: (isinstance(d.get('id'), str) and bool(ARTIFACT_ID.fullmatch(d['id']))
                               and _text(d.get('was'))),
    'shared': lambda d: (isinstance(d.get('version'), str) and bool(VERSION_ID.fullmatch(d['version']))
                         and all(isinstance(d.get(k), str) and _SECRET.fullmatch(d[k]) for k in ('key', 'proof'))
                         and isinstance(d.get('link'), str) and d['link'] == _link_of(d['proof'])
                         and isinstance(d.get('host'), str) and bool(SHARE_HOST.fullmatch(d['host']))
                         and _number(d.get('expires_at'))),
    'unshared': lambda d: (isinstance(d.get('link'), str) and bool(_LINK.fullmatch(d['link']))
                           and d.get('reason') in ('revoked', 'expired')),
    'share_views': lambda d: (isinstance(d.get('link'), str) and bool(_LINK.fullmatch(d['link']))
                              and isinstance(d.get('device'), str) and 0 < len(d['device']) <= 256
                              and type(d.get('count')) is int and 0 <= d['count'] < 2 ** 53),
    'demo_ref': D.valid_ref,
}


def valid_external_event(event: dict) -> bool:
    """Apply the same checks to events a previous reader stored as unknown."""
    return _checked(event) is not None


def _checked(record: dict) -> dict | None:
    """An event another device sent, in the form this store keeps, or None
    when it is malformed."""
    if not all(field in record for field in _FIELDS):
        return None
    event = {field: record[field] for field in _FIELDS}
    for field in ('session', 'agent', 'client'):
        if not _text(record.get(field), optional=True):
            return None
        event[field] = record.get(field)
    hlc, recorded = event['hlc'], event['recorded_at']
    if not (isinstance(event['id'], str) and _HEX32.fullmatch(event['id'])
            and isinstance(event['artifact'], str) and _HEX32.fullmatch(event['artifact'])
            and isinstance(event['kind'], str) and _KIND.fullmatch(event['kind'])
            and isinstance(hlc, str) and hlc.isascii() and event_clock.HLC.fullmatch(hlc)
            and isinstance(event['device'], str) and len(event['device']) <= 256
            and isinstance(event['actor'], str) and event['actor'] in ACTORS
            and isinstance(event['data'], dict)
            and _number(recorded)):
        return None
    sharing = event['kind'] in ('shared', 'shared_external')
    check = _DATA.get('shared' if sharing else event['kind'])
    if check is not None and not check(event['data']):
        return None
    if event['kind'] in COMMENT_ACTORS and not C.valid_event(event['kind'], event['data'], event['actor']):
        return None  # only in their one form, and only by whoever may write each
    if event['kind'] in _LINK_ACTORS and event['actor'] not in _LINK_ACTORS[event['kind']]:
        return None  # only the person shares; only Imprint counts views
    if event['kind'] == 'demo_ref' and event['actor'] not in DEMO_REF_ACTORS:
        return None  # only the person's Demos keep a Version (ADR 0419)
    if event['kind'] == 'published' and (event['data']['kind'] == D.KIND or 'presents' in event['data']) \
            and event['actor'] != 'user':
        return None  # only the person saves a Demo's Versions (ADR 0419)
    if sharing:
        data = event['data']
        if not 0 < data['expires_at'] - recorded <= _LONGEST_LINK:
            return None
        if not public_link.valid_route(data, event['kind'] == 'shared_external'):
            return None
        try:
            if len(unb64(data['key'])) != 32:
                return None
        except ValueError:
            return None
    event['recorded_at'] = float(recorded)
    return event


def _needs(workspace: str, sha: str) -> tuple[bool, int | None]:
    """Whether a kept Version here needs the file, and its size when a
    Version lists it (a thumbnail's is not recorded)."""
    with reading(workspace) as conn:
        row = conn.execute('SELECT artifact FROM refs WHERE sha = ? LIMIT 1', (sha,)).fetchone() if conn else None
        if row is None:
            return False, None
        state = state_of(conn, row['artifact'])
    for version in state.get('versions', []):
        for item in deck.every_file(version):
            if item['sha256'] == sha:
                return True, item['size']
    return True, None


def _sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(PIECE), b''):
            digest.update(block)
    return digest.hexdigest()


# Pieces of one workspace's files are stored one at a time: two paired
# devices may send the same file at once, each import in its own thread,
# and a partial file must not change between its check and its keeping.
_PIECE_LOCKS: dict[str, threading.Lock] = {}
_PIECE_LOCKS_GUARD = threading.Lock()


def _piece_lock(workspace: str) -> threading.Lock:
    with _PIECE_LOCKS_GUARD:
        return _PIECE_LOCKS.setdefault(workspace, threading.Lock())


def _promote(workspace: str, sha: str, size: int | None) -> str:
    """Keep the partial file as the file when a kept Version still needs it
    and it holds ``size`` bytes (any, when None) that match its SHA-256,
    checked under the store's write lock, as every write that keeps a file
    is, so a file a deletion has just released is not put back
    (remove_unneeded). Returns ``files``, ``unneeded`` or ``mismatch``."""
    part = part_path(workspace, sha)
    with writing(workspace) as conn:
        if conn.execute('SELECT 1 FROM refs WHERE sha = ?', (sha,)).fetchone() is None or has_file(workspace, sha):
            part.unlink(missing_ok=True)
            return 'unneeded'
        try:
            whole = (size is None or part.stat().st_size == size) and _sha256(part) == sha
        except FileNotFoundError:
            return 'mismatch'
        if not whole:
            part.unlink(missing_ok=True)
            return 'mismatch'
        os.replace(part, file_path(workspace, sha))
    return 'files'


def _store_piece(record: dict, workspace: str) -> str:
    """Append one piece of a file to what arrived of it, and keep the file
    once it is whole and matches its SHA-256. Returns the stat it counts
    under: ``files``, ``pieces`` or ``skipped``."""
    with _piece_lock(workspace):
        return _store_piece_locked(record, workspace)


def _store_piece_locked(record: dict, workspace: str) -> str:
    sha, size, offset = record.get('sha256'), record.get('size'), record.get('offset')
    if not (isinstance(sha, str) and _SHA.fullmatch(sha) and type(size) is int and type(offset) is int
            and 0 <= offset <= size <= F.MAX_FILE):
        return 'skipped'
    try:
        data = base64.b64decode(record.get('data') or '', validate=True)
    except (TypeError, ValueError):
        return 'skipped'
    part = part_path(workspace, sha)
    needed, known = _needs(workspace, sha)
    if not needed or has_file(workspace, sha):
        part.unlink(missing_ok=True)
        return 'skipped'
    if (known is not None and size != known) or offset + len(data) > size:
        log.warning('A piece of Artifact file %s does not fit the file; the next sync sends it again', sha[:12])
        part.unlink(missing_ok=True)
        return 'skipped'
    held = part.stat().st_size if part.exists() else 0
    if offset != held:
        if offset:
            log.warning('A piece of Artifact file %s arrived out of order; the next sync resumes it', sha[:12])
            return 'skipped'
        part.unlink(missing_ok=True)  # sent again from the start
    part.parent.mkdir(parents=True, exist_ok=True)
    with part.open('ab') as out:
        out.write(data)
    if offset + len(data) < size:
        return 'pieces'
    kept = _promote(workspace, sha, size)
    if kept == 'mismatch':
        log.warning('Artifact file %s did not arrive whole; the next sync sends it again', sha[:12])
    return 'files' if kept == 'files' else 'skipped'
