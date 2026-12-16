"""Comments on an Artifact's Versions (ADR 0417).

A Comment is pinned to a spot in one Version (``anchors``), or to the whole
Artifact, by the person on the dashboard or, through a Public link, by a
visitor, whose Comment the device that received it records as Imprint. Its
text is plain, at most ``TEXT_CHARS`` characters once redacted, as every
write is (ADR 0060). Its events are ``commented``, ``comment_addressed`` (an
agent's Version addresses it), and the person's ``comment_resolved``,
``comment_reopened`` and ``comment_deleted``; ``state.fold`` folds them into
the Artifact's ``comments``, and they sync with the Artifact (ADR 0408).

On a later Version a Comment's pin is drawn where ``anchors.refind`` finds
its spot again; otherwise the Comment is listed as on its own Version.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
from typing import Callable

from ..tasks.actors import USER, _actor
from . import anchors, canvas, deck
from .state import COMMENT_ACTORS, order, version_of
from .store import ID_ALPHABET, ID_LENGTH, append, artifact_ref, get_file, project, reading, state_of, uid_of, \
    workspace_name, writing

COMMENT_ID = re.compile(f'C-[{ID_ALPHABET}]{{{ID_LENGTH}}}')
TEXT_CHARS = 2000
NAME_CHARS = 60
# Comments one visitor id may leave through one link (ADR 0417).
VISITOR_COMMENTS = 50
# Visitors' Comments one link keeps, whatever ids they give: a visitor id is
# whatever the sender chooses, so the 50 alone would not bound a link.
# Resolved ones count; ones the person deleted do not.
VISITOR_LINK_COMMENTS = 1000
VISITOR_ID = re.compile(r'[A-Za-z0-9_-]{8,64}')
LINK_ID = re.compile(r'[a-z2-7]{24}')
EVENTS = frozenset(COMMENT_ACTORS)

# What plain text leaves out: control characters but line breaks and tabs,
# and the marks that reorder how text reads, so a Comment reads as typed.
_HIDDEN = re.compile('[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u2028\u2029\u202a-\u202e\u2066-\u2069]')


def comment_ref(value) -> str:
    """A Comment id in its stored form, from ``C-7k2pq``, ``c-7K2PQ`` or ``7k2pq``."""
    text = str(value or '').strip()
    if text[:2].lower() == 'c-':
        text = text[2:]
    return 'C-' + text.lower()


def plain(text: str) -> str:
    """``text`` as plain text: line breaks as ``\\n``, without control or
    reordering characters, without space around it."""
    return _HIDDEN.sub('', text.replace('\r\n', '\n').replace('\r', '\n')).strip()


def is_plain(text, limit: int, *, line: bool = False) -> bool:
    """Whether a synced text is plain text in the stored form."""
    return (isinstance(text, str) and 0 < len(text) <= limit and plain(text) == text
            and not (line and '\n' in text))


def _redacted(texts: list[str]) -> list[str]:
    from ..redaction import redact_all
    return redact_all(texts)


def text_of(value) -> str:
    """A Comment's text as it is stored: plain and redacted, at most
    ``TEXT_CHARS`` characters."""
    if not isinstance(value, str):
        raise ValueError('A Comment\'s text is a string')
    text = plain(value)
    if not text:
        raise ValueError('A Comment needs text')
    if len(text) > TEXT_CHARS:
        raise ValueError(f'A Comment has at most {TEXT_CHARS} characters; this one has {len(text)}')
    text = _redacted([text])[0]
    if len(text) > TEXT_CHARS:
        raise ValueError(f'A Comment has at most {TEXT_CHARS} characters once its secrets are replaced; this '
                         f'one has {len(text)}')
    return text


def visitor_of(value) -> dict:
    """A visitor author as it is stored: the display name they chose
    (redacted, one line), the link it came through and, when given, the
    random id their browser keeps."""
    if not isinstance(value, dict):
        raise ValueError('A visitor is an object with a name and a link')
    name = ' '.join(plain(str(value.get('name') or '')).split())
    if not name:
        raise ValueError('A visitor names themselves')
    # Cut and redacted, then collapsed again: a cut can end on a space, and
    # sync takes only the collapsed form (valid_author).
    name = ' '.join(_redacted([name[:NAME_CHARS]])[0][:NAME_CHARS].split())
    link = value.get('link')
    if not (isinstance(link, str) and LINK_ID.fullmatch(link)):
        raise ValueError('A visitor comes through a Public link')
    author = {'kind': 'visitor', 'name': name, 'link': link}
    if value.get('visitor') is not None:
        if not (isinstance(value['visitor'], str) and VISITOR_ID.fullmatch(value['visitor'])):
            raise ValueError('A visitor id is 8 to 64 letters, digits, "-" or "_"')
        author['visitor'] = value['visitor']
    return author


def valid_author(author, actor: str) -> bool:
    """Whether a synced Comment's author is one of the two forms and the
    one its actor records: the person's own, or a visitor's Imprint took."""
    if not isinstance(author, dict):
        return False
    if actor == 'user':
        return author == {'kind': 'person'}
    if actor != 'system' or author.get('kind') != 'visitor' or not set(author) <= {'kind', 'name', 'link', 'visitor'}:
        return False
    return (is_plain(author.get('name'), NAME_CHARS, line=True) and ' '.join(author['name'].split()) == author['name']
            and isinstance(author.get('link'), str) and bool(LINK_ID.fullmatch(author['link']))
            and (author.get('visitor') is None or (isinstance(author['visitor'], str)
                                                   and bool(VISITOR_ID.fullmatch(author['visitor'])))))


def valid_event(kind: str, data: dict, actor: str) -> bool:
    """Whether a Comment event a paired device sent is in its one form,
    written by an actor who may write it (``state.COMMENT_ACTORS``). That
    what it names exists, sync checks against the store."""
    if actor not in COMMENT_ACTORS[kind] or not (isinstance(data.get('comment'), str)
                                                 and COMMENT_ID.fullmatch(data['comment'])):
        return False
    from .store import VERSION_ID
    if kind == 'commented':
        return (set(data) <= {'comment', 'version', 'text', 'author', 'pin'}
                and isinstance(data.get('version'), str) and bool(VERSION_ID.fullmatch(data['version']))
                and is_plain(data.get('text'), TEXT_CHARS) and valid_author(data.get('author'), actor)
                and anchors.valid(data.get('pin')))
    if kind == 'comment_addressed':
        return (set(data) == {'comment', 'version'} and isinstance(data['version'], str)
                and bool(VERSION_ID.fullmatch(data['version'])))
    return set(data) == {'comment'}


# ── What the person, Imprint and agents do ──

def _draw_id(conn) -> str:
    while True:
        candidate = 'C-' + ''.join(secrets.choice(ID_ALPHABET) for _ in range(ID_LENGTH))
        if conn.execute('SELECT 1 FROM comments WHERE id = ?', (candidate,)).fetchone() is None:
            return candidate


def _find(state: dict, comment: str) -> dict:
    ref = comment_ref(comment)
    found = next((item for item in state.get('comments') or [] if item['id'] == ref), None)
    if found is None:
        raise LookupError(f'{state["id"]} has no Comment {ref}')
    return found


def add(artifact: str, version: str | None, text: str, pin: dict | None = None, *, visitor: dict | None = None,
        actor: dict | None = USER, workspace: str | None = None) -> tuple[dict, dict]:
    """A new Comment on one Version (the latest when ``version`` is empty),
    pinned to ``pin`` or to the whole Artifact: the person's, or, with
    ``visitor``, a visitor's that Imprint received through a live Public link
    to that Version. Returns the Artifact's state and the Comment."""
    who = _actor(actor)
    if visitor is None and who['kind'] != 'user':
        raise PermissionError('Only the person comments here; agents answer Comments with a new Version')
    if visitor is not None and who['kind'] != 'system':
        raise PermissionError('A visitor\'s Comment is recorded by Istaryo, as it arrives through a Public link')
    author = {'kind': 'person'} if visitor is None else visitor_of(visitor)
    text = text_of(text)
    ws = workspace_name(workspace)
    with writing(ws) as conn:
        uid = uid_of(conn, artifact_ref(artifact))
        state = state_of(conn, uid)
        found = version_of(state, version)
        pin = _redacted_pin(anchors.clean(pin, found['kind']))
        if pin and found['kind'] == canvas.KIND:
            surface = surface_of(ws, found)
            if anchors.refind(pin, {}, surface) is None:
                raise ValueError('The canvas has no such screen or page.')
        if visitor is not None:
            _visitor_may(state, found, author)
            pin = _visitor_pin(ws, found, state['title'], pin)
        comment_id = _draw_id(conn)
        data = {'comment': comment_id, 'version': found['id'], 'text': text, 'author': author, 'pin': pin}
        append(conn, uid, 'commented', data, who)
        state = project(conn, uid)
    poke(state, [found['id']])
    return state, _find(state, comment_id)


