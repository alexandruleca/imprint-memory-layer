"""Whether a Done Task's work has landed, and why not (ADR 0288).

A computed, per-device cache: never Board events. Each device refreshes the
projects it has a folder for at most every few minutes. Without a checkout,
it can show a synced answer or Land's verified open pull-request note.
Needs you lists every not-landed Done Task under Waiting to land; entries
older than a day escalate onto the orb and tray count.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache

from . import config, tasks
from .wsl_paths import linux_to_windows
from .dispatch import deploy, feature_work, folders, guards, git, pr_landing, prs, store
from .tasks import actors
from .tasks.store import _reading, _writing

# How long a fresh answer is kept before git is asked again.
TTL_SEC = 180
# After this age a not-landed Done Task counts on the orb and tray.
ESCALATE_AFTER = 24 * 3600

LANDED = 'landed'
ON_FEATURE = 'on_feature_branch'
CANCELLED_FEATURE = 'cancelled_feature'
_FEATURE_HOLDS = (ON_FEATURE, CANCELLED_FEATURE)
WAITING_DEPLOY = 'waiting_for_deploy'
WAITING_MERGE = 'waiting_for_your_merge'
CONFLICTS = 'conflicts_with_the_base'
STACKED = 'stacked'
NOT_PUSHED = 'not_pushed'
MISSING_CHECKPOINT = 'missing_checkpoint_commit'
BASE_CI_RED = 'base_ci_red'
NO_FOLDER = 'no_folder_or_remote'
UNKNOWN = 'unknown_here'

REASON_LABELS = {
    ON_FEATURE: 'on the Feature branch',
    CANCELLED_FEATURE: 'Feature cancelled',
    WAITING_DEPLOY: 'waiting for Land',
    WAITING_MERGE: 'waiting for your merge',
    CONFLICTS: 'conflicts with the base',
    STACKED: 'stacked on another Task\'s branch',
    NOT_PUSHED: 'not pushed',
    MISSING_CHECKPOINT: 'checkpoint commit missing here',
    BASE_CI_RED: 'base CI red',
    NO_FOLDER: 'no folder or remote',
    UNKNOWN: 'unknown here',
}

ACTIONS = {
    WAITING_DEPLOY: 'Land will merge it when it next runs.',
    WAITING_MERGE: 'Merge it yourself into its base.',
    CONFLICTS: 'Merge the base into the Task branch, resolve the conflicts, and move it to Review again.',
    STACKED: 'Rebase the Task branch onto its base so it carries only this Task\'s commits.',
    NOT_PUSHED: 'Push the Task branch so others and Land can see it.',
    BASE_CI_RED: 'Wait for the base\'s CI to go green, then Land can merge.',
    NO_FOLDER: 'Open the project on a device that has its folder, or give the base an upstream.',
    UNKNOWN: 'Another device that has this project\'s folder will say whether it has landed.',
}

# What an answer this device cannot give says instead (ADR 0306).
WORK_NOT_HERE = ("This device's copy of the repository does not have the Task's commits; "
                 'a device that has them says whether they landed.')
STALE_COPY = "This device last fetched {base} over a day ago; it says whether the Task landed once it fetches again."
# A device answers "not landed" only from a copy of the base fetched this recently, and
# shows another device's "not landed" only when that device's copy was (ADR 0306).
FRESH_FOR = 24 * 3600
# The background refresh fetches a project's base when this device's copy is older.
FETCH_AFTER = 3600
_fetch_tried: dict[tuple[str, str, str], float] = {}  # (folder, remote, base) -> when last fetched

SETTING = 'landing:'
_LINK = re.compile(r'https?://[^\s)>\]]+')
_GITHUB_PULL_LINK = re.compile(r'https://github\.com/(?P<repo>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(?P<pr>[0-9]+)')
_OPEN_PR_NOTE = re.compile(r'Imprint (?:opened|updated) pull request #([0-9]+) for this Task into ')
# workspace -> {'at': when computed, 'by_id': {task_id: answer}, 'deploy_on': bool,
#               'inputs': {task_id: what its answer was computed from}}
_cache: dict[str, dict] = {}
_lock = threading.Lock()
_refreshing: set[str] = set()  # workspaces a background refresh is computing

# Seconds of git one read may spend computing answers it has none for. Through
# WSL each git call takes about a quarter of a second, and one Task takes about
# a dozen; whatever a read leaves goes on in the background.
READ_BUDGET = 1.0
# Set by a read that shows landing but must not wait on git for it (the Dispatcher's status,
# T-r2w21): it serves the answers it has and leaves the rest to the background refresh.
_cached_only: ContextVar[bool] = ContextVar('landing_cached_only', default=False)


@contextmanager
def cached_only():
    """Within this block, landing asks git nothing on the reading thread."""
    token = _cached_only.set(True)
    try:
        yield
    finally:
        _cached_only.reset(token)


def reset() -> None:
    """Forget cached answers (tests)."""
    with _lock:
        _cache.clear()
    _conflicting.clear()
    _fetch_tried.clear()
    _branch_origin.cache_clear()
    guards._ancestry.clear()  # noqa: SLF001


def label(reason: str | None) -> str:
    """Human form of a reason, or 'landed'."""
    if not reason:
        return LANDED
    return REASON_LABELS.get(reason, reason.replace('_', ' '))


def shown(answer: dict | None) -> str:
    """Board / get text: ``landed`` or ``not landed: <reason>``."""
    if not answer:
        return ''
    if answer.get('landed'):
        return LANDED
    if answer.get('reason') == ON_FEATURE:
        return label(ON_FEATURE)
    return f"not landed: {label(answer.get('reason'))}"


def _answer(*, landed: bool, reason: str | None = None, action: str | None = None,
            links: list | None = None, since: float | None = None, device: str | None = None,
            computed_at: float | None = None, unknown: bool = False) -> dict:
    now = computed_at if computed_at is not None else time.time()
    age = max(0.0, now - since) if since else 0.0
    return {
        'landed': bool(landed),
        'reason': None if landed else reason,
        'action': None if landed else (action or (ACTIONS.get(reason or '') if reason else None)),
        'links': list(links or []) if not landed else [],
        'since': since,
        'age': age,
        'escalated': not landed and reason not in _FEATURE_HOLDS and age >= ESCALATE_AFTER,
        'unknown': bool(unknown),
        'device': device or actors._device() or tasks.device_name(),  # noqa: SLF001
        'computed_at': now,
        'label': shown({'landed': landed, 'reason': reason}),
    }


def _setting_key(task_id: str) -> str:
    return f'{SETTING}{task_id}'


def _read_setting(task_id: str, workspace: str) -> dict | None:
    """A peer's (or this device's) last synced answer for ``task_id``."""
    with _reading(workspace) as conn:
        if conn is None:
            return None
        row = conn.execute('SELECT value, updated_at FROM settings WHERE key = ?',
                           (_setting_key(task_id),)).fetchone()
    if not row:
        return None
    try:
        value = json.loads(row['value'])
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    return _setting_answer({**value, 'computed_at': float(row['updated_at'])})


def _setting_answer(value: dict) -> dict:
    # Synced settings serve display only here. Their guard fields are local Git evidence.
    return {**_answer(
        landed=bool(value.get('landed')),
        reason=value.get('reason'),
        action=value.get('action'),
        links=value.get('links') or [],
        since=value.get('since'),
        device=value.get('device'),
        computed_at=value['computed_at'],
        unknown=bool(value.get('unknown')),
    ), 'inputs': value.get('inputs'), 'fetched': value.get('fetched')}


def _trusted(row: dict | None, state: dict) -> bool:
    """Whether a synced answer may stand for a device that cannot answer
    itself (ADR 0306): one about the Task's current work, landed, or not
    landed by a device whose copy of the base was fetched within
    ``FRESH_FOR`` of answering; never "unknown here", and never an answer
    that does not say when its device fetched (a release before ADR 0306,
    or a clone never fetched)."""
    if not row or row.get('unknown'):
        return False
    if row.get('inputs') is not None and row['inputs'] != _inputs(state):
        return False
    if row.get('landed'):
        return True
    fetched = row.get('fetched')
    return isinstance(fetched, (int, float)) and float(row.get('computed_at') or 0) - fetched < FRESH_FOR


def _write_setting(task_id: str, answer: dict, workspace: str, *, inputs: str | None = None) -> None:
    """Persist so paired devices without the folder can show the answer, and
    this device keeps a landed answer for the same ``inputs`` after a restart."""
    payload = {
        'landed': answer['landed'],
        'reason': answer.get('reason'),
        'action': answer.get('action'),
        'links': answer.get('links') or [],
        'since': answer.get('since'),
        'device': answer.get('device'),
        'unknown': answer.get('unknown'),
    }
    if inputs is not None:
        payload['inputs'] = inputs
    if answer.get('into_project'):
        payload['into_project'] = True
    if answer.get('target'):
        payload['target'] = answer['target']
    if answer.get('as_guard'):
        payload['as_guard'] = True
    for key in ('fetched', 'tip'):
        if answer.get(key):
            payload[key] = answer[key]
    value = json.dumps(payload, separators=(',', ':'))
    at = float(answer.get('computed_at') or time.time())
    with _writing(workspace) as conn:
        conn.execute(
            'INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) '
            'ON CONFLICT (key) DO UPDATE SET value = excluded.value, '
            'updated_at = MAX(excluded.updated_at, updated_at + 0.001)',
            (_setting_key(task_id), value, at),
        )


def setting_ok(key: str, value) -> bool:
    """Whether a synced setting is a landing answer this device takes."""
    if not key.startswith(SETTING) or len(key) > len(SETTING) + 32:
        return False
    if not isinstance(value, str) or len(value) > 4096:
        return False
    try:
        parsed = json.loads(value)
    except ValueError:
        return False
    return isinstance(parsed, dict) and isinstance(parsed.get('landed'), bool)


def _links_from_text(text: str) -> list[dict]:
    found = []
    for url in dict.fromkeys(_LINK.findall(text or '')):
        found.append({'label': 'Pull request' if '/pull/' in url else 'Compare and merge', 'url': url})
        if len(found) >= 3:
            break
    return found


def pull_request_links(answer: dict, *, repo: str | None = None) -> list[dict]:
    """The GitHub pull request links in a landing answer, including a synced one."""
    links = answer.get('links')
    if not isinstance(links, list):
        return []
    return [{'label': 'Pull request', 'url': link['url']} for link in links
            if isinstance(link, dict) and isinstance(link.get('url'), str)
            and (match := _GITHUB_PULL_LINK.fullmatch(link['url']))
            and (repo is None or match['repo'].lower() == repo.lower())]


def _merge_links(folder: dict, remote: str | None, base: str, branch: str | None) -> list[dict]:
    url = ''
    if remote:
        code, out, _ = git.result(folder['path'], 'remote', 'get-url', remote)
        url = out.strip() if code == 0 else ''
    pr = prs.pull_request(url, branch) if url and branch else None
    link = (pr or {}).get('url') or (prs.compare_url(url, base, branch) if url and branch else None)
    if not link:
        return []
    return [{'label': 'Pull request' if '/pull/' in link else 'Compare and merge', 'url': link}]


def _refusal_note(state: dict) -> dict | None:
    """The latest Deploy / Shepherd refusal note on a Done Task, or Deploy's
    note about the Task's pull request (ADR 0290), if any, with no later
    Deployed note (ADR 0270 / 0274)."""
    refusals = (deploy.DEFAULT_REFUSED, deploy.PR_ONLY_REFUSED, deploy.NO_REMOTE, deploy.NOT_HERE,
                deploy.TASK_BASE, deploy.BASE_GONE, deploy.FAILED)
    prefixes = ("Imprint's pull request #", f'The approved pull request {pr_landing.CONFLICTS}',
                pr_landing.UNNAMED, *(f'The Dispatcher on this device {marker}' for marker in refusals))
    note = None
    for comment in state.get('comments') or []:
        if (comment.get('by') or {}).get('kind') != 'system':
            continue
        text = comment.get('text') or ''
        if _OPEN_PR_NOTE.match(text) or text.startswith(prefixes):
            note = comment
        elif text.startswith('Deployed '):
            note = None
    return note


def _pull_request_answer(note: dict, state: dict, workspace: str, *, local_remote: str) -> dict:
    """Land's answer for a closed pull request, conflict or unnamed stacked work (ADR 0290)."""
    text = note['text']
    if pr_landing.CONFLICTS in text:
        reason = CONFLICTS
    elif pr_landing.UNNAMED in text:
        reason = STACKED
    else:
        reason = WAITING_MERGE  # Land's pull request was closed without merging
        action, _, url = text.rpartition(' ')
        if _GITHUB_PULL_LINK.fullmatch(url):
            links = _project_pr_link(url, state, workspace, local_remote=local_remote)
            return _answer(landed=False, reason=reason, since=note.get('at') or _since(state),
                           action=action, links=links)
    return _answer(landed=False, reason=reason, since=note.get('at') or _since(state), action=text)


