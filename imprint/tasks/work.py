"""Finding work (ADRs 0211, 0219): what an agent may take unasked, a Feature's frontier, and a handoff."""

from __future__ import annotations

import json
import re
import time

from ..sqlite_rows import fetch
from . import actors, sessions
from .actors import _who
from .platforms import matches
from .store import _events, _reading, _uid, _writing
from .view import _View, _order, _view


AUTONOMY = ('off', 'stale', 'ready')


def autonomy(workspace: str | None = None) -> str:
    """What agents in this workspace take unasked: ``off``, ``stale`` (Stale
    Tasks only) or ``ready`` (Ready and Stale). A workspace's own choice,
    else this device's ``tasks.autonomy``."""
    with _reading(workspace) as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'autonomy'").fetchone() if conn else None
    if row and row['value'] in AUTONOMY:
        return row['value']
    from ..config_schema import resolve
    value = str(resolve('tasks.autonomy')[0]).strip().lower()
    return value if value in AUTONOMY else 'ready'


def set_autonomy(value: str, workspace: str | None = None) -> str:
    value = (value or '').strip().lower()
    if value not in AUTONOMY:
        raise ValueError('autonomy is off, stale or ready')
    with _writing(workspace) as conn:
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES ('autonomy', ?, ?) "
                     'ON CONFLICT (key) DO UPDATE SET value = excluded.value, '
                     'updated_at = MAX(excluded.updated_at, updated_at + 0.001)', (value, time.time()))
    return value


DISPATCHING = 'dispatching:'


# The roles a device announces when its record predates them (ADR 0237): the old switch's.
_SWITCH_ROLES = ['work', 'review']
_ROLE = re.compile(r'[a-z]{1,16}')


def announce_dispatching(device: str, name: str, on: bool, workspace: str | None = None,
                         roles=None, *, review_branches: bool = True, decides: bool = False) -> None:
    """Tell paired devices whether this device's Dispatcher is switched on
    for this workspace (ADR 0220), and with which roles (ADR 0237). The
    switches stay on the device; this copy travels with the Board only so
    other devices can show it. ``on`` stays for releases that read only it.
    ``decides``: Mend decides for the person there (ADR 0491)."""
    value = {'on': bool(on), 'name': str(name)[:64]}
    if roles is not None:
        value['roles'] = sorted({str(role) for role in roles if _ROLE.fullmatch(str(role))})
    if not review_branches:
        value['review_branches'] = False
    if decides:
        value['decides'] = True
    value = json.dumps(value)
    with _writing(workspace) as conn:
        conn.execute('INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) '
                     'ON CONFLICT (key) DO UPDATE SET value = excluded.value, '
                     'updated_at = MAX(excluded.updated_at, updated_at + 0.001)',
                     (f'{DISPATCHING}{device}', value, time.time()))


def dispatching(workspace: str | None = None) -> list[dict]:
    """Every device that announced its Dispatcher for this workspace:
    ``{'device', 'name', 'on', 'roles', 'at', 'decides'}``. A device that announced no
    roles (an earlier release) has the old switch's, Work and Review, while on."""
    with _reading(workspace) as conn:
        rows = conn.execute('SELECT key, value, updated_at FROM settings WHERE key LIKE ?',
                            (f'{DISPATCHING}%',)).fetchall() if conn else []
    from . import platforms
    off = {d['device'] for d in platforms.devices(workspace) if d.get('board') is False}
    found = []
    for row in rows:
        try:
            value = json.loads(row['value'])
            on = bool(value['on']) and row['key'][len(DISPATCHING):] not in off
            roles = value.get('roles')
            roles = sorted({r for r in roles if isinstance(r, str) and _ROLE.fullmatch(r)}) \
                if isinstance(roles, list) else (list(_SWITCH_ROLES) if on else [])
            found.append({'device': row['key'][len(DISPATCHING):], 'name': str(value['name']), 'on': on,
                          'roles': roles if on else [], 'at': float(row['updated_at']),
                          'review_branches': value.get('review_branches') is not False,
                          'decides': on and 'mend' in roles and value.get('decides') is True})
        except (ValueError, KeyError, TypeError):
            continue
    return sorted(found, key=lambda d: d['name'].lower())


