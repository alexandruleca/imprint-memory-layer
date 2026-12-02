"""Failing checks on Task pull requests, and the same failure on several (ADR 0327).

``pr_ci_failed``: an open pull request of a Task's branch (``task/<id>-…``) or
of the one Land keeps for it (``land/T-<id>-…``, ADR 0290) whose checks on
its current head failed. It is read from the repository's open pull requests,
which the GitHub gate lists once per TTL for every Task branch (ADR 0326),
plus one read of each failed run's log for the names of its failing tests and
steps, kept in this device's Dispatcher store so a run is read once.

``base_flake``: the same check failing on the same test (or, when the log
names no test, the same step) on two or more pull requests into one base
within ``dispatch.mend.base_flake_hours``. It is one symptom on the base, and
the pull requests' own symptoms wait under it. Its mending diagnoses once and
files one Task. Once that Task lands, Imprint reruns each waiting run once
through ``rerun_ci``'s checks (ADR 0313), and names the pull requests whose
tested commit cannot hold the fix, so their next worker takes the base in.

``base_moved_broke``: a pull request whose checks passed on an earlier head
and fail on a head that differs from it only by the base it took in (a clean
merge of the base, or the same change replayed onto a newer base), while the
failure shows neither on the base nor on other pull requests: a conflict in
meaning git cannot see, such as a budget two changes each kept alone (ADR 0328).
Each head's outcome is kept in the store; git, in this device's folder of the
project, tells the move apart and names the Tasks behind the commits taken in.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime

from .. import tasks
from ..tasks.actors import SYSTEM
from . import folders, git, github, guards, prs, store

PR_CI_FAILED = 'pr_ci_failed'
BASE_FLAKE = 'base_flake'
BASE_MOVED_BROKE = 'base_moved_broke'
MARKER = 'Mend symptom:'  # the line a base_flake mending puts in the Task it files

DEFAULTS = {'dispatch.mend.pr_ci_failed': True, 'dispatch.mend.base_flake_hours': 24.0}
# Conclusions that are a failure of the work; a cancelled run was superseded, not failed.
_FAILED = {'FAILURE', 'ERROR', 'TIMED_OUT', 'STARTUP_FAILURE'}
_PASSED = {'SUCCESS', 'NEUTRAL', 'SKIPPED'}
HEADS_KEPT = 30 * 24 * 3600  # how long a pull request head's outcome is remembered
MOVED_COMMITS = 50  # base commits read for the Tasks behind a move
_TASK_ID = re.compile(r'\bT-[0-9a-z]{5}\b', re.I)
_PR_NUMBER = re.compile(r'(?:pull request #|\(#)(\d+)')
_RUN_URL = re.compile(r'https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/actions/runs/([0-9]+)')
_TASK_HEAD = re.compile(r'^task/([0-9a-z]{5})-')
_LAND_HEAD = re.compile(r'^land/[Tt]-([0-9a-z]{5})-')
_ANSI = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
_STAMP = re.compile(r'^\d{4}-\d\d-\d\dT[0-9:.]+Z ?')
# What test runners print for a failed test: unittest, pytest, Playwright (numbered and
# summary lines), Go and Jest/Vitest.
_TESTS = (
    re.compile(r'^(?:FAIL|ERROR): (\w+) \(([\w.]+)\)'),
    re.compile(r'^FAILED (\S+::\S+)'),
    re.compile(r'^\s*\d+\) \[([\w-]+)\] › (.+?)\s*(?:─+)?\s*$'),
    re.compile(r'^\s*✘\s+\d+ \[([\w-]+)\] › (.+?)(?: \(\d[\d.]*m?s\))?\s*$'),
    re.compile(r'^\s*--- FAIL: (\S+)'),
    re.compile(r'^\s*(?:✕|×) (.+?)(?: \(\d+ ?m?s\))?\s*$'),
)
_LINE_COL = re.compile(r':\d+:\d+(?= ›|$)')
MAX_NAMES = 20
LOG_TIMEOUT = 60.0
READ_TRIES = 3  # failed reads of one run's log before its log counts as unreadable
_GONE = re.compile(r'HTTP 404|HTTP 410|not found|expired|no longer available', re.I)  # a log that will not come
_failed_reads: dict[tuple[str, str], int] = {}

_found: dict[str, tuple[float, list[dict]]] = {}  # workspace -> (when, failing checks of Task pull requests)


def _setting(key: str):
    from ..config_schema import resolve
    try:
        return resolve(key)[0]
    except (ValueError, TypeError, KeyError):
        return DEFAULTS[key]


def reset() -> None:
    """Forget what the last check found (tests)."""
    _found.clear()
    _failed_reads.clear()


def task_of(head: str | None) -> str | None:
    """The Task a pull request's head branch belongs to: its own branch or Land's."""
    for pattern in (_TASK_HEAD, _LAND_HEAD):
        found = pattern.match(head or '')
        if found:
            return 'T-' + found.group(1)
    return None


def _when(value) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace('Z', '+00:00')).timestamp() if value else None
    except ValueError:
        return None


def failed_checks(pr: dict) -> list[dict]:
    """The checks of the pull request's current head that failed, with the
    Actions run each belongs to when GitHub names one."""
    found = []
    for check in pr.get('statusCheckRollup') or []:
        if not isinstance(check, dict):
            continue
        outcome = str(check.get('conclusion') or check.get('state') or '').upper()
        if outcome not in _FAILED:
            continue
        url = str(check.get('detailsUrl') or check.get('targetUrl') or '')
        run = _RUN_URL.search(url)
        found.append({'check': str(check.get('name') or check.get('context') or 'check'),
                      'workflow': str(check.get('workflowName') or ''), 'url': url,
                      'run': run.group(2) if run else None,
                      'at': _when(check.get('completedAt') or check.get('startedAt'))})
    return found


def parse_log(text: str) -> dict:
    """The failing tests, steps and jobs that ``gh run view --log-failed`` shows.
    Each line is ``<job>\\t<step>\\t<time> <text>``."""
    tests, steps, jobs = [], [], []
    by_job: dict[str, dict[str, list[str]]] = {}
    job = ''
    for raw in (text or '').splitlines():
        parts = raw.split('\t', 2)
        if len(parts) == 3:
            job, step, line = parts
            if job and job not in jobs:
                jobs.append(job)
            if step and step not in steps:
                steps.append(step)
            if step and step not in by_job.setdefault(job, {'tests': [], 'steps': []})['steps']:
                by_job[job]['steps'].append(step)
        else:
            line = raw
        line = _STAMP.sub('', _ANSI.sub('', line)).rstrip()
        for pattern in _TESTS:
            found = pattern.match(line)
            if not found:
                continue
            if pattern is _TESTS[0]:
                name, where = found.groups()
                name = where if where.endswith('.' + name) else f'{where}.{name}'
            elif len(found.groups()) == 2:
                name = f'[{found.group(1)}] {_LINE_COL.sub("", found.group(2))}'
            else:
                name = found.group(1)
            if name not in tests:
                tests.append(name)
            if name not in by_job.setdefault(job, {'tests': [], 'steps': []})['tests']:
                by_job[job]['tests'].append(name)
            break
    return {'tests': tests[:MAX_NAMES], 'steps': steps[:MAX_NAMES], 'jobs': jobs[:MAX_NAMES],
            'by_job': {name: {'tests': part['tests'][:MAX_NAMES], 'steps': part['steps'][:MAX_NAMES]}
                       for name, part in list(by_job.items())[:MAX_NAMES]}}


def of_check(found: dict | None, check: str) -> dict:
    """The tests and steps of the job a check is (a check run is its job, by name);
    the whole run's when the log names no job of that name."""
    found = found or {}
    part = (found.get('by_job') or {}).get(check)
    if part and (part.get('tests') or part.get('steps')):
        return {'tests': part.get('tests') or [], 'steps': part.get('steps') or []}
    return {'tests': found.get('tests') or [], 'steps': found.get('steps') or []}


