"""Prerelease offers for landed work that waits for a release (ADR 0332).

``release_due`` is a symptom per project and base when:

- landed Tasks wait for a release: each Task an active stopgap on this device
  names (restored once the installed release carries them, ADR 0331), or a
  Done Task tagged ``needs-release``, minus those a release already carries;
- the base's latest finished CI run (``ci.yml``, on a push) is green on a
  commit that contains them all;
- no release or prerelease of the repository carries that commit.

It is read with the base's CI check (the strip and the CLI ask, Needs you
reads what the last check found), costing at most one ``gh run list`` and one
``gh release list`` per project and TTL through the GitHub gate, and nothing
while no Task waits.

A release is outward-facing, so it stays the person's choice (ADRs 0229,
0313): when Mend starts the mending of the symptom, Imprint checks again and
asks one Question that always waits, on a Backlog Task that names the Tasks,
the commit and the CI run: build a prerelease from ``<base>@<sha>``, or not
now. On the person's yes, and only while the base is still at that commit,
the Dispatcher's next pass on this device dispatches the project's release
workflow (``imprint tasks dispatch release-workflow``, default
``release.yml``) for the base once, reports the run, and says when it is
published; a failed or cancelled run is reported once and never run again
without the person. Installing stays the person's.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from contextlib import closing
from datetime import datetime

from .. import tasks
from ..tasks.actors import SYSTEM
from . import folders, git, github, guards, prs, store

RELEASE_DUE = 'release_due'
NEEDS_RELEASE = 'needs-release'
OFFER_TAG = 'release-offer'
DEFAULT_WORKFLOW = 'release.yml'
CI_WORKFLOW = 'ci.yml'
SETTING = 'release:'  # the Board setting naming a project's release workflow, synced
TTL = 300.0
RUN_TTL = 60.0  # how often a dispatched release run is looked at
RELEASES_LOOKED_AT = 10
DECLINED_QUIET = 24 * 3600  # after "Not now", no new offer for the base this long
NOT_NOW = 'Not now'
_WORKFLOW = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.ya?ml')
DEFAULTS = {'dispatch.mend.release_due': True}

_found: dict[str, tuple[float, list[dict]]] = {}  # workspace -> (when, offers due)
_ci: dict[tuple[str, str], tuple[float, dict | None]] = {}  # (repo, base) -> its latest finished CI run
_listed: dict[str, tuple[float, list[dict]]] = {}  # repo -> its newest releases
_runs: dict[str, tuple[float, list[dict]]] = {}  # offer id -> its release workflow's runs, as last asked


def _setting(key: str):
    from ..config_schema import resolve
    try:
        return resolve(key)[0]
    except (ValueError, TypeError, KeyError):
        return DEFAULTS[key]


def reset() -> None:
    """Forget what was asked (tests)."""
    _found.clear()
    _ci.clear()
    _listed.clear()
    _runs.clear()


# ── The project's release workflow ─────────────────────────────────────────

def clean_workflow(name) -> str | None:
    """A workflow file name as the Board may carry it, or None."""
    return name if isinstance(name, str) and _WORKFLOW.fullmatch(name) else None


def workflow(project: str, workspace: str | None = None) -> str:
    """The workflow file that builds ``project``'s releases: the Board's setting, else ``release.yml``."""
    from ..tasks.store import _reading
    with _reading(workspace) as conn:
        row = conn.execute('SELECT value FROM settings WHERE key = ?', (f'{SETTING}{project}',)).fetchone() \
            if conn else None
    return clean_workflow(row['value'] if row else None) or DEFAULT_WORKFLOW


def set_workflow(project: str, name: str, workspace: str | None = None) -> str:
    """Name ``project``'s release workflow for every paired device; '' or the default clears it."""
    from ..tasks.store import _writing
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError('Naming the release workflow is refused inside a Dispatched session: '
                              'only the person chooses what builds releases')
    name = (name or '').strip() or DEFAULT_WORKFLOW
    if not clean_workflow(name):
        raise ValueError('a release workflow is a file name in .github/workflows, such as release.yml')
    if not isinstance(project, str) or not project.strip() or len(project) > 256:
        raise ValueError('name the project')
    with _writing(workspace) as conn:
        conn.execute('INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) '
                     'ON CONFLICT (key) DO UPDATE SET value = excluded.value, '
                     'updated_at = MAX(excluded.updated_at, updated_at + 0.001)',
                     (f'{SETTING}{project}', name, time.time()))
    return name


