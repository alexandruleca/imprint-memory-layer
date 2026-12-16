"""Changes to Artifacts: what agents do (create, publish, edit, rename,
describe, tag, pin, move) and what only the person does (Keep, restore,
delete), ADR 0406."""

from __future__ import annotations

import json
import re
import uuid

from ..tasks.actors import USER, _actor
from . import canvas, comments as C, deck as Deck, files as F
from .state import version_of
from .store import append, artifact_ref, draw_id, draw_version_id, put_file, project, remove_unneeded, state_of, \
    reading, uid_of, workspace_name, writing


TITLE_CHARS = 120
DESCRIPTION_CHARS = 1000
NOTE_CHARS = 200
TAG_CHARS = 40
TAGS = 20
PROJECT_CHARS = 128

_TAG = re.compile(r'^[a-z0-9][a-z0-9._-]*$')


class Conflict(ValueError):
    """A publish made from a Version that is no longer the latest."""


def _line(value, what: str, limit: int, *, required: bool = True) -> str:
    text = ' '.join(str(value or '').split())
    if required and not text:
        raise ValueError(f'{what} is required')
    if len(text) > limit:
        raise ValueError(f'{what} has {len(text)} characters; at most {limit}')
    return text


def _description(value) -> str:
    text = str(value or '').strip()
    if len(text) < 20:
        raise ValueError('description is required: two to four sentences on what the Artifact is and what the '
                         'person does with it')
    if len(text) > DESCRIPTION_CHARS:
        raise ValueError(f'description has {len(text)} characters; at most {DESCRIPTION_CHARS}')
    return text


def _tags(values) -> list[str]:
    tags = []
    for value in values or []:
        tag = _line(value, 'tag', TAG_CHARS).lower()
        if not _TAG.match(tag):
            raise ValueError(f'tag {tag!r}: lower-case letters, digits, ".", "_" and "-"')
        if tag not in tags:
            tags.append(tag)
    if len(tags) > TAGS:
        raise ValueError(f'an Artifact has at most {TAGS} tags')
    return tags


def _agent_or_user(actor: dict | None) -> dict:
    return _actor(actor)


def _person(actor: dict | None) -> dict:
    actor = _actor(actor)
    if actor['kind'] != 'user':
        raise PermissionError('Only the person does this, from the dashboard or the CLI')
    return actor


# ── Building a Version ──

def _incoming(inline: dict | None, paths: dict | None, roots: list[str]) -> dict[str, bytes | None]:
    """The files a publish brings, by their path in the Artifact; None
    removes a file the Version it is made from holds."""
    found: dict[str, bytes | None] = {}
    for path, content in (inline or {}).items():
        clean = F.clean_path(path)
        found[clean] = None if content is None else str(content).encode('utf-8')
    local: dict[str, str] = {}
    for path, named in (paths or {}).items():
        clean = F.clean_path(path)
        if clean in found or clean in local:
            raise ValueError(f'{clean} is given twice' + (', inline and by path' if clean in found else ''))
        local[clean] = named
    if local:
        found.update(zip(local, F.read_locals(list(local.values()), roots)))
    return found


def _refuse_credentials(incoming: dict[str, bytes | None]) -> None:
    """ValueError when a file that reads as text holds a credential (ADR
    0410), whatever its name says it is. Run before the store's write lock:
    a large Version takes seconds to scan."""
    texts = {}
    for path, data in incoming.items():
        text = None if data is None else F.as_text(data)
        if text is not None:
            texts[path] = text
            if path == canvas.ENTRY and '\\u' in text:
                # Credentials in JSON strings may use Unicode escapes.
                try:
                    decoded = json.loads(text)
                except (ValueError, RecursionError):
                    continue  # the canvas parser reports malformed JSON at publication
                texts[path] += '\n' + json.dumps(decoded, ensure_ascii=False)
    F.refuse_credentials(texts)