def _open_pr_answer(note: dict, state: dict, workspace: str, *, local_remote: str = '') -> dict | None:
    """Use Land's open-note format and the project's verified repository."""
    text = note['text']
    opened = _OPEN_PR_NOTE.match(text)
    if not opened:
        return None
    _, marker, url = text.rpartition(f' {pr_landing.WAITS}: ')
    link = _GITHUB_PULL_LINK.fullmatch(url) if marker else None
    if not link or link['pr'] != opened[1]:
        return None
    links = _project_pr_link(url, state, workspace, local_remote=local_remote)
    if not links:
        return None
    return {**_answer(landed=False, reason=WAITING_MERGE, since=note.get('at') or _since(state),
                      links=links), 'from_pr_note': True}


def _project_pr_link(url: str, state: dict, workspace: str, *, local_remote: str = '') -> list[dict]:
    repo = prs.github_repo(local_remote) if local_remote else None
    if not repo:
        project = tasks.project_source(state.get('project') or '', workspace=workspace)
        repo = prs.github_repo(project['remote']) if project else None
    return pull_request_links({'links': [{'url': url}]}, repo=repo or '')


def _portable_answer(state: dict, peer: dict | None, workspace: str) -> dict | None:
    """Use a trusted landing result or Land's latest open PR note without git."""
    trusted = peer if _trusted(peer, state) else None
    if trusted and trusted['landed']:
        return {**trusted, 'label': shown(trusted)}
    note = _refusal_note(state)
    if note and (opened := _open_pr_answer(note, state, workspace)):
        return opened
    return {**trusted, 'label': shown(trusted)} if trusted else None