def _stored_run(repo: str, run: str) -> dict | None:
    with closing(store._connect()) as conn:
        row = conn.execute('SELECT * FROM pr_run_failures WHERE repo = ? AND run = ?', (repo, run)).fetchone()
    if not row:
        return None
    return {'tests': json.loads(row['tests']), 'steps': json.loads(row['steps']), 'jobs': json.loads(row['jobs']),
            'by_job': json.loads(row['by_job'] or '{}'), 'error': row['error']}


def _store_run(repo: str, run: str, found: dict, error: str | None) -> None:
    with closing(store._connect()) as conn, conn:
        conn.execute('INSERT OR REPLACE INTO pr_run_failures (repo, run, tests, steps, jobs, by_job, error, read_at)'
                     ' VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                     (repo, run, json.dumps(found.get('tests') or []), json.dumps(found.get('steps') or []),
                      json.dumps(found.get('jobs') or []), json.dumps(found.get('by_job') or {}), error, time.time()))


def run_failures(repo: str, run: str) -> dict | None:
    """The failing tests, steps and jobs of Actions run ``run``: read from its
    log once (one ``gh`` call), then from this device's store. None while the
    gate holds the read or the run has not finished."""
    held = _stored_run(repo, run)
    if held is not None:
        return held
    try:
        text = prs._gh('run', 'view', run, '--repo', repo, '--log-failed', timeout=LOG_TIMEOUT, optional=True)
    except github.Deferred:
        return None
    except github.GitHubError as error:
        text = str(error)
        if 'in progress' in text.lower():
            return None  # the log comes once every job ended
        tries = _failed_reads[(repo, run)] = _failed_reads.get((repo, run), 0) + 1
        if not _GONE.search(text) and tries < READ_TRIES:
            return None  # a timeout, the network, a rate limit: read again on a later check
        found = {'tests': [], 'steps': [], 'jobs': [], 'by_job': {}, 'error': text[:300]}
        _store_run(repo, run, found, found['error'])
        return found
    found = parse_log(text)
    _store_run(repo, run, found, None)
    return {**found, 'error': None}


