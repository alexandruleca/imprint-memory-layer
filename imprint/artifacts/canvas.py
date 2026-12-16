"""The canvas entry is data. Each screen is a separate HTML file in the same Version."""
from __future__ import annotations

import json
import re
from collections.abc import Collection
from pathlib import PurePosixPath

KIND = 'canvas'
ENTRY = 'board.json'
_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}')
_PLACED = {'id', 'page', 'x', 'y'}
_SCREEN = _PLACED | {'title', 'file', 'width', 'height'}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'{ENTRY} repeats {key[:80]!r}. Keep that field once per object.')
        result[key] = value
    return result


def _fields(item, where: str, required: set, optional=()) -> None:
    if not isinstance(item, dict):
        raise ValueError(f'{where} must be a JSON object.')
    extra = item.keys() - required - set(optional)
    if extra:
        raise ValueError(f'{where} has an unknown field. Remove {min(extra)[:80]!r}.')
    missing = required - item.keys()
    if missing:
        raise ValueError(f'{where} needs {min(missing)!r}. Add that field.')


def _text(value, where: str, limit: int = 240) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > limit or '\0' in value
            or any(0xD800 <= ord(c) <= 0xDFFF for c in value)):
        raise ValueError(f'{where} needs nonempty text of at most {limit} characters.')
    return value


def _array(value, where: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f'{where} must be a JSON array.')
    return value


def _placed(item: dict, where: str, seen: set) -> str:
    name = item['id']
    if not isinstance(name, str) or not _ID.fullmatch(name):
        raise ValueError(f'{where}.id needs 1–64 letters, digits, underscores or hyphens, starting with a letter or digit.')
    if name in seen:
        raise ValueError(f'{where} repeats id {name!r}. Give each screen and note a different id.')
    seen.add(name)
    _text(item['page'], f'{where}.page')
    for axis in ('x', 'y'):
        value = item[axis]
        if type(value) not in (int, float) or not -10_000_000 <= value <= 10_000_000:
            raise ValueError(f'{where}.{axis} must be a number between -10000000 and 10000000.')
    return name


def _target(value, where: str, screens: set) -> None:
    if not isinstance(value, str) or value not in screens:
        named = repr(value[:64]) if isinstance(value, str) else type(value).__name__
        raise ValueError(f'{where} names an unknown screen {named}. Use an id from {ENTRY} screens.')


def parse(data: bytes, paths: Collection[str]) -> dict:
    """Check all references against the complete resulting manifest, including carried files."""
    try:
        board = json.loads(data.decode('utf-8'), object_pairs_hook=_unique)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f'Use one UTF-8 JSON object in {ENTRY}. {error}') from error
    _fields(board, ENTRY, {'screens'}, {'start', 'notes'})
    screens = _array(board['screens'], f'{ENTRY}.screens')
    if not screens:
        raise ValueError(f'{ENTRY} needs at least one screen. Add it to screens.')
    seen, files = set(), set()
    for i, screen in enumerate(screens):
        where = f'{ENTRY}.screens[{i}]'
        _fields(screen, where, _SCREEN, {'links'})
        name = _placed(screen, where, seen)
        _text(screen['title'], f'{where}.title')
        for field in ('width', 'height'):
            if type(screen[field]) is not int or not 1 <= screen[field] <= 32768:
                raise ValueError(f'{where}.{field} must be an integer from 1 to 32768 pixels.')
        path = _text(screen['file'], f'{where}.file')
        if path not in paths or PurePosixPath(path).suffix.lower() not in ('.html', '.htm'):
            raise ValueError(f'{where} ({name}) needs {path!r}. Add that HTML file or change its file field.')
        if path in files:
            raise ValueError(f'{where} repeats {path!r}. Give each screen its own HTML file.')
        files.add(path)
    if 'start' in board:
        _target(board['start'], f'{ENTRY}.start', seen)
    for i, screen in enumerate(screens):
        where = f'{ENTRY}.screens[{i}].links'
        for j, link in enumerate(_array(screen.get('links', []), where)):
            key = f'{where}[{j}]'
            _fields(link, key, {'selector', 'to'})
            _text(link['selector'], f'{key}.selector', 1024)
            _target(link['to'], f'{key}.to', seen)
    for i, note in enumerate(_array(board.get('notes', []), f'{ENTRY}.notes')):
        where = f'{ENTRY}.notes[{i}]'
        _fields(note, where, _PLACED | {'text'})
        _placed(note, where, seen)
        _text(note['text'], f'{where}.text', 20_000)
    return board