def _deploy_may_push(folder: dict, base: str, workspace: str) -> bool:
    """Whether this device's Deploy role is on and may push to ``base``."""
    if 'land' not in store.roles(workspace) or store.pr_only(workspace):
        return False
    remote = guards.remote_of(folder, base)
    if not remote:
        return False
    default = git.default_branch(folder['path'], remote, network=False)
    return deploy._allowed(base, default)  # noqa: SLF001 — same rule Deploy uses


# Whether merging a work commit into a base commit conflicts, by (folder, base,
# work): a fact about two commits, kept for the process (ADR 0303).
_conflicting: dict[tuple[str, str, str], bool] = {}


def _conflicts(path: str, base: str, work: str, *, once: bool = False) -> bool:
    """Whether merging ``work`` into ``base`` without favouring either side
    conflicts. ``once`` (a Board read that already asked about ``work``):
    the kept answer, else ``guards.Deferred`` (ADR 0303)."""
    key = (path, base, work)
    if key in _conflicting:
        return _conflicting[key]
    if once:
        raise guards.Deferred(f'whether {work[:12]} conflicts with {base[:12]}')
    found = git.result(path, 'merge-tree', '--write-tree', base, work)[0] != 0  # conflicts, or git could not merge
    if guards.is_oid(base):
        if len(_conflicting) >= guards.LANDING_KEPT:
            _conflicting.clear()
        _conflicting[key] = found
    return found


def _not_pushed(path: str, commit: str | None, branch: str | None, last: dict, *, once: bool = False) -> bool:
    if last.get('pushed') is False:
        return True
    if last.get('pushed') is True:
        return False
    if not commit or not branch:
        return False
    # Any remote-tracking tip of this branch that holds the commit counts as pushed.
    code, out, _ = git.result(path, 'for-each-ref', '--format=%(objectname)',
                              f'refs/remotes/*/{branch}')
    if code != 0 or not out:
        # No remote-tracking ref for the branch: treat as not pushed when remotes exist.
        remotes = git.result(path, 'remote')[1]
        return bool(remotes.strip())
    tips = [tip for tip in out.splitlines() if tip]
    if commit in tips:
        return False  # the pushed tip is the work itself
    for tip in tips:
        held = guards.known_history(path, commit, tip)
        if held is None:
            if once:  # a Board read asked its one question about ``commit`` already (ADR 0303)
                raise guards.Deferred(f'whether {commit[:12]} was pushed')
            held = bool(guards.in_history(path, commit, tip))
        if held:
            return False
    return True


def _stacked(last: dict, recorded: str | None) -> list[str]:
    """Tasks this branch still carries: Landing 4's checkpoint flags, else a
    recorded base that is itself a Task branch (ADR 0268)."""
    stacked = [t for t in (last.get('stacked_on') or []) if isinstance(t, str)]
    if stacked:
        return stacked
    if guards.is_task_branch(recorded):
        short = recorded[len(guards.TASK_BRANCH):].split('-', 1)[0]
        return [f'T-{short}' if short and not short.startswith('T-') else recorded]
    return []


def _since(state: dict) -> float:
    """When the Task reached Done (or last moved), for age and escalation."""
    return float(state.get('status_at') or state.get('ended_at') or state.get('updated_at') or state.get('created_at') or 0)


def _compute_one(state: dict, workspace: str, *, memo: dict) -> dict:
    """Compute landing for one Done Task. ``memo`` shares folder/base lookups.
    ``into_project``: whether the answer is about the project's own base (the
    Task recorded no base, or another Task's branch), so a Blocker check of a
    Task on that base can take it as its own (ADR 0302). ``as_guard``: whether
    it compared the work with the ref that check reads for that base, the
    branch its ``branch.<base>.merge`` names (ADR 0303)."""
    where: dict = {}
    answer = _landing_of(state, workspace, memo, where)
    return {**answer, 'into_project': bool(where.get('into_project')), 'target': where.get('target'),
            'as_guard': bool(where.get('as_guard')) and not answer.get('from_pr_note'),
            'fetched': where.get('fetched'), 'tip': where.get('tip'), 'has_checkout': bool(where.get('has_checkout'))}


@lru_cache(maxsize=5000)
def _branch_origin(task_id: str, workspace: str, checkpoint_count: int) -> tuple[str | None, str | None]:
    """Read both origin values together.

    The checkpoint count changes when an older checkpoint arrives through
    sync as well as when a Task receives a new checkpoint.
    """
    return guards.branch_origin(task_id, workspace) or (None, None)


def _fetch_head_place(folder: dict, git_dir: str) -> str:
    if folder.get('distro'):
        return linux_to_windows(posixpath.join(git_dir, 'FETCH_HEAD'), folder['distro'])
    return os.path.join(git_dir, 'FETCH_HEAD')


def _remote_ref_log_place(folder: dict, git_dir: str, remote: str, into: str) -> str:
    name = f'logs/refs/remotes/{remote}/{into}'
    if folder.get('distro'):
        return linux_to_windows(posixpath.join(git_dir, name), folder['distro'])
    return os.path.join(git_dir, *name.split('/'))


def _fetch_head_names(folder: dict, git_dir: str, into: str) -> bool:
    """Whether ``FETCH_HEAD`` records a fetch of branch ``into`` (ADR 0319)."""
    try:
        with open(_fetch_head_place(folder, git_dir), encoding='utf-8', errors='replace') as handle:
            needle = f"branch '{into}' of "
            return any(needle in line for line in handle)
    except OSError:
        return False


def _fetched_at(folder: dict, remote: str, into: str, memo: dict) -> float | None:
    """When this device's copy of ``<remote>/<into>`` last came from the
    remote: the newer of that ref's log (a clone, a fetch that moved it, a
    push) and ``FETCH_HEAD`` when that file names this branch (including a
    no-op fetch of it); None when neither is there. A fetch of another
    branch that only rewrites ``FETCH_HEAD`` does not count (ADRs 0306, 0319).
    Read from the files, once per read."""
    def find() -> float | None:
        git_dir = folder.get('git_dir')
        if not git_dir:
            code, out, _ = git.result(folder['path'], 'rev-parse', '--path-format=absolute', '--git-common-dir')
            git_dir = out if code == 0 and out else None
        if not git_dir:
            return None
        found = []
        try:
            found.append(os.stat(_remote_ref_log_place(folder, git_dir, remote, into)).st_mtime)
        except (OSError, ValueError):
            pass
        try:
            if _fetch_head_names(folder, git_dir, into):
                found.append(os.stat(_fetch_head_place(folder, git_dir)).st_mtime)
        except (OSError, ValueError):
            pass
        return max(found) if found else None
    return guards._once(memo, ('fetched', folder['path'], remote, into), find)  # noqa: SLF001