def _repositories(workspace: str) -> list[dict]:
    """The GitHub repositories of the projects with Tasks whose pull requests
    may wait (Ready to Done) and a folder on this device, each once, as
    ``{repo, folder, remote}``."""
    names = sorted({state['project'] for state in tasks.listing(workspace=workspace)
                    if state['status'] in ('ready', 'in_progress', 'review', 'done') and state.get('project')})
    found = []
    for name in names:
        folder = folders.resolve(name, workspace)
        if not folder.get('ok'):
            continue
        try:
            base = guards.project_base(folder, workspace)
            remote = guards.remote_of(folder, base) or 'origin'
            url = git.run(folder['path'], 'remote', 'get-url', remote)
        except (git.GitError, ValueError, OSError):
            continue
        repo = prs.github_repo(url)
        if repo and repo not in {place['repo'] for place in found}:
            found.append({'repo': repo, 'folder': folder, 'remote': remote})
    return found


def check(workspace: str) -> list[dict]:
    """Ask GitHub, through the gate, for the failing checks of every open
    Task pull request in the projects this device has a folder for: one
    list per repository and TTL, one log read per failed run not read before.
    Kept for ``rows``, which never asks."""
    if not prs.available() or not _setting('dispatch.mend.pr_ci_failed'):
        _found[workspace] = (time.monotonic(), [])
        return []
    found = []
    for place in _repositories(workspace):
        repo = place['repo']
        try:
            listed = prs.open_pulls(repo, optional=True)
        except github.GitHubError as error:
            if not isinstance(error, github.Deferred):
                print(f'[imprint] mend could not list pull requests of {repo}: {error}', file=sys.stderr, flush=True)
            held = _found.get(workspace)
            found += [entry for entry in (held[1] if held else []) if entry['repo'] == repo]
            continue
        for head, pr in sorted(listed.items()):
            task = task_of(head)
            if not task:
                continue
            try:
                state = tasks.get(task, workspace=workspace)
            except LookupError:
                continue
            if state['status'] == 'cancelled':
                continue
            outcome = head_outcome(pr)
            moved = _after_green(place, pr, outcome)
            for failed in failed_checks(pr):
                logged = run_failures(repo, failed['run']) if failed['run'] else None
                own = of_check(logged, failed['check'])
                found.append({**failed, 'repo': repo, 'number': pr.get('number'), 'pr_url': pr.get('url') or '',
                              'head': pr.get('headRefOid') or '', 'branch': head, 'base': pr.get('baseRefName') or '',
                              'task': state['id'], 'title': state['title'], 'project': state.get('project'),
                              'tests': own['tests'], 'steps': own['steps'], 'logged': logged is not None,
                              'moved': moved})
    _found[workspace] = (time.monotonic(), found)
    return found


def head_outcome(pr: dict) -> str:
    """``red`` when a check of the head failed, ``green`` when every check ended passed, else ``pending``."""
    if failed_checks(pr):
        return 'red'
    checks = [c for c in pr.get('statusCheckRollup') or [] if isinstance(c, dict)]
    if checks and all(str(c.get('conclusion') or c.get('state') or '').upper() in _PASSED for c in checks):
        return 'green'
    return 'pending'


def _run_ids(pr: dict) -> list[str]:
    found = []
    for check in pr.get('statusCheckRollup') or []:
        run = _RUN_URL.search(str((check or {}).get('detailsUrl') or (check or {}).get('targetUrl') or ''))
        if run and run.group(2) not in found:
            found.append(run.group(2))
    return found