def _redacted_pin(pin: dict | None) -> dict | None:
    """A passage's text redacted like the Comment's: it is the Version's
    text, already refused at publishing when it held a credential, but what
    a page's scripts write is read too."""
    if pin is None or pin['type'] != 'passage':
        return pin
    quote, prefix, suffix = _redacted([pin['quote'], pin['prefix'], pin['suffix']])
    return {'type': 'passage', 'quote': quote[:anchors.QUOTE_CHARS], 'prefix': prefix[-anchors.CONTEXT_CHARS:],
            'suffix': suffix[:anchors.CONTEXT_CHARS]}


def _visitor_pin(workspace: str, version: dict, title: str, pin: dict | None) -> dict | None:
    """A visitor's pin as it is kept. A passage comes from the visitor's
    browser, so it is kept only as the Version's own text, the quote where
    the Version holds it and the text around it there; a quote the Version
    does not hold leaves the Comment on the whole Artifact. Agents then read
    no words of a visitor's but their quoted Comment."""
    if pin is None or pin['type'] != 'passage':
        return pin
    return anchors.on_text(pin, surface_of(workspace, version, title))


def _visitor_may(state: dict, version: dict, author: dict) -> None:
    now = time.time()
    link = next((item for item in state.get('links') or [] if item['link'] == author['link']), None)
    if link is None or link['version'] != version['id']:
        raise PermissionError('That Public link does not show this Version')
    if link['ended'] is not None or link['expires_at'] <= now:
        raise PermissionError('That Public link has ended')
    through = [item['author'] for item in state.get('comments') or []
               if item['author'].get('kind') == 'visitor' and item['author'].get('link') == author['link']]
    if len(through) >= VISITOR_LINK_COMMENTS:
        raise PermissionError('This link takes no more Comments')
    if author.get('visitor') and sum(1 for item in through
                                     if item.get('visitor') == author['visitor']) >= VISITOR_COMMENTS:
        raise PermissionError(f'A visitor leaves at most {VISITOR_COMMENTS} Comments through one link')