# A device that keeps to itself: it takes only Tasks made on it, and others leave those alone (ADR 0272).
KEEP = 'keep:'


def set_keep_to_device(on: bool, workspace: str | None = None) -> bool:
    """Switch this device's keeping to itself on or off for the workspace,
    as a setting paired devices receive (ADR 0272)."""
    if not isinstance(on, bool):
        raise ValueError('on is true or false')
    with _writing(workspace) as conn:
        conn.execute('INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) '
                     'ON CONFLICT (key) DO UPDATE SET value = excluded.value, '
                     'updated_at = MAX(excluded.updated_at, updated_at + 0.001)',
                     (f'{KEEP}{actors._device()}', 'on' if on else 'off', time.time()))
    return on


def keeping(workspace: str | None = None) -> set[str]:
    """The devices, by id, that keep to themselves in the workspace."""
    with _reading(workspace) as conn:
        rows = conn.execute("SELECT key FROM settings WHERE key LIKE ? AND value = 'on'",
                            (f'{KEEP}%',)).fetchall() if conn else []
    return {row['key'][len(KEEP):] for row in rows}


def kept_away(state: dict, kept: set[str], here: str | None = None) -> bool:
    """Whether this device must leave ``state`` alone unasked (ADR 0272):
    it keeps to itself and the Task was made on another device, or the
    device the Task was made on keeps to itself."""
    here = here or actors._device()
    origin = (state.get('created_by') or {}).get('device')
    if here in kept:
        return origin != here
    return bool(origin) and origin in kept and origin != here


# Where a project's repository can be cloned from, as a device that has it reported (ADR 0253).
PROJECT_SOURCE = 'project:'
_BRANCH = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}')
_HOST = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252}[A-Za-z0-9])?')


def clean_remote(url) -> str | None:
    """A git remote URL as the Board may carry it, or None (ADR 0253):
    ``https://`` and ``http://`` without a user name or password, query or
    fragment; ``ssh://`` and ``user@host:path`` with the user ssh logs in
    as and no password. A local path, ``file://`` or a URL without a host
    is never carried, so a record cannot make a device read its own disk."""
    from urllib.parse import urlsplit, urlunsplit
    if not isinstance(url, str) or not url.strip() or len(url) > 1000 or any(c.isspace() for c in url.strip()):
        return None
    url = url.strip()
    scheme = url.split('://', 1)[0].lower() if '://' in url else ''
    if scheme in ('https', 'http', 'ssh'):
        try:
            parts = urlsplit(url)
            host, port = parts.hostname, parts.port
        except ValueError:
            return None
        if not host or not _HOST.fullmatch(host) or not parts.path.strip('/'):
            return None
        user = parts.username if scheme == 'ssh' and parts.username and '@' not in parts.username else None
        netloc = (f'{user}@' if user else '') + host + (f':{port}' if port else '')
        return urlunsplit((scheme, netloc, parts.path, '', ''))
    scp = re.fullmatch(r'(?:([A-Za-z0-9._-]+)@)?([^:/\\@]+):(?!//)([^\\]+)', url)
    if scp and not scheme and len(scp.group(2)) > 1 and _HOST.fullmatch(scp.group(2)) \
            and not scp.group(3).startswith(('-', ':')):
        return url
    return None


def clean_branch(branch) -> str | None:
    """A branch name as the Board may carry it, or None."""
    if not isinstance(branch, str) or not _BRANCH.fullmatch(branch) or '..' in branch or branch.endswith(('.lock', '/')):
        return None
    return branch


_BASE_BRANCH = re.compile(r', (?:made from|base) (\S+) at ([0-9a-f]{7,64})\.$')


_REPOINTED_BASE = re.compile(r'^Repointed the Task base to (\S+) at ([0-9a-f]{40,64})\.$')