def _build(base: dict | None, incoming: dict[str, bytes | None], entry: str, kind: str,
           workspace: str) -> tuple[dict, dict[str, bytes]]:
    """The new Version's fields (entry, kind, files, a deck's notes) and the
    bytes it adds, made from the Version ``base`` and checked against every
    limit. The Kind is the one given, else the base Version's while its entry
    stays, else the entry's; a deck or canvas keeps its Kind until another is named.
    Nothing is stored yet; ``_refuse_credentials`` has already seen the
    incoming files."""
    base_entry = (base or {}).get('entry')
    manifest = {item['path']: item for item in (Deck.every_file(base) if base else [])}
    added: dict[str, bytes] = {}
    for path, data in incoming.items():
        if data is None:
            if path not in manifest:
                raise ValueError(f'{path} is not in the Version this is made from, so it cannot be removed')
            del manifest[path]
            continue
        sha = F.digest(data)
        manifest[path] = {'path': path, 'sha256': sha, 'size': len(data), 'type': F.media_type(path)}
        added[path] = data
    F.check_limits({path: item['size'] for path, item in manifest.items()})
    chosen = F.clean_path(entry) if entry else ''
    if not chosen and (kind or (base or {}).get('kind') or '').strip().lower() == canvas.KIND:
        chosen = canvas.ENTRY
    if not chosen:
        if base_entry and base_entry in manifest:
            chosen = base_entry
        elif 'index.html' in manifest:
            chosen = 'index.html'
        elif len(manifest) == 1:
            chosen = next(iter(manifest))
        else:
            raise ValueError('Name the entry file: the one the viewer opens first')
    if chosen not in manifest:
        raise ValueError(f'The entry {chosen} is not among the Version\'s files')
    entry_bytes = added[chosen] if chosen in added else _stored(workspace, manifest[chosen]['sha256'])
    if not kind and base and base['kind'] in (Deck.KIND, canvas.KIND):
        kind = base['kind']  # A broken board or deck must not silently become a page.
    elif not kind and base and chosen == base_entry:
        kind = base['kind']
        try:
            F.check_kind(kind, chosen, entry_bytes)
        except ValueError:
            kind = ''
    found_kind = F.check_kind(kind, chosen, entry_bytes)
    notes = None
    if found_kind == Deck.KIND:
        misnamed = Deck.misnamed_notes(manifest)
        if misnamed:
            raise ValueError(f'Speaker notes are the file {Deck.NOTES} at the top of the deck; {misnamed} would be an '
                             'ordinary file, which a Public link shows')
        notes = manifest.pop(Deck.NOTES, None)
        if notes:
            Deck.check_notes(added[Deck.NOTES] if Deck.NOTES in added else _stored(workspace, notes['sha256']),
                             Deck.check_entry(entry_bytes))
    elif (base or {}).get('notes') and Deck.NOTES in manifest:
        raise ValueError(f'Only a deck keeps speaker notes to the person: as a {found_kind}, {Deck.NOTES} would be an '
                         f'ordinary file, which a Public link shows. Remove it in the same publish, with '
                         f'files={{"{Deck.NOTES}": null}}, or keep kind="deck"')
    if found_kind == canvas.KIND:
        board = canvas.parse(entry_bytes, manifest)
        for screen in board['screens']:
            path = screen['file']
            data = added[path] if path in added else _stored(workspace, manifest[path]['sha256'])
            if F.as_text(data) is None:
                raise ValueError(f"Screen {screen['id']} needs UTF-8 HTML in {path}.")
    fields = {'entry': chosen, 'kind': found_kind, 'files': [manifest[path] for path in sorted(manifest)]}
    if notes:
        fields['notes'] = {'sha256': notes['sha256'], 'size': notes['size']}
    return fields, added


def _stored(workspace: str, sha: str) -> bytes:
    from .store import get_file
    return get_file(workspace, sha)


def _version_event(conn, uid: str, state: dict | None, fields: dict, added: dict[str, bytes], *, note: str,
                   task: str | None, actor: dict, workspace: str, restored_from: str | None = None) -> dict:
    for path, data in added.items():
        put_file(workspace, F.digest(data), data)
    versions = (state or {}).get('versions') or []
    number = max((v['number'] for v in versions), default=0) + 1
    data = {'version': draw_version_id(), 'number': number, 'parent': (state or {}).get('latest'),
            'note': note, 'task': task, **fields}
    if restored_from:
        data['restored_from'] = restored_from
    return append(conn, uid, 'published', data, actor)