# ── What waits for a release ──────────────────────────────────────────────

def _commit_of(state: dict) -> str | None:
    """The commit a release must carry for a Task: the landing Land recorded,
    else its last checkpoint's commit."""
    landing = state.get('landing_commit') or {}
    if isinstance(landing, dict):
        for field in ('commit', 'reviewed'):
            value = landing.get(field)
            if isinstance(value, str) and len(value) >= 7:
                return value
    commit = (state.get('last_checkpoint') or {}).get('commit')
    return commit if isinstance(commit, str) and len(commit) >= 7 else None


def _stopgap_tasks(workspace: str) -> set[str]:
    """The Tasks this device's active stopgaps wait for a release to carry."""
    try:
        from . import stopgaps
    except ImportError:
        return set()
    found = set()
    for entry in stopgaps.active(workspace):
        if entry.get('until_kind') == getattr(stopgaps, 'UNTIL_TASKS', 'tasks'):
            found |= {tasks.task_ref(task) for task in entry.get('until_value') or []}
    return found


def waiting(workspace: str, landed: dict) -> dict[str, list[dict]]:
    """Landed Tasks that wait for a release, by project: ``[{task, title, commit}]``."""
    named = _stopgap_tasks(workspace)
    found: dict[str, list[dict]] = {}
    for state in tasks.listing(status='done', workspace=workspace):
        if state['id'] not in named and NEEDS_RELEASE not in (state.get('tags') or []):
            continue
        commit = _commit_of(state)
        if not commit or not (landed.get(state['id']) or {}).get('landed') or not state.get('project'):
            continue
        found.setdefault(state['project'], []).append({'task': state['id'], 'title': state['title'],
                                                       'commit': commit})
    return found


# ── Asking GitHub and git ─────────────────────────────────────────────────

def _when(value) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp() if value else None
    except ValueError:
        return None


def _latest_ci(repo: str, base: str) -> dict | None:
    """The base's latest finished CI run on a push: one gate call per TTL."""
    held = _ci.get((repo, base))
    if held and time.monotonic() - held[0] < TTL:
        return held[1]
    raw = prs._gh('run', 'list', '--repo', repo, '--workflow', CI_WORKFLOW, '--branch', base, '--event', 'push',
                  '--status', 'completed', '--limit', '1',
                  '--json', 'databaseId,headSha,conclusion,url,updatedAt', optional=True)
    listed = json.loads(raw or '[]')
    run = listed[0] if isinstance(listed, list) and listed and isinstance(listed[0], dict) else None
    _ci[(repo, base)] = (time.monotonic(), run)
    return run


def releases(repo: str, *, optional: bool = True) -> list[dict]:
    """The repository's newest releases and prereleases (drafts left out): one gate call per TTL."""
    held = _listed.get(repo)
    if held and time.monotonic() - held[0] < TTL:
        return held[1]
    raw = prs._gh('release', 'list', '--repo', repo, '--limit', str(RELEASES_LOOKED_AT),
                  '--json', 'tagName,isPrerelease,isDraft,publishedAt', optional=optional)
    listed = [r for r in json.loads(raw or '[]') if isinstance(r, dict) and not r.get('isDraft') and r.get('tagName')]
    _listed[repo] = (time.monotonic(), listed)
    return listed


def _ensure(path: str, remote: str, commit: str) -> bool:
    if git.has_commit(path, commit):
        return True
    try:
        git.run(path, 'fetch', '--quiet', '--no-tags', '--no-write-fetch-head', '--refmap=', remote, commit,
                network=True, timeout=git.NETWORK_TIMEOUT)
    except git.GitError:
        return False
    return git.has_commit(path, commit)


def _tag_commits(path: str, remote: str, names: list[str]) -> list[str]:
    """The commits the named release tags point at on the remote, peeled."""
    if not names:
        return []
    listed = git.run(path, 'ls-remote', '--tags', remote, *[f'refs/tags/{name}' for name in names],
                     network=True, timeout=git.NETWORK_TIMEOUT)
    by_ref: dict[str, str] = {}
    for line in listed.splitlines():
        sha, _, ref = line.partition('\t')
        if ref.endswith('^{}'):
            by_ref[ref[:-3]] = sha  # an annotated tag: the commit it points at
        else:
            by_ref.setdefault(ref, sha)
    return [by_ref[f'refs/tags/{name}'] for name in names if f'refs/tags/{name}' in by_ref]