# Set while a read computes answers within its budget (ADR 0302).
_one_question: ContextVar[bool] = ContextVar('landing_one_question', default=False)
# A read's ``memo`` key: the commits of Done Blockers the same read checks
# (Needs you), each with the open Tasks whose Blocker check asks about it.
# Landing asks git one question about each, whether it is in a base commit the
# Blocker check compares it with, which the check shares, and leaves an answer
# that needs another, or another base commit, to the background (ADR 0303).
BLOCKER_COMMITS = 'blocker_commits'


def _checked_elsewhere(blocked: list[dict], workspace: str, memo: dict, path: str, tip: str) -> bool:
    """Whether the read's Blocker checks of ``blocked`` ask git about a
    commit only at base commits other than ``tip``: landing asking at ``tip``
    too would name the commit twice (ADR 0303)."""
    asked = [found for state in blocked if (found := guards.blocker_tips(state, workspace, memo)) is not None]
    return bool(asked) and not any(where == path and tip in tips for where, tips in asked)


def _compared_ref(listing: dict | None, into: str, remote: str | None) -> str | None:
    """The ref ``_landing_of`` takes the base's commit from: ``<remote>/<into>``
    when it is here, else the local ``into``; None when neither is."""
    if listing is None:
        return None
    if remote and f'refs/remotes/{remote}/{into}' in listing['remotes']:
        return f'refs/remotes/{remote}/{into}'
    return f'refs/heads/{into}' if into in listing['heads'] else None


def _as_guard(listing: dict | None, into: str, remote: str | None) -> bool:
    """Whether landing compares a Task's work with the same ref the Blocker
    check reads for ``into`` (``git.upstream_ref``): false when ``into``
    tracks a differently named upstream, or none while the folder's branch
    does, so that check takes no answer it would not give (ADR 0303)."""
    ref = _compared_ref(listing, into, remote)
    return ref is not None and ref == git.upstream_ref(listing, into)


def _on_feature(state: dict) -> dict:
    entry = state['feature_branch']
    if entry.get('cancelled') and entry.get('landing') != 'landed':
        return _answer(landed=False, reason=CANCELLED_FEATURE, since=_since(state),
                       action=f"The Feature was cancelled. No automatic landing from {entry['branch']}.")
    return _answer(landed=entry.get('landing') == 'landed', reason=ON_FEATURE, since=_since(state),
                   action=f"On {entry['branch']} until the Feature lands on {entry['base']}.")


def _merged_task(state: dict) -> bool:
    """Land's note for exactly this revision travels even to a device without the repository."""
    work = (state.get('last_checkpoint') or {}).get('commit')
    reviewed = (state.get('landing_commit') or {}).get('reviewed')
    return bool(work and reviewed and len(work) >= 7 and reviewed.startswith(work)
                and (feature_work.destination(state) or (state.get('feature_branch') or {}).get('cancelled')))