def _not_a_demo(state: dict, current: dict) -> None:
    """A Demo's Versions come only from saving a Presentation (ADR 0419)."""
    if current['kind'] == F.DEMO:
        raise ValueError(f'{state["id"]} is a Demo: its Versions are saved from Presentations on the dashboard, '
                         'never published. Rename, describe, tag, pin or move it instead.')


def _note(value, number: int) -> str:
    note = str(value or '').strip()
    if '\n' in note:
        raise ValueError('note is one line: what changed, like a commit subject')
    note = _line(note, 'note', NOTE_CHARS, required=number > 1)
    if number > 1 and not note:
        raise ValueError('note is required from the second Version on: one line on what changed')
    return note


def _check_base(state: dict, base: str) -> None:
    latest = state['latest']
    if (base or '').strip().lower() in ('', 'latest'):
        raise Conflict(f'Name the Version you read as base: {state["id"]}\'s latest is v{state["number"]} '
                       f'({latest})')
    try:
        named = version_of(state, base)
    except LookupError as error:
        raise Conflict(str(error)) from None
    if named['id'] != latest:
        newest = state['versions'][-1]
        by = newest['by'].get('name') or newest['by'].get('client') or newest['by'].get('kind')
        raise Conflict(f'{state["id"]} has a newer Version than {base}: v{newest["number"]} ({latest}) by {by}. '
                       f'Read it, then publish again with base="{latest}".')


# ── What agents and the person do ──

def create(*, title: str, description: str, files: dict | None = None, paths: dict | None = None,
           entry: str = '', kind: str = '', project_name: str | None = None, tags=None, task: str | None = None,
           roots: list[str] | None = None, actor: dict | None = None, workspace: str | None = None) -> dict:
    """A new Artifact with its first Version. Returns its state."""
    ws = workspace_name(workspace)
    actor = _agent_or_user(actor)
    title = _line(title, 'title', TITLE_CHARS)
    description = _description(description)
    project_name = _line(project_name, 'project', PROJECT_CHARS, required=False) or None
    tags = _tags(tags)
    incoming = _incoming(files, paths, roots or [])
    if any(data is None for data in incoming.values()):
        raise ValueError('A new Artifact has no earlier files to remove')
    _refuse_credentials(incoming)
    fields, added = _build(None, incoming, entry, kind, ws)
    with writing(ws) as conn:
        uid, _ = create_record(conn, title=title, description=description, project_name=project_name, tags=tags,
                               actor=actor)
        _version_event(conn, uid, None, fields, added, note=_note('', 1), task=task, actor=actor, workspace=ws)
        return project(conn, uid)


def create_record(conn, *, title: str, description: str, project_name: str | None, tags: list[str],
                  actor: dict) -> tuple[str, None]:
    """Record a new Artifact's creation inside a write, with an id drawn
    there; its first Version follows in the same write. Returns its uid and
    its state so far, which is none."""
    uid = uuid.uuid4().hex
    append(conn, uid, 'created', {'id': draw_id(conn), 'title': title, 'description': _description(description),
                                  'project': project_name, 'tags': tags}, actor)
    return uid, None


def publish(artifact: str, *, base: str, files: dict | None = None, paths: dict | None = None, entry: str = '',
            kind: str = '', note: str = '', task: str | None = None, roots: list[str] | None = None,
            resolves=None, actor: dict | None = None, workspace: str | None = None) -> dict:
    """A new Version made from ``base``, which must be the latest: the files
    given are added or replaced, a None removes one, the rest carry over.
    ``resolves`` names the Comments it addresses (ADR 0417)."""
    ws = workspace_name(workspace)
    actor = _agent_or_user(actor)
    incoming = _incoming(files, paths, roots or [])
    if not incoming and not entry and not kind:
        raise ValueError('Nothing to publish: give files, paths, an entry or a kind')
    _refuse_credentials(incoming)
    released: set[str] = set()
    with writing(ws) as conn:
        uid = uid_of(conn, artifact)
        state = state_of(conn, uid)
        _check_base(state, base)
        current = version_of(state, None)
        _not_a_demo(state, current)
        note = _note(note, state['number'] + 1)
        addressed = C.addressed(state, resolves, actor)
        fields, added = _build(current, incoming, entry, kind or '', ws)
        made = _version_event(conn, uid, state, fields, added, note=note, task=task, actor=actor, workspace=ws)
        C.record_addressed(conn, uid, addressed, made['data']['version'], actor)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    return state