def _contains(path: str, older: str, newer: str) -> bool:
    try:
        return git.is_ancestor(path, older, newer)
    except git.GitError:
        return False


def check(workspace: str, *, landed: dict | None = None) -> list[dict]:
    """Find the offers due now in ``workspace``: asks GitHub (through the
    gate) and git only for projects where Tasks wait. Kept for ``rows``."""
    if not prs.available() or not _setting('dispatch.mend.release_due'):
        _found[workspace] = (time.monotonic(), [])
        return []
    if landed is None:
        from .. import landing
        landed = landing.refresh(workspace)
    found = []
    for project, waits in sorted(waiting(workspace, landed).items()):
        try:
            due = _project_due(workspace, project, waits)
        except (git.GitError, github.GitHubError, ValueError, OSError) as error:
            if not isinstance(error, github.Deferred):
                print(f'[imprint] mend could not check a release of {project}: {error}', file=sys.stderr, flush=True)
            held = _found.get(workspace)
            due = next((e for e in (held[1] if held else []) if e['project'] == project), None)
        if due:
            found.append(due)
    _found[workspace] = (time.monotonic(), found)
    return found


def _project_due(workspace: str, project: str, waits: list[dict]) -> dict | None:
    folder = folders.resolve(project, workspace)
    if not folder.get('ok'):
        return None
    path = folder['path']
    base = guards.project_base(folder, workspace)
    remote = guards.remote_of(folder, base) or 'origin'
    repo = prs.github_repo(git.run(path, 'remote', 'get-url', remote))
    if not repo:
        return None
    run = _latest_ci(repo, base)
    if not run or str(run.get('conclusion') or '').lower() != 'success' or not run.get('headSha'):
        return None
    green = run['headSha']
    if not _ensure(path, remote, green):
        return None
    tags = _tag_commits(path, remote, [r['tagName'] for r in releases(repo)])
    tags = [tag for tag in tags if _ensure(path, remote, tag)]
    still = [w for w in waits if not any(_ensure(path, remote, w['commit']) and _contains(path, w['commit'], tag)
                                         for tag in tags)]
    if not still:
        return None  # every waiting Task is in a release already
    if not all(_ensure(path, remote, w['commit']) and _contains(path, w['commit'], green) for w in still):
        return None  # the green commit does not hold them all yet
    if any(_contains(path, green, tag) for tag in tags):
        return None  # a release already carries that commit
    return {'project': project, 'repo': repo, 'base': base, 'remote': remote, 'sha': green,
            'run': {'id': run.get('databaseId'), 'url': run.get('url') or '', 'at': _when(run.get('updatedAt'))},
            'tasks': still, 'workflow': workflow(project, workspace)}


# ── The symptom ───────────────────────────────────────────────────────────

def _offers(workspace: str, *, states: tuple[str, ...] | None = None) -> list[dict]:
    with closing(store._connect()) as conn:
        rows_ = conn.execute('SELECT * FROM release_offers WHERE workspace = ? ORDER BY at', (workspace,)).fetchall()
    found = [{**dict(r), 'tasks': json.loads(r['tasks']), 'run': json.loads(r['run'] or '{}'),
              'told': json.loads(r['told'] or '[]')} for r in rows_]
    return [o for o in found if states is None or o['state'] in states]


def _offered(workspace: str, due: dict, now: float) -> bool:
    """Whether this commit was offered already, or the person said not now for the base lately."""
    for offer in _offers(workspace):
        if (offer['repo'], offer['base']) != (due['repo'], due['base']):
            continue
        if offer['sha'] == due['sha']:
            return True
        if offer['state'] == 'declined' and now - (offer['answered_at'] or offer['at']) < DECLINED_QUIET:
            return True
    return False


def _carries(due: dict) -> str:
    return ', '.join(f"{w['task']}" for w in due['tasks'])