def read(version: dict, workspace: str) -> dict:
    """Validate a synced board as carefully as a local one before using its data."""
    from .store import get_file

    files = {f['path']: f for f in version['files']}
    if version['entry'] != ENTRY or ENTRY not in files:
        raise ValueError(f'A canvas needs {ENTRY} as its entry.')
    return parse(get_file(workspace, files[ENTRY]['sha256']), files)


def broken_links(screen: dict, version: dict, workspace: str) -> list:
    """Check the saved markup for an agent, without running a screen's scripts."""
    if not screen.get('links'):
        return []

    from bs4 import BeautifulSoup
    from soupsieve import SelectorSyntaxError

    from .store import get_file

    file = next(item for item in version['files'] if item['path'] == screen['file'])
    try:
        page = get_file(workspace, file['sha256']).decode('utf-8', errors='replace')
    except LookupError:  # The board arrived before the screen on this device.
        return []
    soup = BeautifulSoup(page, 'html.parser')
    missing = []
    for link in screen['links']:
        try:
            if soup.select_one(link['selector']) is not None:
                continue
        except (SelectorSyntaxError, NotImplementedError, RecursionError, ValueError, OverflowError):
            pass  # An invalid or unsupported selector cannot be matched either.
        missing.append(link)
    return missing


def arrange(board: dict, changes: list) -> tuple[str, list[str]]:
    """Apply the person's field edits to a freshly read board, by stable id.

    The caller validates the whole result against the current files before
    publishing. No change can name a file, screen title, page or link.
    """
    screens = {s['id']: s for s in board['screens']}
    notes = {n['id']: n for n in board.get('notes', [])}
    skipped, seen = [], set()
    counts = dict(moved=0, resized=0, added=0, edited=0, removed=0)
    if not _array(changes, 'changes'):
        raise ValueError('Give at least one change.')
    for change in changes:
        _fields(change, 'change', {'op', 'id'}, {'x', 'y', 'width', 'height', 'text', 'page'})
        name, op = change['id'], change['op']
        if not isinstance(name, str) or not _ID.fullmatch(name) or name in seen:
            raise ValueError('Give each changed screen or note once, by id.')
        seen.add(name)
        fields = {k: v for k, v in change.items() if k not in ('op', 'id')}
        if op == 'add':
            _fields(fields, 'new note', {'page', 'x', 'y', 'text'})
            if name in screens or name in notes:
                raise ValueError(f'The id {name} is already in use.')
            if not any(s['page'] == fields['page'] for s in screens.values()):
                skipped.append(name)
                continue
            notes[name] = dict(id=name, **fields)
            counts['added'] += 1
            continue
        if op not in ('screen', 'note', 'remove'):
            raise ValueError('Unknown layout change.')
        allowed = {'x', 'y', 'width', 'height'} if op == 'screen' else {'x', 'y', 'text'} if op == 'note' else set()
        _fields(fields, op, set(), allowed)
        item = (screens if op == 'screen' else notes).get(name)
        if item is None:
            skipped.append(name)
        elif op == 'remove':
            del notes[name]
            counts['removed'] += 1
        else:
            changed = {k for k, v in fields.items() if item[k] != v}
            if op == 'screen':
                counts['moved'] += bool(changed & {'x', 'y'})
                counts['resized'] += bool(changed & {'width', 'height'})
            elif changed:
                counts['edited'] += 1
            item.update(fields)
    if counts['added'] or counts['removed']:
        board['notes'] = list(notes.values())
    parts = []
    for verb, count in counts.items():
        if count:
            noun = 'screen' if verb in ('moved', 'resized') else 'note'
            parts.append(f"{verb} {count} {noun}{'s' if count > 1 else ''}")
    return ', '.join(parts).capitalize(), skipped
