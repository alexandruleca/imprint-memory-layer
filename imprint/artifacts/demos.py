"""Demos (ADR 0419): a Presentation saved as an Artifact of Kind ``demo``.

A Demo's Version holds ``demo.json``, its entry, and the recorded stream:
one Presentation event per line (docs/public-link-channels.md, "Presentation
events"), in ``events.jsonl`` and, past the 25 MB a file may hold, in
``events-2.jsonl``, ``events-3.jsonl`` and so on, in the order the
dashboard posted them. ``demo.json`` names the presented Artifact and
Version, the title, the length in milliseconds, the Chapters with their
moments and the files of events in order.

The events stand for the presented Version's files by the stand-in prefix
``https://version.imprint.invalid/`` (a ``meta`` event's ``base``), on every
page the person showed. A Demo Version carries those files itself, under
``presented/``: rows naming the presented Version's stored files, which are
kept by their SHA-256, so they cost no second copy, and the Demo plays on
whatever becomes of the presented Artifact. The Artifact origin serves them
as the Demo Version's own files and a Public link's bundle carries them, so
the player finds them relative to its own page wherever it runs. Its
``published`` event also names the presented Version (``presents``), and the
presented Artifact keeps a ``demo_ref`` event for each Demo that refers to
one of its Versions, which keeps that Version from being pruned until the
Demo is deleted.

Only the person saves a Demo, from the dashboard, when a Presentation stops.
The dashboard keeps the batches it posted and sends them all at once
(``save``); while it presents, it measures what it keeps against the room
the presented files leave (``usage``) and keeps no batch past it. Neither
keeps the person's place and pointer (``LIVE_ONLY``, ADR 0426), which only
visitors following in their own copy need.
"""

from __future__ import annotations

import json
import math
import re
from urllib.parse import unquote

from ..tasks.actors import USER, _actor
from . import deck as Deck, files as F
from .state import version_of
from .store import VERSION_ID, append, get_file, project, reading, remove_unneeded, state_of, uid_of, \
    workspace_name, writing


KIND = 'demo'
ENTRY = 'demo.json'
EVENTS = 'events.jsonl'
FORMAT = 1
# What the dashboard writes for the presented Version's files in the events
# (docs/public-link-channels.md, ``meta``), and where the player finds them
# relative to its own page.
STAND_IN = 'https://version.imprint.invalid/'
PRESENTED = 'presented/'
# The Presentation events a Demo keeps, by their ``k``.
EVENT_KINDS = ('meta', 'rr', 'where', 'annotation', 'chapter', 'comment', 'end')
# The events only a live Presentation needs, which a Demo leaves out without
# counting them as malformed: the person's place and pointer as spots of
# content, for visitors who follow in their own copy (ADR 0426). The player
# replays the person's own view, whose rrweb events carry both.
LIVE_ONLY = ('place', 'pointer')
# Room kept for demo.json beside the events, and what the events and the
# presented files together may hold: the Version limit less that room. The
# presented files take at most half of it (ADR 0419).
DEMO_ROOM = 1024 * 1024
LIMIT = F.MAX_VERSION - DEMO_ROOM
WARN_SHARE = 0.8
CHAPTERS = 500
CHAPTER_CHARS = 200
# How large a request saving a Demo may be: the events at the limit, and the
# batches' own wrapping.
MAX_REQUEST = LIMIT + 8 * 1024 * 1024
# rrweb's event types (rrweb 2.4.0): a full snapshot and the Meta before it.
_FULL_SNAPSHOT = 2
_META = 4


# ── Measuring ──