def _landing_of(state: dict, workspace: str, memo: dict, where: dict) -> dict:
    since = _since(state)
    if state.get('kind') == 'feature':
        return _answer(landed=True, since=since)  # a Feature follows its Tasks; no branch of its own
    last = state.get('last_checkpoint') or {}
    handoff = memo.setdefault('handoffs', {}).get(state['id'])
    if handoff is None:
        handoff = tasks.handoff(state['id'], workspace=workspace)
        memo.setdefault('handoffs', {})[state['id']] = handoff
    branch = handoff.get('branch') or last.get('branch')
    commit = handoff.get('commit') or last.get('commit')
    if not commit and not state.get('landing_commit') and (not branch or branch in guards.MAINLINES):
        # No work of its own: nothing to land, wherever its project lives (ADR 0306).
        return _answer(landed=True, since=since)
    project = state.get('project') or ''
    # Same key as guards.unlanded_blockers so a Needs-you read that also
    # checks Blockers resolves each project folder once (ADR 0288 / T-9chy8).
    folder = guards._once(memo, ('folder', project, workspace),  # noqa: SLF001
                          lambda: folders.resolve(project, workspace))
    if not folder.get('ok'):
        return (_portable_answer(state, _read_setting(state['id'], workspace), workspace)
                or _answer(landed=False, reason=UNKNOWN, since=since, unknown=True))

    where['has_checkout'] = True
    path = folder['path']
    try:
        listing = guards._listing(memo, path)  # noqa: SLF001
        recorded, made = _branch_origin(state['id'], workspace, state.get('checkpoints', 0))
        base = recorded or guards.project_base(folder, workspace, network=False, listing=listing)
    except (ValueError, git.GitError):
        return _answer(landed=False, reason=NO_FOLDER, since=since)

    into = base
    where['into_project'] = recorded is None
    if guards.is_task_branch(base):
        try:
            into = guards.project_base(folder, workspace, network=False, listing=listing)
            where['into_project'] = True
        except (ValueError, git.GitError):
            into = base
    where['target'] = _target(path, into)
    if not commit and not state.get('landing_commit') and branch == into:
        return _answer(landed=True, since=since)  # work on the base itself, named by no commit: nothing to land
    remote = guards._once(memo, ('remote', path, into),  # noqa: SLF001
                          lambda: feature_work.upstream(folder, into, workspace) if guards.is_feature_branch(into)
                          else guards.remote_of(folder, into))
    where['as_guard'] = _as_guard(listing, into, remote)
    if not remote and not guards.is_task_branch(into):
        # No upstream to land into on this device.
        return _answer(landed=False, reason=NO_FOLDER, since=since)

    tip_key = (path, into, remote)
    tip = memo.setdefault('tips', {}).get(tip_key)
    if tip is None:
        target = f'refs/remotes/{remote}/{into}' if remote else f'refs/heads/{into}'
        tip = git.tip_of(path, target) or git.tip_of(path, f'refs/heads/{into}') or into
        memo['tips'][tip_key] = tip
    where['tip'] = tip if guards.is_oid(tip) else None

    # A manual merge into dev is already integrated, even before release.
    # This proves nothing about a Blocker needed on main (ADR 0303).
    dev = guards.integration_tip(listing, into, remote, branch) if not recorded else None
    if dev and dev != tip and commit and (branch == 'dev' or state.get('landing_commit')):
        if _one_question.get() and memo.get(BLOCKER_COMMITS, {}).get(commit):
            raise guards.Deferred(f'{state["id"]}: check the integration branch in the background')
        if guards.recorded_landing(path, state, commit, dev) or (
                branch == 'dev' and guards.in_history(path, commit, dev, memo=memo)):
            where.update(target=_target(path, 'dev'), tip=dev, as_guard=False, into_project=False)
            return _answer(landed=True, since=since)

    # A Blocker the read also checks: its check asks git about the commit, at the
    # base commits it compares with. Landing asks at one of them or not at all,
    # and its answer then waits for the background (ADR 0303).
    blocked = memo.get(BLOCKER_COMMITS, {}).get(commit) if commit and _one_question.get() else None
    if blocked and _checked_elsewhere(blocked, workspace, memo, path, tip):
        raise guards.Deferred(f'{state["id"]}: its Blocker check asks about {commit[:12]} at another base commit')
    # Whether the work commit is in the base also says whether it is here: one
    # git call names it, shared with the Blocker check of the same read (ADR 0303).
    # A base branch's own tip is never taken for the work: it moves under a read.
    own_branch = None if branch in guards.MAINLINES or branch == into else branch
    work = guards.work_commit(path, commit, own_branch, remote=remote, fetch=False,
                              tip=tip if guards.is_oid(tip) else None, memo=memo)

    url = ''
    if remote:
        code, out, _ = git.result(path, 'remote', 'get-url', remote)
        url = out.strip() if code == 0 else ''

    once = blocked is not None and work == commit
    if guards.recorded_landing(path, state, commit, tip) or (
            work and guards.landing(path, state, work, tip, branch=branch, remote_url=url or None,
                                    once=once, made=made) is not None):
        if guards.is_feature_branch(into):
            if (feature_work.destination(state) or {}).get('branch') != into:
                return _answer(landed=False, reason=UNKNOWN, since=since, unknown=True)
            return _on_feature(state)
        return _answer(landed=True, since=since)

    note = _refusal_note(state)
    if note and _OPEN_PR_NOTE.match(note['text']):
        if opened := _open_pr_answer(note, state, workspace, local_remote=url):
            return opened
        note = None
    if note and any(marker in note['text'] for marker in pr_landing.LASTING):
        # Its pull request's own branch settles what the checks below ask of the Task branch (ADR 0290).
        return _pull_request_answer(note, state, workspace, local_remote=url)

    if not work:
        missing_device = handoff.get('commit_missing_device')
        if commit and missing_device and missing_device == (actors._device() or tasks.device_name()):  # noqa: SLF001
            return _answer(landed=False, reason=MISSING_CHECKPOINT, since=since,
                           action=f"Git could not find {commit[:12]} in this project's repository. "
                                  "Verify the Task branch's commit with git rev-parse HEAD and correct the checkpoint.")
        # Its commits are not in this copy: whether they were pushed or squashed away, a
        # device that has them says (ADR 0306).
        return _answer(landed=False, reason=UNKNOWN, since=since, unknown=True, action=WORK_NOT_HERE)
    if remote:
        fetched = _fetched_at(folder, remote, into, memo)
        where['fetched'] = fetched
        if fetched is None or time.time() - fetched >= FRESH_FOR:
            # Not landed in a copy of the base this old says nothing about the base now (ADR 0306).
            return _answer(landed=False, reason=UNKNOWN, since=since, unknown=True,
                           action=STALE_COPY.format(base=f'{remote}/{into}'))

    # Not landed: exactly one reason, most blocking first.
    if _not_pushed(path, work, branch, last, once=once):
        return _answer(landed=False, reason=NOT_PUSHED, since=since)

    stacked_on = _stacked(last, recorded)
    if stacked_on:
        named = ', '.join(stacked_on)
        return _answer(landed=False, reason=STACKED, since=since,
                       action=f"Stacked on {named}: rebase onto the base so only this Task's commits land.")

    try:
        if _conflicts(path, tip, work, once=once):
            return _answer(landed=False, reason=CONFLICTS, since=since)
    except git.GitError:
        pass

    # base CI red: reserved until T-8qh61 lands a check.
    links = _merge_links(folder, remote, into, branch)
    if note:
        text = note['text']
        links = _links_from_text(text) or links
        if deploy.FAILED in text or 'conflicts with' in text:
            action = 'Reviewed and ready to merge, but Istaryo ' + text.replace(
                'The Dispatcher on this device ', '', 1)
            return _answer(landed=False, reason=CONFLICTS if 'conflicts with' in text else WAITING_MERGE,
                           since=note.get('at') or since, action=action, links=links)
        action = 'Reviewed and ready to merge, but Istaryo ' + text.replace(
            'The Dispatcher on this device ', '', 1)
        return _answer(landed=False, reason=WAITING_MERGE, since=note.get('at') or since,
                       action=action, links=links)

    if _deploy_may_push(folder, into, workspace) and not guards.is_task_branch(base):
        return _answer(landed=False, reason=WAITING_DEPLOY, since=since, links=links)

    action = ACTIONS[WAITING_MERGE]
    if links:
        action = f"{action} {links[0]['label']}: {links[0]['url']}"
    return _answer(landed=False, reason=WAITING_MERGE, since=since, action=action, links=links)


def _inputs(state: dict) -> str:
    """What a Done Task's answer rests on besides git: its work and any
    recorded landing. A landed answer for the same inputs stays landed."""
    last = state.get('last_checkpoint') or {}
    inputs = [last.get('commit'), last.get('branch'), state.get('landing_commit')]
    if state.get('feature_branch'):
        inputs.append(state['feature_branch'])
    return json.dumps(inputs, sort_keys=True, default=str)


def _stored(workspace: str) -> dict[str, dict]:
    """This device's persisted answers by Task id, each with the inputs it was
    computed from, in one read of the Board's settings."""
    return _rows(workspace)[0]


def _rows(workspace: str) -> tuple[dict[str, dict], dict[str, dict]]:
    """The persisted answers by Task id, in one read of the Board's
    settings: this device's, and those another device wrote last."""
    here = actors._device() or tasks.device_name()  # noqa: SLF001
    mine: dict[str, dict] = {}
    others: dict[str, dict] = {}
    with _reading(workspace) as conn:
        if conn is None:
            return mine, others
        rows = conn.execute("SELECT key, value, updated_at FROM settings WHERE key LIKE ?", (f'{SETTING}%',)).fetchall()
    for row in rows:
        try:
            value = json.loads(row['value'])
        except (TypeError, ValueError):
            continue
        if isinstance(value, dict):
            value['computed_at'] = float(row['updated_at'])
            (mine if value.get('device') == here else others)[row['key'][len(SETTING):]] = value
    return mine, others


def _may_write(kept: dict | None, peer: dict | None, answer: dict, inputs: str) -> bool:
    """Whether this device's ``answer`` replaces the synced one: its own
    earlier answer (``kept``), another device's (``peer``) or none (ADR
    0306). "Unknown here" replaces none: a folder git could not read for a
    moment must not wipe what this device or another last knew. Another
    device's answer about the same work stands when it found the work
    landed, or when its copy of the base was fetched later than this one's,
    so two devices never take turns rewriting one answer."""
    # A note travels with the Task already and is not an observation of the base.
    if answer.get('unknown') or answer.get('from_pr_note'):
        return False
    if peer is None or peer.get('unknown') or peer.get('inputs') != inputs:
        return True
    if peer.get('landed'):
        return False
    return bool(answer.get('landed')) or (answer.get('fetched') or 0) > (peer.get('fetched') or 0)


