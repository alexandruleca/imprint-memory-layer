"""An Artifact's state, folded from its events in clock order (ADR 0406).

Every device that holds the same events computes the same state: the same
Versions, the same latest one, and the same Versions pruned.
"""

from __future__ import annotations

from ..event_clock import seconds
from .anchors import valid as valid_pin


# How many of an Artifact's newest Versions keep their files; Versions the
# person marked Keep, those a Public link not yet ended shows (ADR 0412) and
# those a Demo not deleted presents (ADR 0419) are kept beside them.
KEEP_VERSIONS = 50

# Who records that a Demo keeps a Version of the Artifact it presents (ADR
# 0419): the person saving or deleting it, or Imprint.
DEMO_REF_ACTORS = {'user', 'system'}

# Who may write each Comment event (ADR 0417): the person comments, or
# Imprint records a visitor's Comment; agents mark one addressed; only the
# person resolves, reopens or deletes one.
COMMENT_ACTORS = {'commented': {'user', 'system'}, 'comment_addressed': {'agent'}, 'comment_resolved': {'user'},
                  'comment_reopened': {'user'}, 'comment_deleted': {'user'}}
# The author a Comment's event names for each actor who records it.
COMMENT_AUTHORS = {'user': 'person', 'system': 'visitor'}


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
    comments: dict[str, dict] = {}
    gone: set[str] = set()
    demos: dict[str, set[str]] = {}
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
            if isinstance(data.get('presents'), dict):
                versions[data['version']]['presents'] = dict(data['presents'])  # a Demo's (ADR 0419)
            if isinstance(data.get('notes'), dict):
                versions[data['version']]['notes'] = dict(data['notes'])  # a deck's, apart from its files (ADR 0457)
        elif kind == 'kept':
            if data['version'] in versions:
                versions[data['version']]['kept'] = bool(data['kept'])
            continue  # Keep is the person's bookkeeping, not a change of the Artifact
        elif kind == 'thumbnail':
            version = versions.get(data['version'])
            if version is not None and not version['thumbnail']:
                version['thumbnail'] = data['sha256']  # the earliest thumbnail wins on every device
            continue
        elif kind in ('shared', 'shared_external', 'unshared', 'share_views'):
            if kind == 'shared_external':
                # Earlier versions stored unknown events without validating them.
                from .sync import valid_external_event
                if not valid_external_event(event):
                    continue
            _link_event(links, event, at)
            continue  # Public links are the person's bookkeeping, not a change of the Artifact
        elif kind in COMMENT_ACTORS:
            _comment_event(comments, gone, event, versions, links, at)
            continue  # Comments are about the Artifact, not changes of it
        elif kind == 'demo_ref':
            if event['actor'] in DEMO_REF_ACTORS and isinstance(data.get('demo'), str):
                if data.get('held') is True and isinstance(data.get('version'), str):
                    demos.setdefault(data['demo'], set()).add(data['version'])
                elif data.get('held') is False:
                    demos.pop(data['demo'], None)
            continue  # a Demo keeping a Version is bookkeeping, not a change of the Artifact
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
    shown |= {version for held in demos.values() for version in held}  # what Demos replay (ADR 0419)
    for rank, version in enumerate(reversed(ordered)):
        version['pruned'] = rank >= KEEP_VERSIONS and not version['kept'] and version['id'] not in shown
    state['versions'] = ordered
    state['links'] = [{**link, 'views': sum(link['views'].values())}
                      for link in sorted(links.values(), key=lambda link: (link['created_at'], link['link']))]
    state['comments'] = sorted(comments.values(), key=lambda comment: (comment['hlc'], comment['id']))
    state['comments_deleted'] = sorted(gone)
    state['demos'] = [{'demo': demo, 'versions': sorted(held)} for demo, held in sorted(demos.items())]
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
    if kind in ('shared', 'shared_external'):
        if data['link'] not in links and event['actor'] == 'user':
            links[data['link']] = {'link': data['link'], 'version': data['version'], 'host': data['host'],
                                   'expires_at': data['expires_at'], 'created_at': at, 'created_by': _who(event),
                                   'ended': None, 'views': {}}
            if kind == 'shared_external':
                links[data['link']].update({k: data[k] for k in ('link_format', 'viewer_host', 'relay_origin')})
        return
    link = links.get(data['link'])
    if link is None:
        return
    if kind == 'unshared':
        if link['ended'] is None:
            link['ended'] = {'reason': data['reason'], 'at': at, 'by': _who(event)}
    elif kind == 'share_views':
        link['views'][data['device']] = max(link['views'].get(data['device'], 0), int(data['count']))


def _derived_comment_id(event_id: str, taken) -> str:
    """The id a Comment takes when another Comment of the Artifact already
    has the one its device drew: derived from its event, so every device
    gives it the same one."""
    import hashlib
    from .store import ID_ALPHABET, ID_LENGTH
    attempt = 0
    while True:
        digest = hashlib.sha256(f'{event_id}:{attempt}'.encode()).digest()
        found = 'C-' + ''.join(ID_ALPHABET[byte % len(ID_ALPHABET)] for byte in digest[:ID_LENGTH])
        if found not in taken:
            return found
        attempt += 1


def _comment_event(comments: dict[str, dict], gone: set[str], event: dict, versions: dict[str, dict],
                   links: dict[str, dict], at: float) -> None:
    """A Comment's event (ADR 0417), when the actor may write it and what it
    names exists: a Comment on one of the Artifact's Versions (a visitor's
    through a link that shows that Version), an agent's Version that
    addresses it, and the person's resolving, reopening or deleting it. A
    deleted Comment takes no later event."""
    kind, data = event['kind'], event['data']
    if event['actor'] not in COMMENT_ACTORS[kind] or not isinstance(data.get('comment'), str):
        return
    if kind == 'commented':
        # Sync takes only well-formed Comments; one an older release kept
        # unread is checked here too.
        author = data.get('author')
        if not (isinstance(author, dict) and author.get('kind') == COMMENT_AUTHORS[event['actor']]
                and isinstance(data.get('version'), str) and data['version'] in versions
                and isinstance(data.get('text'), str) and valid_pin(data.get('pin'))):
            return
        link = author.get('link')
        if author['kind'] == 'visitor' and not (isinstance(link, str) and link in links
                                                and links[link]['version'] == data['version']):
            return
        comment_id = data['comment']
        if comment_id in comments or comment_id in gone:
            comment_id = _derived_comment_id(event['id'], set(comments) | gone)
        comments[comment_id] = {
            'id': comment_id, 'version': data['version'], 'text': data['text'], 'author': dict(author),
            'pin': data.get('pin'), 'at': at, 'hlc': event['hlc'], 'by': _who(event), 'state': 'open',
            'resolved': None, 'addressed': []}
        return
    comment = comments.get(data.get('comment'))
    if comment is None:
        return
    if kind == 'comment_addressed':
        version = versions.get(data['version']) if isinstance(data.get('version'), str) else None
        if version is not None and all(item['version'] != version['id'] for item in comment['addressed']):
            comment['addressed'].append({'version': version['id'], 'number': version['number'], 'at': at,
                                         'by': _who(event)})
    elif kind == 'comment_resolved':
        comment.update(state='resolved', resolved={'at': at, 'by': _who(event)})
    elif kind == 'comment_reopened':
        comment.update(state='open', resolved=None)
    elif kind == 'comment_deleted':
        del comments[comment['id']]
        gone.add(comment['id'])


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