def _person_change(artifact: str, comment: str, kind: str, actor: dict | None, workspace: str | None,
                   needed: Callable[[dict], bool]) -> dict:
    who = _actor(actor)
    if who['kind'] != 'user':
        raise PermissionError('Only the person resolves, reopens or deletes a Comment, from the dashboard')
    ws = workspace_name(workspace)
    with writing(ws) as conn:
        uid = uid_of(conn, artifact_ref(artifact))
        state = state_of(conn, uid)
        found = _find(state, comment)
        if needed(found):
            append(conn, uid, kind, {'comment': found['id']}, who)
            state = project(conn, uid)
    return state


def resolve(artifact: str, comment: str, *, actor: dict | None = USER, workspace: str | None = None) -> dict:
    """The person marks a Comment done; returns the Artifact's state."""
    return _person_change(artifact, comment, 'comment_resolved', actor, workspace,
                          lambda found: found['state'] != 'resolved')


def reopen(artifact: str, comment: str, *, actor: dict | None = USER, workspace: str | None = None) -> dict:
    """The person opens a resolved Comment again."""
    return _person_change(artifact, comment, 'comment_reopened', actor, workspace,
                          lambda found: found['state'] == 'resolved')


def delete(artifact: str, comment: str, *, actor: dict | None = USER, workspace: str | None = None) -> dict:
    """The person deletes a Comment on every device."""
    return _person_change(artifact, comment, 'comment_deleted', actor, workspace, lambda found: True)


def addressed(state: dict, resolves, actor: dict) -> list[str]:
    """The Comments an agent's new Version says it addresses, checked before
    the Version is published: each one a Comment of this Artifact."""
    if not resolves:
        return []
    if isinstance(resolves, str) or not isinstance(resolves, (list, tuple)):
        raise ValueError('resolves is a list of Comment ids, e.g. ["C-7k2pq"]')
    if actor['kind'] != 'agent':
        raise PermissionError('resolves is for agents\' Versions; the person resolves a Comment on the dashboard')
    ids = []
    for value in resolves:
        found = _find(state, value)['id']
        if found not in ids:
            ids.append(found)
    return ids


def record_addressed(conn, uid: str, ids: list[str], version: str, actor: dict) -> None:
    """Inside the publish's write: the new Version addresses these Comments."""
    for comment in ids:
        append(conn, uid, 'comment_addressed', {'comment': comment, 'version': version}, actor)


def poke(state: dict, versions: list[str]) -> None:
    """Have the agent sessions that published these Versions hear of the new
    Comments on them within seconds, through the notice registry."""
    sessions = [version['by']['session'] for version in state.get('versions') or []
                if version['id'] in versions and version['by'].get('kind') == 'agent' and version['by'].get('session')]
    if sessions:
        from .. import notices
        notices.poke(sessions)


# ── Reading them ──

def get(artifact: str, comment: str, workspace: str | None = None) -> tuple[dict, dict]:
    with reading(workspace) as conn:
        state = state_of(conn, uid_of(conn, artifact_ref(artifact)))
    return state, _find(state, comment)


def open_ones(state: dict) -> list[dict]:
    return [comment for comment in state.get('comments') or [] if comment['state'] == 'open']


