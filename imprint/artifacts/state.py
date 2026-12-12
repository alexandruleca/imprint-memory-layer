"""An Artifact's state, folded from its events in clock order (ADR 0406).

Every device that holds the same events computes the same state: the same
Versions, the same latest one, and the same Versions pruned.
"""

from __future__ import annotations

from ..event_clock import seconds


# How many of an Artifact's newest Versions keep their files; Versions the
# person marked Keep, and those a Public link not yet ended shows (ADR 0412),
# are kept beside them.
KEEP_VERSIONS = 50


def _who(event: dict) -> dict:
    who = {'kind': event['actor'], 'device': event['device']}
    if event['actor'] == 'agent':
        who.update(session=event.get('session'), name=event.get('agent'), client=event.get('client'))
    return who


def order(version: dict) -> tuple:
    """Versions in the order they count: by number, then clock, then id."""
    return version['number'], version['hlc'], version['id']


def fold(events: list[dict]) -> dict:
    state: dict = {}
    versions: dict[str, dict] = {}
    links: dict[str, dict] = {}
    for event in events:
        kind, data, at = event['kind'], event['data'], seconds(event['hlc'])
        if kind == 'created':
            if state:
                continue  # one creation per Artifact; a copy of it changes nothing
            state = {'uid': event['artifact'], 'id': data['id'], 'title': data['title'],
                     'description': data['description'], 'project': data.get('project'),
                     'tags': list(data.get('tags') or []), 'pinned': False, 'deleted': False,
                     'created_at': at, 'created_by': _who(event), 'updated_at': at}
            continue
        if not state:
            continue  # an event that arrived before its creation waits for it
        if kind == 'published':
            if data['version'] in versions:
                continue
            versions[data['version']] = {
                'id': data['version'], 'number': int(data['number']), 'parent': data.get('parent'),
                'entry': data['entry'], 'kind': data['kind'], 'files': data['files'], 'note': data.get('note') or '',
                'task': data.get('task'), 'restored_from': data.get('restored_from'), 'by': _who(event),
                'at': at, 'hlc': event['hlc'], 'kept': False, 'thumbnail': None, 'pruned': False}
        elif kind == 'kept':
            if data['version'] in versions:
                versions[data['version']]['kept'] = bool(data['kept'])
            continue  # Keep is the person's bookkeeping, not a change of the Artifact
        elif kind == 'thumbnail':
            version = versions.get(data['version'])
            if version is not None and not version['thumbnail']:
                version['thumbnail'] = data['sha256']  # the earliest thumbnail wins on every device
            continue
        elif kind in ('shared', 'unshared', 'share_views'):
            _link_event(links, event, at)
            continue  # Public links are the person's bookkeeping, not a change of the Artifact
        elif kind == 'reidentified':
            # Another device drew the same id for an older Artifact (ADR 0408).
            # Both devices may record it; each records the same new id.
            former = state.setdefault('former_ids', [])
            if data['was'] not in former and data['was'] != data['id']:
                former.append(data['was'])
            state['id'] = data['id']
            continue
        elif kind == 'renamed':
            state['title'] = data['title']
        elif kind == 'described':
            state['description'] = data['description']
        elif kind == 'moved':
            state['project'] = data.get('project')
        elif kind == 'tagged':
            state['tags'] = list(data.get('tags') or [])
        elif kind == 'pinned':
            state['pinned'] = bool(data['pinned'])
        elif kind == 'deleted':
            state['deleted'] = True
            state['deleted_by'] = _who(event)
        else:
            continue  # an event a newer release wrote: kept, not understood
        state['updated_at'] = max(state['updated_at'], at)
    if not state:
        return {'deleted': True}
    ordered = sorted(versions.values(), key=order)
    shown = {link['version'] for link in links.values() if link['ended'] is None}
    for rank, version in enumerate(reversed(ordered)):
        version['pruned'] = rank >= KEEP_VERSIONS and not version['kept'] and version['id'] not in shown
    state['versions'] = ordered
    state['links'] = [{**link, 'views': sum(link['views'].values())}
                      for link in sorted(links.values(), key=lambda link: (link['created_at'], link['link']))]
    latest = ordered[-1] if ordered else None
    state['latest'] = latest['id'] if latest else None
    state['number'] = latest['number'] if latest else 0
    state['kind'] = latest['kind'] if latest else None
    return state


def _link_event(links: dict[str, dict], event: dict, at: float) -> None:
    """A Public link's events (ADR 0412): created by the person, ended by
    the person or, once it expired, by Imprint; its views are each device's
    highest count. The key and proof stay in the event, never in the state."""
    kind, data = event['kind'], event['data']
    if kind == 'shared':
        if data['link'] not in links and event['actor'] == 'user':
            links[data['link']] = {'link': data['link'], 'version': data['version'], 'host': data['host'],
                                   'expires_at': data['expires_at'], 'created_at': at, 'created_by': _who(event),
                                   'ended': None, 'views': {}}
        return
    link = links.get(data['link'])
    if link is None:
        return
    if kind == 'unshared':
        if link['ended'] is None:
            link['ended'] = {'reason': data['reason'], 'at': at, 'by': _who(event)}
    elif kind == 'share_views':
        link['views'][data['device']] = max(link['views'].get(data['device'], 0), int(data['count']))


def version_of(state: dict, ref: str | None) -> dict:
    """One Version of an Artifact: by its id, ``v3`` or ``3`` for its number,
    or the latest when ``ref`` is empty. LookupError when there is none or
    when two Versions share the number."""
    versions = state.get('versions') or []
    text = (ref or '').strip().lower()
    if not text or text == 'latest':
        if not versions:
            raise LookupError(f'{state["id"]} has no Version yet')
        return versions[-1]
    for version in versions:
        if version['id'] == text:
            return version
    number = text[1:] if text.startswith('v') and text[1:].isdigit() else text
    if number.isdigit():
        found = [v for v in versions if v['number'] == int(number)]
        if len(found) == 1:
            return found[0]
        if found:
            ids = ', '.join(f'{v["id"]} ({_label(v)})' for v in found)
            raise LookupError(f'{state["id"]} has {len(found)} Versions numbered {number}, made at the same '
                              f'time on different devices: {ids}. Name one by its id.')
    raise LookupError(f'{state["id"]} has no Version {ref}')


def _label(version: dict) -> str:
    by = version['by']
    return by.get('name') or by.get('client') or by.get('kind') or 'someone'