def _remember_head(repo: str, pr: dict, outcome: str) -> None:
    """Keep the outcome of the pull request's head, so a later head can be compared with a green one."""
    head, number, now = pr.get('headRefOid'), pr.get('number'), time.time()
    if not head or number is None or outcome == 'pending':
        return
    with closing(store._connect()) as conn, conn:
        conn.execute('INSERT INTO pr_heads (repo, number, head, outcome, runs, at) VALUES (?, ?, ?, ?, ?, ?)'
                     ' ON CONFLICT (repo, number, head) DO UPDATE SET outcome = excluded.outcome,'
                     ' runs = excluded.runs, at = excluded.at WHERE pr_heads.outcome != excluded.outcome',
                     (repo, number, head, outcome, json.dumps(_run_ids(pr)), now))
        conn.execute('DELETE FROM pr_heads WHERE at < ?', (now - HEADS_KEPT,))


def _green_before(repo: str, number: int, head: str) -> dict | None:
    with closing(store._connect()) as conn:
        row = conn.execute("SELECT * FROM pr_heads WHERE repo = ? AND number = ? AND head != ? AND outcome = 'green'"
                           ' ORDER BY at DESC LIMIT 1', (repo, number, head)).fetchone()
    return {**dict(row), 'runs': json.loads(row['runs'] or '[]')} if row else None


def _after_green(place: dict, pr: dict, outcome: str) -> dict | None:
    """For a red head after a green one: how the head moved, when only by
    the base it took in, else None. Asks git in the project's folder."""
    _remember_head(place['repo'], pr, outcome)
    if outcome != 'red' or not (place.get('folder') or {}).get('ok'):
        return None
    green = _green_before(place['repo'], pr.get('number'), pr.get('headRefOid') or '')
    if not green:
        return None
    moved = moved_by_base(place, pr.get('baseRefName') or '', green['head'], pr['headRefOid'])
    if not moved:
        return None
    return {**moved, 'green_head': green['head'], 'green_runs': green['runs'], 'red_runs': _run_ids(pr)}


def _ensure(path: str, remote: str, commit: str) -> None:
    if not git.has_commit(path, commit):
        # Without racing Land's remote-tracking refs or FETCH_HEAD, as base CI's probe fetches.
        git.run(path, 'fetch', '--quiet', '--no-tags', '--no-write-fetch-head', '--refmap=', remote, commit,
                network=True, timeout=git.NETWORK_TIMEOUT)


def moved_by_base(place: dict, base: str, green: str, red: str) -> dict | None:
    """How ``red`` differs from ``green`` when only by the base it took in:
    ``{how, commits, tasks, prs, subjects}``, where ``how`` is ``merge`` (``red``
    is a clean merge of a base commit into ``green``) or ``rebase`` (``red`` is
    ``green``'s change replayed onto a newer base); None otherwise. Kept in the
    store per pair of heads; a git failure is not kept and is asked again."""
    repo = place['repo']
    with closing(store._connect()) as conn:
        row = conn.execute('SELECT result FROM pr_moves WHERE repo = ? AND green = ? AND red = ?',
                           (repo, green, red)).fetchone()
    if row:
        return json.loads(row['result'])
    path, remote = place['folder']['path'], place.get('remote') or 'origin'
    try:
        found = _moved(path, remote, base, green, red)
    except git.GitError as error:
        print(f'[imprint] mend could not compare {repo} heads {green[:12]} and {red[:12]}: {error}',
              file=sys.stderr, flush=True)
        return None
    with closing(store._connect()) as conn, conn:
        conn.execute('INSERT OR REPLACE INTO pr_moves (repo, green, red, result, at) VALUES (?, ?, ?, ?, ?)',
                     (repo, green, red, json.dumps(found), time.time()))
    return found


def _moved(path: str, remote: str, base: str, green: str, red: str) -> dict | None:
    for commit in (green, red):
        _ensure(path, remote, commit)
    tree = git.tree_id(path, red)
    parents = git.run(path, 'rev-list', '--parents', '-n', '1', red).split()
    if len(parents) == 3 and parents[1] == green:
        taken_in = parents[2]
        if git.merged_tree(path, green, taken_in) != tree:
            return None  # the merge changed more than the base brought
        how, newer, older = 'merge', taken_in, green
    else:
        if not base:
            return None
        listed = git.run(path, 'ls-remote', remote, f'refs/heads/{base}', network=True, timeout=git.NETWORK_TIMEOUT)
        tip = listed.split('\t', 1)[0] if listed else ''
        if not tip:
            return None
        _ensure(path, remote, tip)
        older = git.run(path, 'merge-base', green, tip)
        newer = git.run(path, 'merge-base', red, tip)
        if not older or not newer or older == newer or not git.is_ancestor(path, older, newer):
            return None
        if git.merged_tree(path, newer, green, merge_base=older) != tree:
            return None  # not the same change on the newer base
        how = 'rebase'
    log = git.run(path, 'log', '--format=%H%x1f%s%x1f%b%x1e', '-n', str(MOVED_COMMITS), newer, '--not', older)
    commits = [entry.strip('\n').split('\x1f') for entry in log.split('\x1e') if entry.strip()]
    if not commits:
        return None
    text = ' '.join(f'{c[1]} {c[2] if len(c) > 2 else ""}' for c in commits)
    found_tasks = list(dict.fromkeys(tasks.task_ref(t) for t in _TASK_ID.findall(text)))
    numbers = list(dict.fromkeys(int(n) for n in _PR_NUMBER.findall(text)))
    return {'how': how, 'commits': len(commits), 'tasks': found_tasks[:10], 'prs': numbers[:10],
            'subjects': [c[1] for c in commits[:3] if len(c) > 1]}