def rows(workspace: str, *, now: float, row) -> list[dict]:
    """``release_due`` from what the last check found; ``row`` makes one symptom. Asks nothing."""
    if not _setting('dispatch.mend.release_due'):
        return []
    held = _found.get(workspace)
    found = []
    for due in held[1] if held else []:
        if _offered(workspace, due, now):
            continue
        sha = due['sha']
        facts = (f"Landed work waits for a release: {_carries(due)}. {due['base']}'s CI passed on {sha[:12]}, which "
                 f"carries it all, and no release carries that commit. A prerelease from {due['base']}@{sha[:12]} "
                 f"would carry it ({due['workflow']}).")
        if due['run'].get('url'):
            facts += f" CI run: {due['run']['url']}"
        item = row(kind=RELEASE_DUE, key=f"symptom:release_due:{due['repo']}:{due['base']}:{sha}",
                   title=f"{due['project']}: a prerelease from {due['base']}", facts=facts,
                   since=due['run'].get('at') or now, workspace=workspace, project=due['project'], now=now,
                   repo=due['repo'], base=due['base'])
        item.update(sha=sha, run=due['run'], tasks=[w['task'] for w in due['tasks']], workflow=due['workflow'])
        if due['run'].get('url'):
            item['links'] = [{'label': 'Passing CI run', 'url': due['run']['url']}]
        found.append(item)
    return found


# ── The person's Question ─────────────────────────────────────────────────

def build_option(base: str, sha: str) -> str:
    return f'Build a prerelease from {base}@{sha[:12]}'


def ask(symptom: dict) -> dict | None:
    """Check again and ask the person, once per commit: a Backlog Task with a
    Question that always waits (category ``access``) naming the Tasks, the
    commit and the CI run. Returns the offer, or None when it no longer holds."""
    workspace = symptom['workspace']
    for offer in _offers(workspace):
        if (offer['repo'], offer['base'], offer['sha']) == (symptom.get('repo'), symptom.get('base'), symptom.get('sha')):
            return offer
    current = next((due for due in check(workspace) if (due['repo'], due['base'], due['sha']) ==
                    (symptom.get('repo'), symptom.get('base'), symptom.get('sha'))), None)
    if current is None:
        return None
    sha, base, run = current['sha'], current['base'], current['run']
    carried = '\n'.join(f"- {w['task']} {w['title']} ({w['commit'][:12]})" for w in current['tasks'])
    description = (f"Landed work waits for a release of {current['project']}. {base}'s CI passed on {sha} "
                   f"({run.get('url') or 'run ' + str(run.get('id'))}), which carries it all, and no release "
                   f"carries that commit.\n\nA prerelease from {base}@{sha[:12]} with {current['workflow']} would "
                   f"carry:\n{carried}\n\nOn yes, Imprint runs {current['workflow']} on {base} once, while {base} is "
                   "still at that commit, and says when it is published. Installing stays yours (imprint update or "
                   "the desktop app).")
    made = tasks.create(f"Build a prerelease of {current['project']} from {base}@{sha[:12]}?",
                        project=current['project'], status='backlog', priority='P2', description=description,
                        tags=[OFFER_TAG, 'mend'], acceptance=['The person answers whether to build the prerelease'],
                        actor=SYSTEM, workspace=workspace)
    build = build_option(base, sha)
    tasks.block(made['id'], f"Build a prerelease of {current['project']} from {base}@{sha[:12]} with "
                f"{current['workflow']}? It would carry {_carries(current)}; CI passed on that commit "
                f"({run.get('url') or run.get('id')}).", options=[build, NOT_NOW], recommendation=build,
                category='access', actor=SYSTEM, workspace=workspace)
    offer = {'id': uuid.uuid4().hex, 'workspace': workspace, 'project': current['project'], 'repo': current['repo'],
             'base': base, 'sha': sha, 'remote': current['remote'], 'workflow': current['workflow'],
             'tasks': current['tasks'], 'run': {}, 'question_task': made['id'], 'state': 'asked', 'at': time.time()}
    with closing(store._connect()) as conn, conn:
        conn.execute('INSERT INTO release_offers (id, workspace, project, repo, base, sha, remote, workflow, tasks,'
                     ' ci_run, question_task, state, at, run, told) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                     (offer['id'], workspace, offer['project'], offer['repo'], base, sha, offer['remote'],
                      offer['workflow'], json.dumps(offer['tasks']), json.dumps(run), made['id'], 'asked',
                      offer['at'], '{}', '[]'))
    return {**offer, 'ci_run': run}