def edit(artifact: str, *, base: str, path: str = '', edits: list[dict] | None = None, note: str = '',
         task: str | None = None, resolves=None, actor: dict | None = None, workspace: str | None = None) -> dict:
    """A new Version with find-and-replace edits applied to one text file of
    ``base``, in order; each ``old`` must occur exactly once when its turn
    comes. ``resolves`` names the Comments it addresses (ADR 0417)."""
    ws = workspace_name(workspace)
    actor = _agent_or_user(actor)
    if not edits:
        raise ValueError('edits is required: a list of {"old": ..., "new": ...}')
    with reading(ws) as conn:
        uid = uid_of(conn, artifact)
        state = state_of(conn, uid)
        _check_base(state, base)
        C.addressed(state, resolves, actor)
        current = version_of(state, None)
        _not_a_demo(state, current)
        target = F.clean_path(path) if path else current['entry']
        item = next((f for f in Deck.every_file(current) if f['path'] == target), None)
        if item is None:
            raise ValueError(f'{target} is not a file of {state["id"]}\'s latest Version')
        text = F.as_text(_stored(ws, item['sha256']))
        if text is None:
            raise ValueError(f'{target} is not text, so it cannot be edited; publish it instead')
        for number, change in enumerate(edits, 1):
            old, new = str(change.get('old', '')), str(change.get('new', ''))
            count = text.count(old) if old else 0
            if count != 1:
                where = 'is not in' if count == 0 else f'occurs {count} times in'
                raise ValueError(f'Edit {number}: its old text {where} {target}; give enough text to match once')
            text = text.replace(old, new, 1)
        note = _note(note, state['number'] + 1)
    changed = {target: text.encode('utf-8')}
    _refuse_credentials(changed)
    released: set[str] = set()
    with writing(ws) as conn:
        state = state_of(conn, uid_of(conn, artifact))
        _check_base(state, base)  # nobody published while the edit was scanned
        addressed = C.addressed(state, resolves, actor)
        current = version_of(state, None)
        fields, added = _build(current, changed, '', '', ws)
        made = _version_event(conn, uid, state, fields, added, note=note, task=task, actor=actor, workspace=ws)
        C.record_addressed(conn, uid, addressed, made['data']['version'], actor)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    return state


def _change(artifact: str, kind: str, data: dict, actor: dict, workspace: str | None) -> dict:
    ws = workspace_name(workspace)
    released: set[str] = set()
    with writing(ws) as conn:
        uid = uid_of(conn, artifact)
        append(conn, uid, kind, data, actor)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    return state