def last_found(workspace: str) -> list[dict]:
    held = _found.get(workspace)
    return held[1] if held else []


# ── Symptoms ───────────────────────────────────────────────────────────────

def _keys(entry: dict) -> set[tuple[str, str, str]]:
    """What makes two failures the same: the check and each failing test, else each failing step."""
    if entry['tests']:
        return {(entry['check'], 'test', name) for name in entry['tests']}
    return {(entry['check'], 'step', name) for name in entry['steps']}


def _flake_id(repo: str, base: str, key: tuple[str, str, str]) -> str:
    digest = hashlib.sha256('\x00'.join(key).encode()).hexdigest()[:16]
    return f'symptom:base_flake:{repo}:{base}:{digest}'


def _say(key: tuple[str, str, str]) -> str:
    check, kind, name = key
    return f'check "{check}" failed on {kind} "{name}"'


def _pr_label(entry: dict) -> str:
    run = f", run {entry['run']}" if entry.get('run') else ''
    return f"#{entry['number']} ({entry['task']}{run})"


def _close_together(by_pr: dict[int, dict], window: float, now: float) -> dict[int, dict]:
    """The most pull requests whose failures lie within ``window`` of one
    another (the latest such set on a tie): the same failure is measured
    between its occurrences, never from now, so it holds however long its fix takes."""
    listed = sorted(by_pr.values(), key=lambda e: (e.get('at') or now, e['number']))
    best: list[dict] = []
    start = 0
    for end, entry in enumerate(listed):
        while (entry.get('at') or now) - (listed[start].get('at') or now) > window:
            start += 1
        if end - start + 1 >= len(best):
            best = listed[start:end + 1]
    return {e['number']: e for e in best}


def flakes(entries: list[dict], *, now: float) -> list[dict]:
    """The same failure on two or more pull requests of one base, close
    together in time: failure keys (check and test, or check and step) shared
    by two or more pull requests whose failures lie within the window of each
    other, joined when two keys share two pull requests. Each group's identity
    is its earliest key, so it holds as pull requests and keys join."""
    hours = float(_setting('dispatch.mend.base_flake_hours'))
    if hours <= 0:
        return []
    by_key: dict[tuple, dict[int, dict]] = {}
    for entry in entries:
        for key in _keys(entry):
            by_key.setdefault((entry['repo'], entry['base'], key), {}).setdefault(entry['number'], entry)
    shared = {}
    for place, by_pr in by_key.items():
        close = _close_together(by_pr, hours * 3600, now)
        if len(close) >= 2:
            shared[place] = close
    # Join keys of one base that two or more pull requests share (union-find over keys).
    parent = {place: place for place in shared}

    def root(place):
        while parent[place] != place:
            parent[place] = parent[parent[place]]
            place = parent[place]
        return place
    places = sorted(shared)
    for i, one in enumerate(places):
        for other in places[i + 1:]:
            if one[:2] == other[:2] and len(set(shared[one]) & set(shared[other])) >= 2:
                parent[root(other)] = root(one)
    groups: dict[tuple, dict] = {}
    for place in places:
        repo, base, key = place
        group = groups.setdefault(root(place), {'repo': repo, 'base': base, 'keys': [], 'entries': {}})
        group['keys'].append(key)
        group['entries'].update(shared[place])

    def started(place) -> tuple:  # when the key became a shared failure: its second occurrence
        stamps = sorted(e.get('at') or now for e in shared[place].values())
        return (stamps[1], place[2])
    found = []
    for top, group in groups.items():
        members = [place for place in places if root(place) == top]
        first = min(members, key=started)
        group['keys'] = [first[2]] + sorted(key for key in group['keys'] if key != first[2])
        group['entries'] = sorted(group['entries'].values(), key=lambda e: (e.get('at') or now, e['number']))
        group['id'] = _flake_id(group['repo'], group['base'], first[2])
        found.append(group)
    return found