def _target(path: str, into: str) -> str:
    """The repository and base an answer is about, as it is kept beside it."""
    return json.dumps([path, into])


def _target_now(state: dict, workspace: str, memo: dict) -> tuple[str, bool] | None:
    """Where a Done Task's work lands now, as ``_landing_of`` resolves it, and
    whether landing compares it with the ref the Blocker check reads there
    (``_as_guard``): once per project and read for the folder, its branch
    listing and the base's remote (three git calls), the Task's recorded base
    from the Board. None when it cannot say."""
    project = state.get('project') or ''
    try:
        folder = guards._once(memo, ('folder', project, workspace),  # noqa: SLF001
                              lambda: folders.resolve(project, workspace))
        if not folder.get('ok'):
            return None
        path = folder['path']
        listing = guards._listing(memo, path)  # noqa: SLF001
        recorded, _ = _branch_origin(state['id'], workspace, state.get('checkpoints', 0))
        base = recorded or guards._once(memo, ('base', path, project, workspace),  # noqa: SLF001
                                        lambda: guards.project_base(folder, workspace, network=False, listing=listing))
        into = base
        if guards.is_task_branch(base):
            into = guards.project_base(folder, workspace, network=False, listing=listing)
        remote = guards._once(memo, ('remote', path, into), lambda: guards.remote_of(folder, into))  # noqa: SLF001
        return _target(path, into), _as_guard(listing, into, remote)
    except (ValueError, git.GitError):
        return None


def _from_stored(kept: dict, state: dict, workspace: str) -> dict:
    """A landed answer this device stored, as the cache holds answers."""
    return {**_answer(landed=True, since=kept.get('since') or _since(state), device=kept.get('device')),
            'into_project': kept['into_project'] if 'into_project' in kept else _into_project(state, workspace),
            'target': kept.get('target'), 'as_guard': bool(kept.get('as_guard'))}


def _into_project(state: dict, workspace: str) -> bool:
    """Whether a Task's work goes into the project's own base: it recorded
    no base, or another Task's branch (a Board read, no git)."""
    recorded, _ = _branch_origin(state['id'], workspace, state.get('checkpoints', 0))
    return recorded is None or guards.is_task_branch(recorded)


def _compute_safely(state: dict, workspace: str, memo: dict, deadline: float | None = None) -> dict:
    try:
        return _compute_one(state, workspace, memo=memo)
    except guards.Deferred:
        raise  # a read's second question about one commit: the background answers it (ADR 0303)
    except Exception as error:  # a broken repo must not empty the Board
        if deadline is None or time.monotonic() < deadline:  # the read's time running out is no failure
            print(f'[imprint] landing could not check {state["id"]}: {error}', flush=True)
        return _answer(landed=False, reason=UNKNOWN, since=_since(state), unknown=True)


def _compute_within(state: dict, workspace: str, memo: dict, deadline: float | None) -> dict | None:
    """``state``'s answer, or None when the read's time runs out first: an
    answer git's budget cut short is not trusted and is computed later. A
    read that also checks Blockers asks git one question about a Blocker's
    commit, whether it is in the base; an answer that needs another (whether
    it was pushed, conflicts, or a squash's content) is None too, and the
    background computes it (ADR 0303)."""
    if deadline is None:
        return _compute_safely(state, workspace, memo)
    left = deadline - time.monotonic()
    if left <= 0:
        return None
    token = _one_question.set(True)
    try:
        with git.local_reads(left):
            answer = _compute_safely(state, workspace, memo, deadline)
    except guards.Deferred:
        return None
    finally:
        _one_question.reset(token)
    return answer if time.monotonic() < deadline else None


def refresh(workspace: str | None = None, *, force: bool = False,
            memo: dict | None = None) -> dict[str, dict]:
    """Landing for every Done Task of ``workspace``, by id (ADR 0288).

    A cache that covers every Done Task, computed under the current Deploy
    role within TTL_SEC, is served as it is. Otherwise a landed answer stays
    for the same work without asking git, and the rest are answered within
    READ_BUDGET: a read computes the answers it has none for (a Task new to
    Done, every one after a restart or after Deploy was switched on or off),
    serves the answers it has as they stand, and leaves the rest to one
    refresh in the background, which keeps a landed answer while its work
    and the repository and base it landed in are unchanged and computes
    every other answer (ADR 0302). ``force`` computes every answer now.

    ``memo``: optional shared answers for this read (folder, branch listing),
    so a Needs-you pass that also checks Blockers asks git each question once.
    """
    active = workspace or config.get_active_workspace()
    return _refresh(active, memo=memo, fresh_ok=not force, reuse=not force,
                    budget=None if force else (0.0 if _cached_only.get() else READ_BUDGET))