def mending_lines(symptom: dict) -> list[str]:
    """What a mending of ``release_due`` is told: Imprint checked again and asked, or it no longer holds."""
    offer = ask(symptom)
    if not offer:
        return ['- Release check: Imprint checked again and a prerelease is no longer due (the commit moved, a '
                'release carries it, or CI changed); say so in your diagnosis and ask nothing.']
    return [f"- Release check: it still holds. Imprint asked the person on {offer['question_task']} whether to build "
            f"a prerelease from {offer['base']}@{offer['sha'][:12]} (category access, never assumed); their answer "
            'decides, and you change nothing.',
            f"- Comment on {offer['question_task']} what the release would carry: the Tasks "
            f"({', '.join(w['task'] for w in offer['tasks'])}), the commit and the CI run, and anything a person "
            'should know before publishing. End with `MEND: diagnosis — <one sentence>`.']


# ── After the answer ──────────────────────────────────────────────────────

def _update(offer_id: str, **fields) -> None:
    sets = ', '.join(f'{key} = ?' for key in fields)
    values = [json.dumps(v) if key in ('run', 'told') else v for key, v in fields.items()]
    with closing(store._connect()) as conn, conn:
        conn.execute(f'UPDATE release_offers SET {sets} WHERE id = ?', (*values, offer_id))


def _tell(offer: dict, marker: str, text: str) -> None:
    """Comment to the person on the offer's Task, once per ``marker``."""
    if marker in offer['told']:
        return
    try:
        tasks.comment(offer['question_task'], text, to=['user'], actor=SYSTEM, workspace=offer['workspace'])
    except LookupError:
        pass  # the person deleted the Task
    offer['told'] = [*offer['told'], marker]
    _update(offer['id'], told=offer['told'])


def _answer(offer: dict) -> dict | None:
    """The person's answer to the offer's Question, as the Board has it (synced from any device)."""
    try:
        state = tasks.get(offer['question_task'], workspace=offer['workspace'])
    except LookupError:
        return None
    for asked in state.get('questions') or []:
        answer = asked.get('answer')
        if answer and not answer.get('assumed') and (answer.get('by') or {}).get('kind') == 'user':
            return {**answer, 'options': asked.get('options') or []}
    return None


def _finish_task(offer: dict) -> None:
    try:
        tasks.move(offer['question_task'], 'done', actor=SYSTEM, workspace=offer['workspace'])
    except (LookupError, ValueError, PermissionError):
        pass


def follow(workspace: str) -> list[dict]:
    """Act on the person's answers and follow the runs they started, on the
    device that asked. Each step at most once; nothing without the person."""
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        return []  # a Dispatched session's process never acts for the person (ADR 0229)
    acted = []
    for offer in _offers(workspace, states=('asked', 'dispatched')):
        try:
            changed = _follow(offer)
        except (git.GitError, github.GitHubError, LookupError, ValueError, OSError) as error:
            if not isinstance(error, github.Deferred):
                print(f"[imprint] could not follow the release offer {offer['question_task']}: {error}",
                      file=sys.stderr, flush=True)
            continue
        if changed:
            acted.append(changed)
    return acted


def _follow(offer: dict) -> dict | None:
    if offer['state'] == 'asked':
        answer = _answer(offer)
        if answer is None:
            return None
        options = answer['options']
        option = answer.get('option')
        picked = options[option] if isinstance(option, int) and 0 <= option < len(options) else answer.get('text')
        now = time.time()
        if picked != build_option(offer['base'], offer['sha']):
            _update(offer['id'], state='declined', answered_at=now)
            _tell({**offer}, 'declined', f"Not built. Imprint offers a prerelease of {offer['base']} again for a "
                                         'newer green commit, not before a day has passed.')
            _finish_task(offer)
            return {**offer, 'state': 'declined'}
        return _dispatch(offer, now)
    return _watch(offer)