_SURFACES: dict[tuple[str, str, str], anchors.Surface] = {}
_SURFACES_LOCK = threading.Lock()
SURFACES_KEPT = 64


def entry_sha(version: dict) -> str:
    return next((item['sha256'] for item in version['files'] if item['path'] == version['entry']), '')


def surface_of(workspace: str, version: dict, title: str = '') -> anchors.Surface:
    """A Version as ``anchors.refind`` reads it, kept by its entry file's
    SHA-256 and Kind. One whose file is not on this device yet reads as
    empty, and is read again next time."""
    sha, kind = entry_sha(version), version['kind']
    key = (workspace, kind, sha)
    with _SURFACES_LOCK:
        if key in _SURFACES:
            return _SURFACES[key]
    if kind == canvas.KIND:
        try:
            screens = canvas.read(version, workspace)['screens']
        except (ValueError, LookupError):
            return anchors.Surface(kind, sha)
        found = anchors.Surface(kind, sha, screens=frozenset(s['id'] for s in screens),
                                pages=frozenset(s['page'] for s in screens))
    elif kind in anchors.PICTURES:
        found = anchors.surface(kind, sha, None)
    else:
        try:
            data = get_file(workspace, sha)
        except (LookupError, ValueError):
            return anchors.Surface(kind, sha)
        from . import render
        page = render.view(kind, version['entry'], data, title)
        found = anchors.surface(kind, sha, page if page is not None else data.decode('utf-8', errors='replace'))
    with _SURFACES_LOCK:
        if len(_SURFACES) >= SURFACES_KEPT:
            _SURFACES.pop(next(iter(_SURFACES)))
        _SURFACES[key] = found
    return found


def placed(state: dict, shown: dict, load: Callable[[dict], anchors.Surface]) -> list[dict]:
    """Every Comment with where it is on the Version ``shown``: ``here`` is
    the pin to draw there or None, and ``where`` says why: ``own`` (made on
    it), ``carried`` (found again on it), ``elsewhere`` (an earlier Version's
    spot that is not on it), ``later`` (made on a later Version) or ``whole``
    (on the whole Artifact). ``load`` reads a Version's surface."""
    versions = {version['id']: version for version in state.get('versions') or []}
    surfaces: dict[str, anchors.Surface] = {}
    found = []
    for comment in state.get('comments') or []:
        made_on = versions[comment['version']]
        if comment['pin'] is None:
            where, here = 'whole', None
        elif comment['version'] == shown['id']:
            where, here = 'own', comment['pin']
        elif order(made_on) > order(shown):
            where, here = 'later', None
        else:
            if shown['id'] not in surfaces:
                surfaces[shown['id']] = load(shown)
            here = anchors.refind(comment['pin'], {'kind': made_on['kind'], 'entry': entry_sha(made_on)},
                                  surfaces[shown['id']])
            where = 'carried' if here is not None else 'elsewhere'
        found.append({**comment, 'number': made_on['number'], 'here': here, 'where': where})
    return found


def hint(workspace: str, state: dict, comment: dict) -> str:
    """What the element a Comment is pinned to holds on its own Version,
    for agents to tell which one it is; empty when unknown. On a deck, the
    slide the pin sits on is named first (ADR 0457)."""
    pin = comment.get('pin')
    if not pin or pin['type'] != 'element':
        return ''
    version = next((v for v in state['versions'] if v['id'] == comment['version']), None)
    if version is None or version['pruned']:
        return ''
    if 'screen' in pin:
        try:
            screens = canvas.read(version, workspace)['screens']
            path = next(s['file'] for s in screens if s['id'] == pin['screen'])
            sha = next(f['sha256'] for f in version['files'] if f['path'] == path)
            html = get_file(workspace, sha).decode('utf-8')
            return anchors.surface('page', sha, html).elements.get(pin['path'].lower(), '')
        except (LookupError, ValueError, StopIteration):
            return ''
    text = surface_of(workspace, version, state['title']).elements.get(pin['path'].lower(), '')
    if version['kind'] != deck.KIND:
        return text
    try:
        html = get_file(workspace, entry_sha(version)).decode('utf-8')
    except (LookupError, ValueError):  # not on this device yet, or not text
        return text
    slide = deck.slide_of(pin, html)
    if slide is None:
        return text
    named = f'slide {slide["id"]}' + (f' "{slide["title"]}"' if slide['title'] != slide['id'] else '')
    return f'{named}: {text}' if text else named


__all__ = ['COMMENT_ID', 'TEXT_CHARS', 'EVENTS', 'comment_ref', 'add', 'resolve', 'reopen', 'delete', 'addressed',
           'record_addressed', 'open_ones', 'placed', 'surface_of', 'hint', 'get']