def rows(workspace: str, *, now: float, row, base_red: set[tuple[str, str]] = frozenset()) -> list[dict]:
    """``base_flake``, ``base_moved_broke`` and ``pr_ci_failed`` symptoms from
    what the last check found; ``row`` makes one symptom (``symptoms._row``).
    ``base_red``: (repository in lower case, base) whose own latest CI failed,
    where no pull request's failure is put down to the base it took in. Asks nothing."""
    if not _setting('dispatch.mend.pr_ci_failed'):
        return []
    entries = last_found(workspace)
    found, waiting = [], set()
    window = float(_setting('dispatch.mend.base_flake_hours'))
    for group in flakes(entries, now=now):
        listed = group['entries']
        waiting |= {(e['repo'], e['number']) for e in listed}
        failures = '; '.join(_say(key) for key in group['keys'][:3])
        prs_text = ', '.join(_pr_label(e) for e in listed[:-1]) + (' and ' if len(listed) > 1 else '') + _pr_label(listed[-1])
        facts = (f"The same failure on {len(listed)} pull requests into {group['base']} within {window:g} hours: "
                 f"{failures}, on {prs_text}. It is likely {group['base']}'s own failure, not the pull requests'.")
        stamps = sorted(e.get('at') or now for e in listed)
        item = row(kind=BASE_FLAKE, key=group['id'], title=f"{group['repo']}@{group['base']}", facts=facts,
                   since=stamps[1], workspace=workspace, project=listed[0].get('project'), now=now,
                   repo=group['repo'], base=group['base'])
        item['prs'] = [{key: e.get(key) for key in ('repo', 'number', 'task', 'run', 'head', 'branch', 'pr_url', 'check')}
                       for e in listed]
        item['links'] = [{'label': f"Pull request #{e['number']}", 'url': e['pr_url']} for e in listed if e.get('pr_url')][:3]
        found.append(item)
    by_pr: dict[tuple[str, int], list[dict]] = {}
    for entry in entries:
        if (entry['repo'], entry['number']) not in waiting:
            by_pr.setdefault((entry['repo'], entry['number']), []).append(entry)
    for (repo, number), failed in sorted(by_pr.items()):
        first = failed[0]
        checks = ', '.join(dict.fromkeys(e['check'] for e in failed))
        tests = list(dict.fromkeys(name for e in failed for name in e['tests']))
        steps = list(dict.fromkeys(name for e in failed for name in e['steps']))
        runs = list(dict.fromkeys(e['run'] for e in failed if e.get('run')))
        failing = f"Failed checks: {checks}."
        if tests:
            failing += f" Failing tests: {', '.join(tests[:5])}{' and more' if len(tests) > 5 else ''}."
        elif steps:
            failing += f" Failing steps: {', '.join(steps[:5])}."
        facts = (f"Pull request #{number} (head {first['head'][:12]}) failed checks on its current head: {checks}"
                 + (f" (run{'s' if len(runs) > 1 else ''} {', '.join(runs)})" if runs else '') + '.')
        facts += failing[len(f"Failed checks: {checks}."):]
        since = max((e.get('at') or now) for e in failed)
        moved = first.get('moved')
        if moved and (repo.lower(), first['base']) not in base_red:
            found.append(_moved_row(row, workspace, first, moved, failing, since=since, now=now))
            continue
        item = row(kind=PR_CI_FAILED, key=f"symptom:pr_ci_failed:{repo}#{number}:{first['head']}",
                   title=first['title'], facts=facts, since=since, workspace=workspace, task=first['task'],
                   project=first.get('project'), now=now, repo=repo, base=first['base'])
        item['pr'] = number
        item['links'] = ([{'label': f'Pull request #{number}', 'url': first['pr_url']}] if first.get('pr_url') else []) + [
            {'label': 'Failed run', 'url': e['url']} for e in failed if e.get('url', '').startswith('https://github.com/')][:2]
        found.append(item)
    return found


def others(moved: dict) -> list[str]:
    """What brought the base commits a pull request took in: their Tasks, else their pull requests."""
    return list(moved.get('tasks') or []) or [f'#{n}' for n in moved.get('prs') or []]