def _dispatch(offer: dict, now: float) -> dict:
    folder = folders.resolve(offer['project'], offer['workspace'])
    if not folder.get('ok'):
        raise ValueError(f"{offer['project']} has no folder on this device to check {offer['base']} against")
    listed = git.run(folder['path'], 'ls-remote', offer['remote'], f"refs/heads/{offer['base']}",
                     network=True, timeout=git.NETWORK_TIMEOUT)
    tip = listed.split('\t', 1)[0] if listed else ''
    if tip != offer['sha']:
        _update(offer['id'], state='moved', answered_at=now)
        _tell(offer, 'moved', f"Not built: {offer['base']} moved past {offer['sha'][:12]} since you were asked, and "
                              f"{offer['workflow']} builds {offer['base']}'s tip. Imprint offers again once CI passes "
                              'on a commit that carries the waiting work.')
        _finish_task(offer)
        return {**offer, 'state': 'moved'}
    # The person asked for it: the floor never holds it; GitHub's own stop does, and the next pass tries again.
    _update(offer['id'], state='dispatching', answered_at=now)
    try:
        prs._gh('workflow', 'run', offer['workflow'], '--repo', offer['repo'], '--ref', offer['base'], optional=False)
    except github.Deferred:
        _update(offer['id'], state='asked')
        raise
    except github.GitHubError as error:
        _update(offer['id'], state='failed')
        _tell(offer, 'not-dispatched', f"Could not start {offer['workflow']} on {offer['base']}: {error}. Imprint "
                                       'does not try again; run it yourself, or answer a later offer.')
        return {**offer, 'state': 'failed'}
    _update(offer['id'], state='dispatched', dispatched_at=time.time())
    _tell(offer, 'dispatched', f"Started {offer['workflow']} on {offer['base']} at {offer['sha'][:12]}. Imprint says "
                               'here when the release is published, or if the run fails.')
    return {**offer, 'state': 'dispatched'}


def _release_runs(offer: dict) -> list[dict]:
    held = _runs.get(offer['id'])
    if held and time.monotonic() - held[0] < RUN_TTL:
        return held[1]
    raw = prs._gh('run', 'list', '--repo', offer['repo'], '--workflow', offer['workflow'], '--branch', offer['base'],
                  '--event', 'workflow_dispatch', '--limit', '5',
                  '--json', 'databaseId,status,conclusion,url,createdAt,headSha', optional=True)
    listed = [r for r in json.loads(raw or '[]') if isinstance(r, dict)]
    _runs[offer['id']] = (time.monotonic(), listed)
    return listed


def _watch(offer: dict) -> dict | None:
    """Follow the release run started for ``offer``: tell its start, then its end, once each."""
    started = (offer.get('dispatched_at') or offer['at']) - 120
    run = next((r for r in _release_runs(offer) if r.get('headSha') == offer['sha']
                and (_when(r.get('createdAt')) or 0) >= started), None)
    if run is None:
        return None
    if not offer['run']:
        _update(offer['id'], run={'id': run.get('databaseId'), 'url': run.get('url')})
        offer['run'] = {'id': run.get('databaseId'), 'url': run.get('url')}
    if str(run.get('status') or '').lower() != 'completed':
        return None
    conclusion = str(run.get('conclusion') or '').lower()
    if conclusion != 'success':
        _update(offer['id'], state='failed')
        _tell(offer, 'run-failed', f"The release run {run.get('url') or run.get('databaseId')} ended {conclusion or 'without a result'}. "
                                   'Imprint does not run it again; rerun it on GitHub or answer a later offer.')
        return {**offer, 'state': 'failed'}
    _listed.pop(offer['repo'], None)  # a list read before the run ended cannot hold its release
    listed = releases(offer['repo'], optional=False)
    published = next((r for r in listed if (_when(r.get('publishedAt')) or 0) >= started), None)
    tag = (published or {}).get('tagName')
    _update(offer['id'], state='published')
    _tell(offer, 'published', (f"Published {tag}" if tag else f"The release run {run.get('url')} passed") +
          f" from {offer['base']}@{offer['sha'][:12]}, carrying {', '.join(w['task'] for w in offer['tasks'])}. "
          'Installing it stays yours (imprint update or the desktop app); a stopgap waiting for these Tasks comes '
          'due once the release is installed.')
    _finish_task(offer)
    return {**offer, 'state': 'published'}


def pending_workspaces() -> list[str]:
    """Workspaces with an offer waiting for the person's answer or a run to end."""
    with closing(store._connect()) as conn:
        return [r['workspace'] for r in conn.execute(
            "SELECT DISTINCT workspace FROM release_offers WHERE state IN ('asked', 'dispatched')")]