def checkpoint_base(history: list[dict]) -> tuple[str, str, str | None] | None:
    """The base both new and older peers derive from the same checkpoint
    history: (branch, the commit it was taken at, the Task tip later work must
    hold). Only the person's re-pointing sets that tip (``guards.repoint_base``);
    Istaryo's own, for a base branch that is gone (ADR 0495), asks none."""
    for event in reversed(history):
        if event['kind'] == 'checkpoint' and event.get('actor') == 'system':
            text = event['data'].get('text')
            tip = event['data'].get('commit')
            corrected = _REPOINTED_BASE.fullmatch(text) if isinstance(text, str) else None
            if corrected and event['data'].get('base_gone'):
                return corrected.group(1), corrected.group(2), None
            if corrected and isinstance(tip, str) and re.fullmatch(r'[0-9a-f]{40}|[0-9a-f]{64}', tip):
                return corrected.group(1), corrected.group(2), tip
    for event in history:
        if event['kind'] == 'checkpoint' and (event['session'] or '').startswith('dispatch:'):
            made = _BASE_BRANCH.search(event['data'].get('text') or '')
            if made:
                return made.group(1), made.group(2), None
    return None


def _project_base(branch) -> str | None:
    """A branch a project's new work may start from: never a Task's or
    Feature's own (``task/…``, ``feature/…``), as a paired device on an
    earlier release may still record (ADR 0268)."""
    branch = clean_branch(branch)
    from .feature_branches import is_feature_branch
    return None if not branch or branch.startswith('task/') or is_feature_branch(branch) else branch


def record_project_source(project: str, remote: str, base: str, workspace: str | None = None) -> bool:
    """Record, for paired devices that lack ``project``, the remote its
    repository is cloned from and the branch its work starts from (ADR
    0253); newest wins. False when either cannot be carried or nothing
    changed."""
    remote, base = clean_remote(remote), _project_base(base)
    if not remote or not base or not isinstance(project, str) or not project.strip() or len(project) > 256:
        return False
    value = json.dumps({'remote': remote, 'base': base})
    key = f'{PROJECT_SOURCE}{project}'
    with _writing(workspace) as conn:
        held = conn.execute('SELECT value FROM settings WHERE key = ?', (key,)).fetchone()
        if held and held['value'] == value:
            return False
        conn.execute('INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) '
                     'ON CONFLICT (key) DO UPDATE SET value = excluded.value, '
                     'updated_at = MAX(excluded.updated_at, updated_at + 0.001)', (key, value, time.time()))
    return True


def project_source(project: str, workspace: str | None = None) -> dict | None:
    """``{'remote', 'base', 'at'}``: where ``project`` is cloned from, as the
    last device that had it reported, or None."""
    with _reading(workspace) as conn:
        row = conn.execute('SELECT value, updated_at FROM settings WHERE key = ?',
                           (f'{PROJECT_SOURCE}{project}',)).fetchone() if conn else None
    if not row:
        return None
    try:
        value = json.loads(row['value'])
        remote, base = clean_remote(value.get('remote')), _project_base(value.get('base'))
    except (ValueError, AttributeError):
        return None
    return {'remote': remote, 'base': base, 'at': float(row['updated_at'])} if remote and base else None


DISPATCH_SESSION = 'dispatch:'


def _dispatched_claims(conn) -> dict[str, str]:
    """Each Dispatched session's Board session, with the Task (by uid) it
    was started for, its first claim: the Dispatcher's own claims
    (``dispatch:<run>``) and every claim that took one of them over with
    its token."""
    rows = fetch(conn, "SELECT id, task, session, data FROM events WHERE kind = 'claimed' ORDER BY hlc, id") if conn else []
    tokens, sessions = {}, {}
    for row in rows:
        data = json.loads(row['data'])
        session = row['session'] or ''
        replaced = data.get('replaces')
        if session.startswith(DISPATCH_SESSION) or (replaced in tokens and data.get('token_hash') == tokens[replaced]):
            tokens[row['id']] = data.get('token_hash')
            sessions.setdefault(session, row['task'])
    return sessions