def rename(artifact: str, title: str, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    return _change(artifact, 'renamed', {'title': _line(title, 'title', TITLE_CHARS)}, _agent_or_user(actor),
                   workspace)


def describe(artifact: str, description: str, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    return _change(artifact, 'described', {'description': _description(description)}, _agent_or_user(actor),
                   workspace)


def move(artifact: str, project_name: str | None, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    name = _line(project_name, 'project', PROJECT_CHARS, required=False) or None
    return _change(artifact, 'moved', {'project': name}, _agent_or_user(actor), workspace)


def tag(artifact: str, tags, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    """Replace the Artifact's tags."""
    return _change(artifact, 'tagged', {'tags': _tags(tags)}, _agent_or_user(actor), workspace)


def pin(artifact: str, pinned: bool, *, actor: dict | None = None, workspace: str | None = None) -> dict:
    return _change(artifact, 'pinned', {'pinned': bool(pinned)}, _agent_or_user(actor), workspace)


def keep(artifact: str, version: str, kept: bool = True, *, actor: dict | None = USER,
         workspace: str | None = None) -> dict:
    """Mark a Version Keep, so pruning leaves it; the person's alone."""
    who = _person(actor)
    ws = workspace_name(workspace)
    released: set[str] = set()
    with writing(ws) as conn:
        uid = uid_of(conn, artifact)
        found = version_of(state_of(conn, uid), version)
        if found['pruned'] and kept:
            raise ValueError(f'v{found["number"]} was pruned; its files are gone, so it cannot be kept')
        append(conn, uid, 'kept', {'version': found['id'], 'kept': bool(kept)}, who)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    return state


def arrange(artifact: str, *, base: str, changes: list, actor: dict | None = USER,
            workspace: str | None = None) -> tuple[dict, list[str], bool]:
    """Publish one round of canvas edits over the latest Version in the same write."""
    who, ws = _person(actor), workspace_name(workspace)
    released: set[str] = set()
    with writing(ws) as conn:
        uid = uid_of(conn, artifact)
        state = state_of(conn, uid)
        current = version_of(state, None)
        if not isinstance(base, str) or not base or base == 'latest':
            raise ValueError('Name the canvas Version you opened.')
        if version_of(state, base)['kind'] != canvas.KIND or current['kind'] != canvas.KIND:
            raise Conflict('Open the latest Version. This Artifact has changed Kind.')
        board = canvas.read(current, ws)
        note, skipped = canvas.arrange(board, changes)
        if not note:
            return state, skipped, False
        incoming = _incoming({canvas.ENTRY: json.dumps(board, ensure_ascii=False)}, None, [])
        _refuse_credentials(incoming)
        fields, added = _build(current, incoming, canvas.ENTRY, canvas.KIND, ws)
        _version_event(conn, uid, state, fields, added, note=_note(note, state['number'] + 1),
                       task=None, actor=who, workspace=ws)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    return state, skipped, True


def restore(artifact: str, version: str, *, actor: dict | None = USER, workspace: str | None = None) -> dict:
    """Publish a copy of an earlier Version as the newest; the person's."""
    who = _person(actor)
    ws = workspace_name(workspace)
    released: set[str] = set()
    with writing(ws) as conn:
        uid = uid_of(conn, artifact)
        state = state_of(conn, uid)
        found = version_of(state, version)
        if found['pruned']:
            raise ValueError(f'v{found["number"]} was pruned; its files are gone')
        fields = {'entry': found['entry'], 'kind': found['kind'], 'files': found['files']}
        if found.get('notes'):
            fields['notes'] = found['notes']
        if found.get('presents'):
            fields['presents'] = found['presents']  # a Demo's Version still presents what it did (ADR 0419)
        _version_event(conn, uid, state, fields, {}, note=f'Restored v{found["number"]}', task=None, actor=who,
                       workspace=ws, restored_from=found['id'])
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    return state


def delete(artifact: str, *, actor: dict | None = USER, workspace: str | None = None) -> dict:
    """Delete an Artifact on every device; the person's alone."""
    who = _person(actor)
    ws = workspace_name(workspace)
    released: set[str] = set()
    with writing(ws) as conn:
        uid = uid_of(conn, artifact)
        before = state_of(conn, uid)
        artifact_id = before['id']
        append(conn, uid, 'deleted', {'id': artifact_id}, who)
        state = project(conn, uid, released)
        if before.get('kind') == F.DEMO:
            from .demos import release
            release(conn, before, who, released)
    remove_unneeded(ws, released)
    return {**state, 'id': artifact_id}


def set_thumbnail(artifact: str, version: str, data: bytes, *, actor: dict | None = None,
                  workspace: str | None = None) -> dict:
    """Record a PNG thumbnail for a Version (ADR 0409); the earliest one wins."""
    if not data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise ValueError('A thumbnail is a PNG')
    if len(data) > 2 * 1024 * 1024:
        raise ValueError('A thumbnail may hold at most 2 MB')
    ws = workspace_name(workspace)
    who = _agent_or_user(actor)
    sha = F.digest(data)
    released: set[str] = {sha}  # kept only when it is the Version's thumbnail
    with writing(ws) as conn:
        uid = uid_of(conn, artifact)
        found = version_of(state_of(conn, uid), version)
        put_file(ws, sha, data)
        append(conn, uid, 'thumbnail', {'version': found['id'], 'sha256': sha}, who)
        state = project(conn, uid, released)
    remove_unneeded(ws, released)
    return state


__all__ = ['Conflict', 'create', 'publish', 'edit', 'rename', 'describe', 'move', 'tag', 'pin', 'keep', 'restore',
           'delete', 'set_thumbnail', 'artifact_ref']