def _moved_row(row, workspace: str, first: dict, moved: dict, failing: str, *, since: float, now: float) -> dict:
    """``base_moved_broke`` for the pull request ``first`` belongs to."""
    repo, number, base = first['repo'], first['number'], first['base']
    named = others(moved)
    runs = lambda ids: f"run{'s' if len(ids) > 1 else ''} {', '.join(ids)}" if ids else 'its checks'  # noqa: E731
    brought = ', '.join(named) if named else ', '.join(f'"{s}"' for s in moved.get('subjects') or []) or 'them'
    what = 'a merge of' if moved['how'] == 'merge' else 'a rebase onto'
    facts = (f"Pull request #{number} passed its checks at {moved['green_head'][:12]} ({runs(moved['green_runs'])}) "
             f"and fails at {first['head'][:12]} ({runs(moved['red_runs'])}), which only took in {base}'s newer "
             f"work ({what} {moved['commits']} commit{'s' if moved['commits'] != 1 else ''}, from {brought}). "
             f"{failing} Look for a conflict in meaning, not text, between this Task and that work.")
    item = row(kind=BASE_MOVED_BROKE, key=f"symptom:base_moved_broke:{repo}#{number}:{first['head']}",
               title=first['title'], facts=facts, since=since, workspace=workspace, task=first['task'],
               project=first.get('project'), now=now, repo=repo, base=base)
    item.update(pr=number, others=named, green_head=moved['green_head'], green_runs=moved['green_runs'],
                red_runs=moved['red_runs'])
    item['links'] = ([{'label': f'Pull request #{number}', 'url': first['pr_url']}] if first.get('pr_url') else [])
    return item


# ── After the fix ─────────────────────────────────────────────────────────

def filed_by(run: dict, symptom: dict) -> str | None:
    """The Task a base_flake mending filed: created on the Board since the
    run started, its description naming the symptom (``MARKER``). The first
    one counts; a mending files at most one."""
    marker = f"{MARKER} {symptom['id']}"
    made = [state for state in tasks.listing(workspace=run['workspace'])
            if (state.get('created_at') or 0) >= run['started_at'] - 1 and marker in (state.get('description') or '')]
    made.sort(key=lambda state: state.get('created_at') or 0)
    return made[0]['id'] if made else None


def record_filed(run: dict, symptom: dict) -> str | None:
    """Remember the Task a base_flake mending filed, with the runs that wait for it."""
    if symptom.get('kind') != BASE_FLAKE:
        return None
    task = filed_by(run, symptom)
    if not task:
        return None
    with closing(store._connect()) as conn, conn:
        conn.execute('INSERT OR IGNORE INTO mend_flake_fixes (symptom_id, workspace, fix_task, run_id, at, prs, done)'
                     ' VALUES (?, ?, ?, ?, ?, ?, 0)',
                     (symptom['id'], run['workspace'], task, run['id'], time.time(), json.dumps(symptom.get('prs') or [])))
    return task


def waiting_fixes(workspace: str) -> list[dict]:
    with closing(store._connect()) as conn:
        found = conn.execute('SELECT * FROM mend_flake_fixes WHERE workspace = ? AND done = 0 ORDER BY at',
                             (workspace,)).fetchall()
    return [{**dict(row), 'prs': json.loads(row['prs'] or '[]')} for row in found]


def _holds_fix(folder: dict | None, fix: str | None, head: str | None) -> bool:
    """Whether the commit a run tested already holds the fix, as far as this device's git can tell."""
    if not folder or not folder.get('ok') or not fix or not head:
        return False
    try:
        return git.has_commit(folder['path'], fix) and git.has_commit(folder['path'], head) and \
            git.is_ancestor(folder['path'], fix, head)
    except git.GitError:
        return False


def filed_for(symptom_id: str) -> str | None:
    """The Task a mending of base failure ``symptom_id`` already filed, or None."""
    with closing(store._connect()) as conn:
        row = conn.execute('SELECT fix_task FROM mend_flake_fixes WHERE symptom_id = ?', (symptom_id,)).fetchone()
    return row['fix_task'] if row else None


def _waiting(fix: dict, workspace: str, now: float) -> list[dict]:
    """The pull requests waiting for the fix: those the mending saw, and any
    that failed the same way since (the same base failure in the last check)."""
    listed = list(fix['prs'])
    seen = {(pr.get('repo'), pr.get('number')) for pr in listed}
    for group in flakes(last_found(workspace), now=now):
        if group['id'] != fix['symptom_id']:
            continue
        for e in group['entries']:
            if (e['repo'], e['number']) not in seen:
                seen.add((e['repo'], e['number']))
                listed.append({key: e.get(key) for key in ('repo', 'number', 'task', 'run', 'head', 'branch',
                                                            'pr_url', 'check')})
    return listed