def dispatched_sessions(workspace: str | None = None) -> set[str]:
    """The Board sessions of Dispatched sessions (ADR 0220), from the
    workspace's history: the Dispatcher's own claims (``dispatch:<run>``)
    and every claim that took one of them over with its token. A takeover
    of a Stale claim without the token is another agent's, not one."""
    with _reading(workspace) as conn:
        return set(_dispatched_claims(conn))


def _for_agent(assignees: list[str], client: str | None, device: str | None) -> bool:
    """Whether an agent of ``client`` on ``device`` may take it unasked."""
    if 'user' in assignees:
        return False
    if not assignees:
        return True
    client, device = (client or '').lower(), (device or '').lower()
    return any(a in (client, f'@{device}', f'{client}@{device}') for a in assignees if a)


def _for_platform(state: dict, platform: tuple[str, str] | None) -> bool:
    """Whether a session on ``platform`` can do it (ADR 0438); None: any can."""
    return platform is None or matches(state.get('platform'), platform)


def _takeable(view: _View, state: dict, *, ready: bool) -> bool:
    """Open to a claim: Stale, or (when ``ready``) Ready and unclaimed, and
    neither marked Blocked nor waiting on a Task that is not Done."""
    if state['blocked'] or any(view.by_uid[b]['status'] != 'done' for b in state['blockers'] if b in view.by_uid):
        return False
    _, stale = view.claim(state)
    if stale:
        return state['status'] in ('ready', 'in_progress')
    return ready and not state['holder'] and state['status'] == 'ready'


def _standalone(view: _View, state: dict) -> bool:
    """Neither a Feature (created as one, or a Task other Tasks belong to,
    ADR 0242) nor a Task of one (ADR 0219); a Task whose Feature was deleted
    stands alone again."""
    return state['uid'] not in view.features and state['feature'] not in view.by_uid


def _dispatched_feature(view: _View, state: dict) -> bool:
    """A Task of a Feature the person lets the Dispatcher work (ADR 0258)."""
    feature = view.by_uid.get(state['feature']) if state['feature'] else None
    return bool(feature and feature.get('dispatch') is True and feature['status'] != 'cancelled')


def takeable(*, projects=None, client: str | None = None, device: str | None = None,
             workspace: str | None = None, features: bool = False, check_base: bool = True,
             platform: tuple[str, str] | None = None) -> list[dict]:
    """Every Task an agent of ``client`` on ``device`` may take unasked, in
    the Board's order (highest priority, then position, then oldest):
    standalone, Ready or Stale as the workspace's autonomy allows, open to a
    claim and for that agent. ``projects`` limits it to those projects; the
    Dispatcher looks across every project with a folder on its device
    (ADR 0220). ``features``, for the Dispatcher alone, adds the Tasks of
    the Features the person lets it work (ADR 0258). The Dispatcher can
    defer the local base check to its fresh fetch at launch (ADR 0254).
    ``platform``, the (os, architecture) the agent's session runs on, leaves
    out Tasks that need another (ADR 0438); None leaves out none."""
    mode = autonomy(workspace)
    if mode == 'off':
        return []
    with _reading(workspace) as conn:
        view = _view(conn)
    kept, here = keeping(workspace), actors._device()
    found = [s for s in view.by_uid.values()
             if (projects is None or s['project'] in projects)
             and (_standalone(view, s) or (features and _dispatched_feature(view, s)))
             and _for_agent(s['assignees'], client, device) and _for_platform(s, platform)
             and _takeable(view, s, ready=mode == 'ready') and not kept_away(s, kept, here)]
    from ..dispatch.guards import leave_quiet_holder, unlanded_blockers
    memo: dict = {}  # one read asks git each question once
    # A quiet holder still running here keeps work that exists only here (ADR 0316).
    quiet = {s['uid'] for s in found if view.claim(s)[1] and view.holder_alive_here(s)}
    shown = [view.public(s) for s in sorted(found, key=_order)
             if s['uid'] not in quiet or not leave_quiet_holder(view.public(s), workspace, memo=memo)]
    if not check_base:
        return shown
    return [s for s in shown if not unlanded_blockers(s, workspace, memo=memo)]