def _refresh(active: str, *, memo: dict | None, fresh_ok: bool, reuse: bool,
             budget: float | None, fetch: bool = False) -> dict[str, dict]:
    started = time.time()
    done = [s for s in tasks.listing(status='done', workspace=active) if s.get('kind') != 'feature']
    done_ids = {s['id'] for s in done}
    # A Task may stay Done while Land publishes it and while the whole Feature lands.
    # Both changes must reach warm Board reads without waiting for a Git refresh.
    shared = {s['id']: _inputs(s) for s in done if s.get('feature_branch')}
    deploy_on = 'land' in store.roles(active) and not store.pr_only(active)
    with _lock:
        held = _cache.get(active)
    # Warm cache only when it still covers every current Done Task and Deploy
    # has not flipped (a new review pass or role change must not wait for TTL).
    if (held and fresh_ok and started - held['at'] < TTL_SEC
            and held.get('deploy_on') == deploy_on
            and held.get('shared', {}) == shared and done_ids <= set(held['by_id'])):
        return {task_id: held['by_id'][task_id] for task_id in done_ids}
    previous = dict(held['by_id']) if held else {}
    before = dict(held.get('inputs') or {}) if held else {}
    old_only = held is not None and held.get('deploy_on') == deploy_on  # held answers are current but for time
    stored, peers = _rows(active)
    shared = {} if memo is None else memo
    if fetch:
        _fetch_stale(active, done, shared)
    deadline = None if budget is None else time.monotonic() + budget
    by_id: dict[str, dict] = {}
    inputs: dict[str, str | None] = {}
    later: list[str] = []
    for state in done:
        task_id, key = state['id'], _inputs(state)
        if _merged_task(state):
            by_id[task_id], inputs[task_id] = _on_feature(state), key
            continue
        known, kept = previous.get(task_id), stored.get(task_id)
        if task_id in shared and before.get(task_id) != key:
            known = None
        landed_known = reuse and bool(known) and bool(known.get('landed')) and before.get(task_id) == key
        landed_kept = reuse and bool(kept) and kept.get('landed') is True and kept.get('inputs') == key
        if budget is not None:
            # A read serves what it has as it stands, a landed answer for the same work too, and
            # leaves checking it to the background refresh: no git on a read for an answer it has.
            if landed_known or (known is not None and old_only):
                by_id[task_id], inputs[task_id] = known, before.get(task_id)
                later.append(task_id)
                continue
            if landed_kept:
                by_id[task_id], inputs[task_id] = _from_stored(kept, state, active), key
                later.append(task_id)
                continue
        elif landed_known or landed_kept:
            # The background keeps a landed answer only while its work and the repository and base
            # it landed in are what they were (ADR 0302): a project whose base changed asks again.
            target = (known if landed_known else kept).get('target')
            now = _target_now(state, active, shared) if target else None
            if now and target == now[0]:
                # Kept, with whether the Blocker check may take it as it reads the base now (ADR 0303).
                held_answer = {**(known if landed_known else _from_stored(kept, state, active)), 'as_guard': now[1]}
                by_id[task_id], inputs[task_id] = held_answer, key
                if kept is not None and bool(kept.get('as_guard')) != now[1]:
                    try:
                        _write_setting(task_id, held_answer, active, inputs=key)
                    except Exception:
                        pass
                continue
        answer = _compute_within(state, active, shared, deadline)
        if answer is None:  # no time left in this read
            stored_row = kept or peers.get(task_id)
            portable = None
            if not known or known.get('unknown'):
                portable = _portable_answer(state, _setting_answer(stored_row) if stored_row else None, active)
            if kept and not (portable or known):
                portable = _setting_answer(kept)
            by_id[task_id] = portable or known or _answer(landed=False, reason=UNKNOWN, since=_since(state), unknown=True)
            inputs[task_id] = before.get(task_id) if known else None
            later.append(task_id)
            continue
        by_id[task_id], inputs[task_id] = answer, key
        if _changed(kept, answer, key) and _may_write(kept, peers.get(task_id), answer, key):
            try:
                _write_setting(task_id, answer, active, inputs=key)
            except Exception:
                pass
    with _lock:
        current = _cache.get(active)
        if later and current and current['at'] > started:
            # A background refresh finished while this read ran: its answers are newer.
            for task_id in [t for t in later if t in current['by_id']]:
                by_id[task_id] = current['by_id'][task_id]
                inputs[task_id] = (current.get('inputs') or {}).get(task_id)
                later.remove(task_id)
        _cache[active] = {'at': time.time(), 'by_id': by_id, 'deploy_on': deploy_on, 'inputs': inputs,
                          'shared': shared}
    if later:
        _refresh_later(active)
    return by_id


def _fetch_stale(active: str, done: list[dict], memo: dict) -> None:
    """Fetch the base of each project with Done Tasks whose copy here is
    older than ``FETCH_AFTER``, at most that often each, so this device's
    answers rest on a fresh copy and a clone nothing else fetches still
    answers (ADR 0306). Only the background refresh fetches; a failure is
    said once a try and the answers that need a fresh copy stay unknown."""
    for project in sorted({state.get('project') or '' for state in done}):
        try:
            folder = guards._once(memo, ('folder', project, active),  # noqa: SLF001
                                  lambda: folders.resolve(project, active))
            if not folder.get('ok'):
                continue
            path = folder['path']
            into = guards.project_base(folder, active, network=False, listing=guards._listing(memo, path))  # noqa: SLF001
            remote = guards._once(memo, ('remote', path, into), lambda: guards.remote_of(folder, into))  # noqa: SLF001
        except (ValueError, git.GitError):
            continue
        key = (path, remote or '', into)
        now = time.time()
        if not remote or now - _fetch_tried.get(key, 0.0) < FETCH_AFTER:
            continue
        fetched = _fetched_at(folder, remote, into, {})
        if fetched is not None and now - fetched < FETCH_AFTER:
            continue
        _fetch_tried[key] = now
        try:
            git.fetch_branch(path, remote, into)
        except git.GitError as error:
            print(f'[imprint] landing could not fetch {remote}/{into} in {path}: {error}', flush=True)
        memo.pop(('branches', path), None)  # the read's listing of its branches is older than the fetch


def _changed(kept: dict | None, answer: dict, inputs: str) -> bool:
    """Whether ``answer`` differs from this device's persisted one, so
    unchanged answers are not written (and synced) again every refresh."""
    if kept is None:
        return True
    shown = ('landed', 'reason', 'action', 'since', 'unknown')
    return (any(kept.get(k) != answer.get(k) for k in shown) or (kept.get('links') or []) != (answer.get('links') or [])
            or kept.get('inputs') != inputs or bool(kept.get('into_project')) != bool(answer.get('into_project'))
            or kept.get('target') != answer.get('target') or bool(kept.get('as_guard')) != bool(answer.get('as_guard')))


def _refresh_later(active: str) -> None:
    """Compute, in one background thread per workspace, the answers a read
    left, without a time budget: a landed answer is kept while its target is unchanged, the rest
    are computed (ADR 0302)."""
    with _lock:
        if active in _refreshing:
            return
        _refreshing.add(active)

    def run() -> None:
        try:
            _refresh(active, memo=None, fresh_ok=False, reuse=True, budget=None, fetch=True)
        except Exception as error:  # noqa: BLE001 - reads keep the answers they have
            print(f'[imprint] landing could not refresh {active}: {error}', flush=True)
        finally:
            with _lock:
                _refreshing.discard(active)

    threading.Thread(target=run, name=f'landing-{active}', daemon=True).start()


# Reasons an answer reaches only after asking whether the work is in its base: a
# Blocker check of the same base would find it missing too. "No folder or remote"
# and "unknown here" are not among them: the Blocker check reads local refs.
NOT_IN_BASE = frozenset({WAITING_DEPLOY, WAITING_MERGE, CONFLICTS, STACKED, NOT_PUSHED})


def settled(by_id: dict[str, dict]) -> dict[str, bool]:
    """Done Tasks this device answered about the project's own base, by id,
    with whether their work landed there: what a Blocker check of a Task on
    that base takes without asking git (ADR 0302). A not-landed answer counts
    only when its reason shows the work missing from that base, and any
    answer only when it compared the work with the ref that check reads
    (``as_guard``): a base tracking a differently named upstream is asked of
    git (ADR 0303)."""
    here = actors._device() or tasks.device_name()  # noqa: SLF001
    return {task_id: bool(answer.get('landed')) for task_id, answer in by_id.items()
            if answer.get('into_project') and answer.get('as_guard') and not answer.get('unknown')
            and answer.get('device') == here and (answer.get('landed') or answer.get('reason') in NOT_IN_BASE)}


def _served(answer: dict) -> dict:
    """Age and escalated at serve time so the 24h boundary does not wait for TTL."""
    out = dict(answer)
    since = out.get('since')
    age = max(0.0, time.time() - since) if since else 0.0
    out['age'] = age
    out['escalated'] = not out.get('landed') and out.get('reason') not in _FEATURE_HOLDS and age >= ESCALATE_AFTER
    return out