def line_of(event: dict) -> str:
    """One event as ``events.jsonl`` holds it: compact JSON, UTF-8. Text
    with a lone surrogate, which UTF-8 cannot hold, is escaped."""
    text = json.dumps(event, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    try:
        text.encode('utf-8')
    except UnicodeEncodeError:
        text = json.dumps(event, ensure_ascii=True, separators=(',', ':'), allow_nan=False)
    return text


def event_bytes(event: dict) -> int:
    """The bytes an event takes in a Demo: its line and the line's end."""
    return len(line_of(event).encode('utf-8')) + 1


def _count(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f'{name} is a count of bytes')
    return value


def events_limit(presented: int = 0) -> int:
    """What a Demo's events may hold beside a presented Version of
    ``presented`` bytes, which the Demo carries: ``LIMIT`` less those
    bytes, less at most half of it."""
    return LIMIT - min(_count(presented, 'presented'), LIMIT // 2)


def usage(used: int, presented: int = 0) -> dict:
    """What a recording of ``used`` bytes of events holds of a Demo's limit
    beside a presented Version of ``presented`` bytes, as the presenter bar
    shows it: warn from 80%, keep no batch that would cross the limit
    (ADR 0419)."""
    limit = events_limit(presented)
    share = _count(used, 'used') / limit
    return {'used': used, 'limit': limit, 'share': round(min(share, 1.0), 4), 'warn': share >= WARN_SHARE,
            'full': used >= limit, 'warn_at': WARN_SHARE}


# ── Reading what the dashboard sends ──

def _number(value) -> bool:
    # An int past 2**53 would make math.isfinite and float() raise, not answer.
    return (type(value) is float and math.isfinite(value)) or (type(value) is int and abs(value) < 2 ** 53)


def _valid(event) -> bool:
    """An event in the contract's shape, as far as a Demo reads it."""
    if not isinstance(event, dict) or event.get('k') not in EVENT_KINDS:
        return False
    kind = event['k']
    if kind == 'rr':
        inner = event.get('e')
        return isinstance(inner, dict) and type(inner.get('type')) is int and _number(inner.get('timestamp'))
    if kind in ('where', 'annotation', 'chapter', 'comment'):
        if not _number(event.get('t')):
            return False
        if kind == 'chapter':
            return isinstance(event.get('title'), str)
        if kind in ('annotation', 'comment'):
            return isinstance(event.get('id'), str) and isinstance(event.get('op'), str)
    return True


def _events(batches) -> tuple[list[dict], int]:
    """The events of the batches in the order they were posted, and how
    many were left out as not in the contract's shape; the live-only kinds
    are left out as well, and not counted."""
    if not isinstance(batches, list) or not batches:
        raise ValueError('batches is the list of the Presentation\'s batches, as the dashboard posted them')
    found, dropped = [], 0
    for batch in batches:
        events = batch.get('events') if isinstance(batch, dict) else None
        if not isinstance(events, list):
            raise ValueError('Each batch is {"key": bool, "events": [...]}')
        for event in events:
            if _valid(event):
                found.append(event)
            elif not (isinstance(event, dict) and event.get('k') in LIVE_ONLY):
                dropped += 1
    return found, dropped


def _time(event: dict) -> float | None:
    if event['k'] == 'rr':
        return float(event['e']['timestamp'])
    return float(event['t']) if _number(event.get('t')) else None


# ── Redaction ──

def _blob(key, value: str) -> bool:
    """Encoded pictures and canvases: kept as recorded, never read for
    credentials (they hold none a rule could find, and are most of a long
    recording)."""
    return key == 'base64' or value.startswith('data:')


def _redact(events: list[dict]) -> dict[str, int]:
    """Replace what Imprint's redaction takes for a credential in every
    string of the events, in place, as every write does (ADR 0060); the
    placeholders added, by kind."""
    from .. import redaction
    places: list[tuple[object, object]] = []
    texts: list[str] = []

    def walk(node) -> None:
        items = node.items() if isinstance(node, dict) else enumerate(node)
        for key, value in items:
            if isinstance(value, str):
                if value and not _blob(key, value):
                    places.append((node, key))
                    texts.append(value)
            elif isinstance(value, (dict, list)):
                walk(value)

    for event in events:
        walk(event)
    added: dict[str, int] = {}
    for (node, key), before, after in zip(places, texts, redaction.redact_all(texts)):
        if after != before:
            node[key] = after  # type: ignore[index]
            for kind, count in (redaction.kinds(after) - redaction.kinds(before)).items():
                added[kind] = added.get(kind, 0) + count
    return added


# ── Saving ──

def _person(actor) -> dict:
    who = _actor(actor)
    if who['kind'] != 'user':
        raise PermissionError('Only the person saves a Demo, from the dashboard')
    return who


def clock(ms: float) -> str:
    """A moment in milliseconds as the player shows it: m:ss, or h:mm:ss."""
    seconds = int(ms // 1000)
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}' if seconds >= 3600 \
        else f'{seconds // 60}:{seconds % 60:02d}'


def _parts(lines: list[str]) -> list[bytes]:
    """The lines in files of at most 25 MB each, cut between lines."""
    parts: list[bytes] = []
    current: list[bytes] = []
    size = 0
    for line in lines:
        data = (line + '\n').encode('utf-8')
        if current and size + len(data) > F.MAX_FILE:
            parts.append(b''.join(current))
            current, size = [], 0
        current.append(data)
        size += len(data)
    if current:
        parts.append(b''.join(current))
    return parts


def part_name(number: int) -> str:
    return EVENTS if number == 1 else f'events-{number}.jsonl'


def _chapters(events: list[dict], start: float) -> list[dict]:
    """Each Chapter once, at its moment from the start: a key batch repeats
    the current one."""
    seen, found = set(), []
    for event in events:
        if event['k'] != 'chapter':
            continue
        title = ' '.join(event['title'].split())[:CHAPTER_CHARS]
        at = max(0, int(round(event['t'] - start)))
        if (title, at) in seen:
            continue
        seen.add((title, at))
        found.append({'title': title, 'at': at})
    found.sort(key=lambda chapter: chapter['at'])
    return found[:CHAPTERS]


def build(events: list[dict], *, presented: dict, title: str, link: str | None, limit: int = LIMIT) -> dict:
    """A Demo Version's own files from events already checked and redacted:
    as many events as ``limit`` holds, in order. Returns ``files`` (path →
    bytes), ``kept`` and ``cut`` (events left out at the limit), ``used``
    (bytes of events) and ``manifest`` (demo.json's content)."""
    lines, used = [], 0
    for event in events:
        line = line_of(event)
        size = len(line.encode('utf-8')) + 1
        if size > F.MAX_FILE:
            raise ValueError(f'One recorded event holds {size:,} bytes; a file of a Demo holds at most '
                             f'{F.MAX_FILE:,}')
        if used + size > limit:
            break
        lines.append(line)
        used += size
    kept = events[:len(lines)]
    times = [_time(event) for event in kept if event['k'] == 'rr']
    if not any(event['k'] == 'rr' and event['e']['type'] == _FULL_SNAPSHOT for event in kept):
        raise ValueError('The Presentation recorded no full snapshot of the page, so there is nothing to replay')
    start = times[0]
    moments = [t for t in (_time(event) for event in kept) if t is not None and t >= start]
    length = int(round(max(moments) - start)) if moments else 0
    parts = _parts(lines)
    names = [part_name(number) for number in range(1, len(parts) + 1)]
    presenter = next((event.get('name') for event in kept if event['k'] == 'meta'
                      and isinstance(event.get('name'), str)), None)
    manifest = {'format': FORMAT, 'title': title, 'presented': presented, 'link': link, 'presenter': presenter,
                'started_at': int(start), 'length': length, 'chapters': _chapters(kept, start), 'events': names}
    entry = json.dumps(manifest, ensure_ascii=False, indent=1).encode('utf-8')
    if len(entry) > DEMO_ROOM:
        raise ValueError(f'demo.json would hold {len(entry):,} bytes; at most {DEMO_ROOM:,}')
    files = {ENTRY: entry, **dict(zip(names, parts))}
    F.check_limits({path: len(data) for path, data in files.items()})
    return {'files': files, 'kept': len(kept), 'cut': len(events) - len(kept), 'used': used,
            'manifest': manifest}


def _presented_version(state: dict, events: list[dict], version: str | None) -> dict:
    """The presented Version: the one named, else the one the first ``meta``
    event names."""
    named = version or next((event.get('version') for event in events if event['k'] == 'meta'
                             and isinstance(event.get('version'), str)), None)
    if not named:
        raise ValueError('Name the presented Version: no meta event names it')
    return version_of(state, named)


def save(artifact: str, batches, *, link: str | None = None, version: str | None = None, title: str = '',
         demo: str | None = None, actor: dict | None = USER, workspace: str | None = None) -> dict:
    """Save a Presentation of ``artifact`` as a Demo: a new Artifact of Kind
    demo, or, when ``demo`` names one, a new Version of that Demo. The
    person's alone. ``batches`` are the Presentation's batches as the
    dashboard posted them (``{"key": bool, "events": [...]}``); events past
    the limit are left out, as the presenter bar stops keeping them there.
    Returns the Demo's state and what was kept."""
    from .changes import TITLE_CHARS, _line, _version_event, create_record
    who = _person(actor)
    ws = workspace_name(workspace)
    if link is not None and not (isinstance(link, str) and re.fullmatch(r'[a-z2-7]{24}', link)):
        raise ValueError('link is a Public link\'s id')
    events, dropped = _events(batches)
    with reading(ws) as conn:
        presented_state = state_of(conn, uid_of(conn, artifact))
        if presented_state.get('kind') == KIND:
            raise ValueError(f'{presented_state["id"]} is a Demo itself; save the Presentation of what it replays')
        target = None
        if demo:
            target = state_of(conn, uid_of(conn, demo))
            if target.get('kind') != KIND:
                raise ValueError(f'{target["id"]} is not a Demo, so a Presentation cannot be saved into it')
    shown = _presented_version(presented_state, events, version)
    redacted = _redact(events)
    name = (_line(title, 'title', TITLE_CHARS, required=False) or (target or {}).get('title')
            or f'Demo of {presented_state["title"]}'[:TITLE_CHARS])
    presented = {'artifact': presented_state['id'], 'version': shown['id'], 'number': shown['number'],
                 'title': presented_state['title']}
    presented_size = sum(item['size'] for item in shown['files'])
    made = build(events, presented=presented, title=name, link=link, limit=events_limit(presented_size))
    own = [{'path': path, 'sha256': F.digest(data), 'size': len(data), 'type': F.media_type(path)}
           for path, data in sorted(made['files'].items())]
    text = b''.join(data for path, data in made['files'].items() if path != ENTRY).decode('utf-8')
    carried, left_out = _carried(shown, text, F.MAX_FILES - len(own), F.MAX_VERSION - sum(f['size'] for f in own))
    F.check_limits({item['path']: item['size'] for item in own + carried})
    presents = {'artifact': presented_state['uid'], 'version': shown['id'], 'link': link}
    fields = {'entry': ENTRY, 'kind': KIND, 'presents': presents, 'files': own + carried}
    length = clock(made['manifest']['length'])
    released: set[str] = set()
    with writing(ws) as conn:
        presented_uid = uid_of(conn, artifact)
        if target is None:
            description = (f'A saved Presentation of {presented_state["title"]} v{shown["number"]}, {length} long, '
                           f'with its Chapters, Annotations and Comments. Play it on the dashboard, jump to a '
                           f'Chapter, or share it through a Public link.')
            uid, state = create_record(conn, title=name, description=description,
                                       project_name=presented_state.get('project'), tags=[], actor=who)
            note = f'Saved from a Presentation of v{shown["number"]}'
        else:
            uid = uid_of(conn, demo)
            state = state_of(conn, uid)
            note = f'Saved again from a Presentation of v{shown["number"]}'
        added = dict(made['files'])
        _version_event(conn, uid, state, fields, added, note=note, task=None, actor=who, workspace=ws)
        append(conn, presented_uid, 'demo_ref', {'demo': uid, 'version': shown['id'], 'held': True}, who)
        project(conn, presented_uid, released)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    return {'state': state, 'kept': made['kept'], 'cut': made['cut'], 'dropped': dropped, 'redacted': redacted,
            'usage': usage(made['used'], presented_size), 'length': made['manifest']['length'],
            'carried': len(carried), 'left_out': left_out}


_REFERENCED = re.compile(re.escape(STAND_IN) + r'([A-Za-z0-9_%][A-Za-z0-9._/%-]*)')


def _asset(media: str) -> bool:
    """Styles and fonts: what every page of a Version may need."""
    return media == 'text/css' or media.startswith('font/')


def _carried(version: dict, text: str, room_files: int, room_bytes: int) -> tuple[list[dict], list[str]]:
    """The presented Version's files a Demo Version carries under
    ``presented/``, as file rows, and the paths the recording names that it
    leaves out: every file when they all fit beside the Demo's own; else
    the files the events name, with the styles and fonts; else as many of
    those as fit, styles and fonts first, then the smallest. A file whose
    path under ``presented/`` would pass the longest a Version holds is
    never carried: every paired device would refuse the whole Version."""
    rows, too_long = [], []
    for item in version['files']:
        # Speaker notes never leave the person's devices (ADR 0448).
        if Deck.is_notes(item['path']):
            continue
        if len(PRESENTED + item['path']) > F.MAX_PATH:
            too_long.append(item['path'])
            continue
        media = item.get('type') or ''
        if not F.MEDIA_TYPE.fullmatch(media):
            media = F.media_type(item['path'])
        rows.append({'path': PRESENTED + item['path'], 'sha256': item['sha256'], 'size': item['size'], 'type': media})

    def fits(chosen: list[dict]) -> bool:
        return len(chosen) <= room_files and sum(row['size'] for row in chosen) <= room_bytes

    named = {unquote(path) for path in _REFERENCED.findall(text)} if too_long or not fits(rows) else set()
    left_long = [path for path in too_long if path in named]
    if fits(rows):
        return rows, sorted(left_long)
    wanted = [row for row in rows if row['path'][len(PRESENTED):] in named or _asset(row['type'])]
    chosen = wanted
    if not fits(wanted):
        chosen, files, size = [], 0, 0
        for row in sorted(wanted, key=lambda row: (not _asset(row['type']), row['size'], row['path'])):
            if files + 1 <= room_files and size + row['size'] <= room_bytes:
                chosen.append(row)
                files, size = files + 1, size + row['size']
        chosen.sort(key=lambda row: row['path'])
    kept = {row['path'] for row in chosen}
    return chosen, sorted(left_long + [row['path'][len(PRESENTED):] for row in wanted
                                       if row['path'] not in kept and row['path'][len(PRESENTED):] in named])


def release(conn, state: dict, who: dict, released: set[str]) -> None:
    """A deleted Demo no longer keeps the Versions it presented: one
    ``demo_ref`` per Artifact it referred to, recorded beside its deletion."""
    uids = {version['presents']['artifact'] for version in state.get('versions') or []
            if isinstance(version.get('presents'), dict)}
    for presented in sorted(uids):
        if conn.execute('SELECT 1 FROM artifacts WHERE uid = ?', (presented,)).fetchone() is None:
            continue  # deleted itself, or not on this device
        append(conn, presented, 'demo_ref', {'demo': state['uid'], 'held': False}, who)
        project(conn, presented, released)


# ── Reading a Demo ──

def manifest_of(workspace: str, version: dict) -> dict:
    """A Demo Version's demo.json; LookupError when it is not on this device
    or not one."""
    item = next((f for f in version['files'] if f['path'] == version['entry']), None)
    if item is None:
        raise LookupError('The Demo has no demo.json')
    try:
        found = json.loads(get_file(workspace, item['sha256']).decode('utf-8'))
    except (UnicodeDecodeError, ValueError):
        raise LookupError('The Demo\'s demo.json is not JSON') from None
    if not isinstance(found, dict):
        raise LookupError('The Demo\'s demo.json is not an object')
    return found


def own_files(version: dict) -> list[dict]:
    """A Demo Version's own files: demo.json and the events, without the
    presented files it carries."""
    return [item for item in version['files'] if not item['path'].startswith(PRESENTED)]


def event_files(version: dict, manifest: dict) -> list[dict]:
    """The files of events a Demo Version holds, in their order."""
    names = manifest.get('events') if isinstance(manifest.get('events'), list) else [EVENTS]
    by_path = {item['path']: item for item in version['files']}
    return [by_path[name] for name in names if isinstance(name, str) and name in by_path]


def read_events(workspace: str, version: dict, manifest: dict | None = None):
    """Each event of a Demo Version, in order; lines that do not read are
    left out."""
    manifest = manifest if manifest is not None else manifest_of(workspace, version)
    for item in event_files(version, manifest):
        for line in get_file(workspace, item['sha256']).decode('utf-8', errors='replace').splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                yield event


def search_text(workspace: str, version: dict) -> str:
    """What memory search holds of a Demo Version besides its title: what
    it presents, its length, its Chapters and the Comments made during it,
    each once. A visitor's Comment is marked as theirs and unverified."""
    manifest = manifest_of(workspace, version)
    presented = manifest.get('presented') if isinstance(manifest.get('presented'), dict) else {}
    lines = [f'A Demo of {presented.get("title") or presented.get("artifact") or "an Artifact"} '
             f'v{presented.get("number", "?")}, {clock(float(manifest.get("length") or 0))} long.']
    chapters = [chapter for chapter in manifest.get('chapters') or [] if isinstance(chapter, dict)]
    if chapters:
        lines += ['', '## Chapters', '']
        lines += [f'- {clock(float(chapter.get("at") or 0))} {chapter.get("title") or ""}' for chapter in chapters]
    start = float(manifest.get('started_at') or 0)
    comments: dict[str, str] = {}
    for event in read_events(workspace, version, manifest):
        if event.get('k') != 'comment' or event.get('op') != 'add' or not isinstance(event.get('text'), str):
            continue
        key = str(event.get('id'))
        if key in comments:
            continue
        name = ' '.join(str(event.get('name') or '').split())[:80]
        who = (f'Visitor "{name}" (unverified)' if event.get('author') == 'visitor'
               else 'The person' if event.get('author') == 'person' else name or 'Someone')
        at = clock(max(0.0, float(event['t']) - start)) if _number(event.get('t')) and start else ''
        comments[key] = f'- {who}{" at " + at if at else ""}: {" ".join(event["text"].split())}'
    if comments:
        lines += ['', '## Comments', '', *comments.values()]
    return '\n'.join(lines)


def presented_of(workspace: str, version: dict) -> tuple[dict, dict] | None:
    """(state, Version) of the Version a Demo Version presents, or None when
    it names none or the Artifact is not on this device. The Version may be
    pruned."""
    presents = version.get('presents')
    if not isinstance(presents, dict) or not isinstance(presents.get('artifact'), str):
        return None
    with reading(workspace) as conn:
        row = conn.execute('SELECT state FROM artifacts WHERE uid = ?', (presents['artifact'],)).fetchone() \
            if conn is not None else None
    if row is None:
        return None
    state = json.loads(row['state'])
    found = next((v for v in state.get('versions') or [] if v['id'] == presents.get('version')), None)
    return (state, found) if found is not None else None


def demos_of(state: dict, workspace: str) -> list[dict]:
    """The Demos that keep a Version of this Artifact, newest first: their
    id, title, latest Version and the Versions of this Artifact they present."""
    refs = state.get('demos') or []
    if not refs:
        return []
    found = []
    with reading(workspace) as conn:
        for ref in refs:
            row = conn.execute('SELECT state FROM artifacts WHERE uid = ?', (ref['demo'],)).fetchone() \
                if conn is not None else None
            if row is None:
                continue
            demo = json.loads(row['state'])
            if demo.get('kind') != KIND or not demo.get('versions'):
                continue
            latest = demo['versions'][-1]
            presents = latest.get('presents') if isinstance(latest.get('presents'), dict) else {}
            found.append({'id': demo['id'], 'title': demo['title'], 'number': demo['number'],
                          'latest': demo['latest'], 'updated_at': demo['updated_at'],
                          'presents': ref['versions'], 'link': presents.get('link')})
    return sorted(found, key=lambda demo: (-demo['updated_at'], demo['id']))


def valid_presents(value) -> bool:
    """A ``published`` event's ``presents``, as sync takes it."""
    if value is None:
        return True
    return (isinstance(value, dict) and set(value) <= {'artifact', 'version', 'link'}
            and isinstance(value.get('artifact'), str) and bool(re.fullmatch(r'[0-9a-f]{32}', value['artifact']))
            and isinstance(value.get('version'), str) and bool(VERSION_ID.fullmatch(value['version']))
            and (value.get('link') is None or (isinstance(value['link'], str)
                                               and bool(re.fullmatch(r'[a-z2-7]{24}', value['link'])))))


def valid_ref(data: dict) -> bool:
    """A ``demo_ref`` event's data, as sync takes it."""
    if not (isinstance(data.get('demo'), str) and re.fullmatch(r'[0-9a-f]{32}', data['demo'])
            and isinstance(data.get('held'), bool)):
        return False
    if data['held']:
        return (set(data) == {'demo', 'version', 'held'} and isinstance(data['version'], str)
                and bool(VERSION_ID.fullmatch(data['version'])))
    return set(data) == {'demo', 'held'}


__all__ = ['KIND', 'ENTRY', 'EVENTS', 'STAND_IN', 'PRESENTED', 'LIMIT', 'WARN_SHARE', 'usage', 'line_of',
           'event_bytes', 'save', 'build', 'release', 'manifest_of', 'read_events', 'search_text',
           'presented_of', 'demos_of', 'part_name', 'events_limit', 'own_files']