def after_fixes(workspace: str, *, landed: dict | None = None) -> list[dict]:
    """For each base_flake whose filed Task has landed: rerun each waiting
    pull request's failed run once through ``rerun_ci``'s checks, and name
    the pull requests whose tested commit cannot hold the fix on their Task,
    so the next worker takes the base in. Each in the Mend log; done once,
    whatever one pull request's rerun or comment meets."""
    from .. import landing
    pending = waiting_fixes(workspace)
    if not pending:
        return []
    by_id = landed if landed is not None else landing.refresh(workspace)
    done = []
    for fix in pending:
        if not (by_id.get(fix['fix_task']) or {}).get('landed'):
            continue
        try:
            finished = _after_fix(fix, workspace)
        except (LookupError, ValueError, OSError, sqlite3.Error, git.GitError, github.GitHubError) as error:
            print(f"[imprint] mend could not finish {fix['symptom_id']} after {fix['fix_task']} landed: {error}",
                  file=sys.stderr, flush=True)
            continue  # asked again on a later pass; nothing was marked done
        if finished is not None:
            done.append(finished)
    return done


def _after_fix(fix: dict, workspace: str) -> dict | None:
    from . import mending, repairs
    try:
        fixed = tasks.get(fix['fix_task'], workspace=workspace)
    except LookupError:
        fixed = {}
    commit = (fixed.get('last_checkpoint') or {}).get('commit')
    symptom = {'kind': BASE_FLAKE, 'id': fix['symptom_id'], 'workspace': workspace, 'task': None,
               'project': fixed.get('project')}
    folder = folders.resolve(fixed['project'], workspace) if fixed.get('project') else None
    waiting = _waiting(fix, workspace, time.time())
    try:  # every pull request of one base failure shares its repository: one list, cached by the gate
        opened = {repo: prs.open_pulls(repo, optional=True) for repo in {pr.get('repo') for pr in waiting} if repo}
    except github.GitHubError:
        return None  # asked again on a later pass, before anything is done
    lines = []
    for pr in waiting:
        repo, run, task, branch = pr.get('repo'), pr.get('run'), pr.get('task'), pr.get('branch') or ''
        current = opened.get(repo, {}).get(branch)
        if not current or current.get('headRefOid') != pr.get('head'):
            lines.append(f"#{pr['number']} ({task}): its head moved or it closed since; its own checks decide.")
            continue
        base = current.get('baseRefName') or 'the base'
        try:
            if run:
                performed, reason = repairs.rerun(str(run), repo, targets=[task] if task else [],
                                                  workspace=workspace, reserved_by=f"base_flake:{fix['symptom_id']}")
                lines.append(f"#{pr['number']} ({task}): {'reran' if performed else 'no rerun'} run {run}: {reason}.")
            if not _holds_fix(folder, commit, pr.get('head')):
                lines.append(f"#{pr['number']} ({task}): a rerun tests its head as it was, without "
                             f"{fix['fix_task']}'s fix; merge {base} into {branch} if it fails again.")
                _name(task, workspace, fix['fix_task'], commit, base, branch)
        except (LookupError, ValueError, PermissionError, sqlite3.Error, git.GitError, github.GitHubError) as error:
            lines.append(f"#{pr['number']} ({task}): left alone: {error}.")
    mending.add_log(workspace=workspace, symptom=symptom, run_id=None, outcome='performed',
                    diagnosis=(f"{fix['fix_task']} landed for this base failure. " + ' '.join(lines))[:4000],
                    detail=f"rerun_ci after {fix['fix_task']} landed")
    with closing(store._connect()) as conn, conn:
        conn.execute('UPDATE mend_flake_fixes SET done = 1 WHERE symptom_id = ?', (fix['symptom_id'],))
    return {**fix, 'prs': waiting, 'lines': lines}


def _name(task: str | None, workspace: str, fix_task: str, commit: str | None, base: str, branch: str) -> None:
    """Numbered steps on the pull request's Task for its next worker, unless a live interactive session holds it."""
    from . import mending
    if not task:
        return
    try:
        state = tasks.get(task, workspace=workspace)
    except LookupError:
        return
    text = (f"Mend's instructions for the next worker: {fix_task} fixed the failure this pull request shared "
            f"with others on {base or 'its base'}{f' ({commit[:12]})' if commit else ''}.\n\n"
            f"1. If its rerun fails again, merge {base or 'the base'} into {branch or 'the branch'} to take the fix in.\n"
            "2. Push; the pull request's checks run on the new head.")
    holder = mending.live_holder(state)
    tasks.comment(task, text, to=['holder'] if holder else [], actor=SYSTEM, workspace=workspace)