def of(state: dict, workspace: str | None = None, *, refresh_cache: bool = False) -> dict | None:
    """Landing for one Task: None when it is not Done. Uses the cache; pass
    ``refresh_cache`` to recompute first."""
    if state.get('status') != 'done' or state.get('kind') == 'feature':
        return None
    active = workspace or config.get_active_workspace()
    by_id = refresh(active, force=refresh_cache)
    found = by_id.get(state['id'])
    if found is not None:
        return _served(found)
    # Done after the last refresh, or a peer-only answer.
    if portable := _portable_answer(state, _read_setting(state['id'], active), active):
        return _served(portable)
    return _answer(landed=False, reason=UNKNOWN, since=_since(state), unknown=True)


def attach(states: list[dict], workspace: str | None = None) -> list[dict]:
    """Add a ``landing`` field to Done Tasks from the cache (no git on a warm
    cache), so the Board stays fast.

    Goes through ``refresh`` so Done-set growth and Deploy-role flips invalidate
    immediately; a warm cache that still covers every Done Task early-returns.
    """
    active = workspace or config.get_active_workspace()
    by_id = refresh(active)
    for state in states:
        if state.get('status') == 'done' and state.get('kind') != 'feature':
            answer = by_id.get(state['id'])
            if answer is None:
                answer = _portable_answer(state, _read_setting(state['id'], active), active)
            if answer:
                answer = _served(answer)
                state['landing'] = {
                    'landed': answer['landed'],
                    'reason': answer.get('reason'),
                    'label': answer.get('label') or shown(answer),
                    'action': answer.get('action'),
                    'links': answer.get('links') or [],
                    'since': answer.get('since'),
                    'escalated': answer.get('escalated'),
                    'unknown': answer.get('unknown'),
                }
    return states


def _short_reason(text: str, limit: int = 240) -> str:
    text = ' '.join((text or '').split())
    return text if len(text) <= limit else text[:limit - 1] + '…'


def waits(answer: dict | None) -> bool:
    """Whether an answer says a Task's work waits to land: a known "not
    landed". An answer this device could not settle (``unknown_here``: no
    folder of the project here and no paired device's answer, or a read's time
    ran out) says nothing about the work, so it neither pauses Work nor lists
    the Task as waiting (T-99bj7)."""
    return (bool(answer) and not answer.get('landed') and not answer.get('unknown')
            and answer.get('reason') not in _FEATURE_HOLDS)


def rows(workspace: str, *, memo: dict | None = None) -> list[dict]:
    """Needs-you rows for not-landed Done Tasks (kind ``landing``). Escalated
    ones (>24 h) sort first; the orb counts only those.

    ``memo``: optional shared git answers with the rest of the Needs-you read.
    """
    by_id = refresh(workspace, memo=memo)
    found = []
    for state in tasks.listing(status='done', workspace=workspace):
        if state.get('kind') == 'feature':
            continue
        answer = by_id.get(state['id'])
        if not waits(answer):
            continue
        answer = _served(answer)
        reason = answer.get('reason') or UNKNOWN
        text = f"Waiting to land: {label(reason)}. {answer.get('action') or ACTIONS.get(reason, '')}".strip()
        since = answer.get('since') or _since(state)
        # Version by reason so a dismissal returns when the reason changes.
        key = f"landing:{state['id']}:{reason}:{since:.3f}"
        row = {
            'kind': 'landing', 'id': key, 'task': state['id'], 'title': state['title'],
            'reason': _short_reason(text), 'since': since, 'workspace': workspace,
            'project': state.get('project'), 'links': list(answer.get('links') or []),
            'escalated': bool(answer.get('escalated')), 'landing': answer,
        }
        found.append(row)
    # Escalated first, then newest among each group.
    found.sort(key=lambda r: (0 if r.get('escalated') else 1, -(r['since'] or 0)))
    return found


def unlanded_limit() -> int:
    """``dispatch.unlanded_limit``: how many not-landed Done Tasks per project
    pause new Work, or 0 when the gate is off (ADR 0289)."""
    from .dispatch import guards
    return max(0, guards.limit('dispatch.unlanded_limit'))


def unlanded_counts(workspace: str | None = None) -> dict[str, dict]:
    """Per-project count of Done Tasks that have not landed, with the oldest
    wait. Values are ``{count, since}`` keyed by project name."""
    active = workspace or config.get_active_workspace()
    by_id = refresh(active)
    found: dict[str, dict] = {}
    done = tasks.listing(status='done', workspace=active)
    finished = {s['id'] for s in done if s.get('kind') == 'feature'}
    counted = set()
    for state in done:
        answer = by_id.get(state['id'])
        project = state.get('project') or ''
        if (answer or {}).get('reason') == ON_FEATURE:
            key = state['feature'], project
            if state['feature'] not in finished or key in counted:
                continue  # open Features still need Work to finish their remaining Tasks
            counted.add(key)
        elif not waits(answer):
            continue
        since = answer.get('since') or _since(state) or 0.0
        held = found.get(project)
        if held is None:
            found[project] = {'count': 1, 'since': since}
        else:
            held['count'] += 1
            if since and (not held['since'] or since < held['since']):
                held['since'] = since
    return found


def paused(workspace: str | None = None) -> list[dict]:
    """Projects where Work starts no new Ready Task because too many reviewed
    Tasks wait to land: ``[{project, count, since, message}]`` (ADR 0289)."""
    limit = unlanded_limit()
    if limit <= 0:
        return []
    found = []
    for project, held in sorted(unlanded_counts(workspace).items()):
        count = held['count']
        if count < limit:
            continue
        found.append({
            'project': project,
            'count': count,
            'since': held.get('since'),
            'message': f'Work paused in {project}: {count} reviewed Tasks wait to land',
        })
    return found


def is_landing_rework(task: str | dict, workspace: str | None = None) -> bool:
    """Whether a Ready Task was previously Done (sent back for conflicts or
    other landing fixes), so Work may still start it while its project is
    gated (ADR 0289)."""
    task_id = task if isinstance(task, str) else task['id']
    active = workspace or config.get_active_workspace()
    return any(event['kind'] == 'moved' and event['data'].get('status') == 'done'
               for event in tasks.history(task_id, workspace=active))


def work_gated(state: dict, workspace: str | None = None,
               paused_projects: dict[str, dict] | None = None) -> bool:
    """Whether Work must not start this Ready Task because its project is
    over ``dispatch.unlanded_limit``. Stale takeovers and landing rework are
    never gated; Reviews, Deploy, Shepherd and Refine never call this."""
    if state.get('stale') or state.get('status') != 'ready':
        return False
    held = paused_projects if paused_projects is not None else {
        entry['project']: entry for entry in paused(workspace)
    }
    if state.get('project') not in held:
        return False
    return not is_landing_rework(state, workspace)