def next_task(*, project: str, client: str | None = None, device: str | None = None,
              workspace: str | None = None, platform: tuple[str, str] | None = None) -> dict | None:
    """The Task an agent of ``client`` on ``device`` working in ``project``
    may take unasked, if any: a standalone one, highest priority, then
    position, then oldest, that a session on ``platform`` can do. A
    Feature's Tasks are taken when asked, through its frontier."""
    found = takeable(projects={project}, client=client, device=device, workspace=workspace, platform=platform)
    return found[0] if found else None


def frontier(feature: str, workspace: str | None = None, platform: tuple[str, str] | None = None) -> list[dict]:
    """A Feature's Tasks that can be taken now, in order: Ready or Stale,
    unblocked, unclaimed, not the user's, and for a session on ``platform``
    when one is named (ADR 0438). Planning skills work it when asked, so the
    workspace's autonomy does not limit it."""
    with _reading(workspace) as conn:
        uid = _uid(conn, feature)
        view = _view(conn)
    found = [s for s in view.by_uid.values()
             if s['feature'] == uid and 'user' not in s['assignees'] and _for_platform(s, platform)
             and _takeable(view, s, ready=True)]
    from ..dispatch.guards import unlanded_blockers
    shown = [view.public(s) for s in sorted(found, key=_order)]
    memo: dict = {}  # one read asks git each question once
    return [s for s in shown if not unlanded_blockers(s, workspace, memo=memo)]


def _conversation(holder: dict | None) -> str | None:
    """The source a holder's conversation is learned under, when its session
    is a client conversation: Claude Code, Cursor and Grok key it by the
    first eight characters of its id, the other clients by the whole id. A
    Dispatched OpenCode session is named after the run's conversation."""
    conversation = sessions.conversation_id((holder or {}).get('session'))
    if not conversation:
        return None
    client = (holder.get('client') or '').lower()
    if client.startswith('opencode'):
        from ..opencode_sessions import dispatched_id
        return f'conversation/{dispatched_id(conversation)}'
    short = client.startswith(('claude', 'cursor', 'grok'))
    return f'conversation/{conversation[:8] if short else conversation}'


def handoff(task: str, workspace: str | None = None) -> dict:
    """What the next agent starts from: the Task, who held it, its
    checkpoints, where the work is, and the previous holder's conversation.

    The latest non-landing checkpoint supplies the progress note. Branch and
    commit come from the newest non-landing checkpoint that recorded either,
    so a later branchless checkpoint (a read-only Dispatched start) does not
    hide earlier Git work (ADR 0223)."""
    with _reading(workspace) as conn:
        uid = _uid(conn, task)
        view = _view(conn)
        events = _events(conn, uid)
    shown = view.public(view.by_uid[uid])
    checkpoints = [{**e['data'], 'by': _who(e), 'at': e['recorded_at']} for e in events if e['kind'] == 'checkpoint']
    last = next((checkpoint for checkpoint in reversed(checkpoints) if not checkpoint.get('landing')), None)
    # Same event for both fields: a newer branch-only or commit-only record
    # replaces an older pair, and a checkpoint with neither is skipped.
    located = next((checkpoint for checkpoint in reversed(checkpoints)
                    if not checkpoint.get('landing')
                    and (checkpoint.get('branch') or checkpoint.get('commit'))), None)
    files = []
    for checkpoint in reversed(checkpoints):
        files.extend(f for f in checkpoint.get('files', []) if f not in files)
    previous = shown['holder'] or shown.get('previous_holder')
    missing = {'commit_missing_device': located['by'].get('device')} if located and located.get('commit_missing') else {}
    return {'task': shown, 'previous_holder': previous, 'last_checkpoint': last, 'checkpoints': checkpoints[-10:],
            'branch': (located or {}).get('branch'), 'commit': (located or {}).get('commit'), 'files': files[:100],
            'conversation': _conversation(previous), **missing}
