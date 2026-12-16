"""Every ``gh`` call Imprint makes, inside one GitHub API budget (ADR 0326).

One GitHub user's limits (5,000 REST requests and 5,000 GraphQL points an
hour) are shared by every device, every Dispatcher and every agent session
signed in as the person. This gate is the only way Imprint's own code runs
``gh``; a test fails on a ``gh`` subprocess anywhere else under ``imprint/``.

- **Counted.** Each call is recorded in this device's Dispatcher store, so
  the status says how many this device made in the last hour.
- **The floor.** Before an optional call (background polling: Mend's
  symptom checks, pull-request reads for display and line-ups) the gate reads the budget
  left with ``gh api rate_limit``, which GitHub does not count, at most once a
  minute. While less than ``dispatch.github.floor`` percent of that call's
  budget is left, optional calls wait until GitHub's reset. Calls the person
  asked for, merges in progress and Land's base CI probe are not optional:
  the floor never holds them.
- **GitHub's stop.** A call GitHub refuses for a rate limit stops every call
  of its kind (REST or GraphQL) until the time GitHub gives: the budget's reset
  when it is spent, else a retry-after, else a minute that doubles while
  GitHub keeps refusing. Each stop is reported once.
"""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

from . import git, store

CORE, GRAPHQL, FREE = 'core', 'graphql', 'free'
RESOURCES = (CORE, GRAPHQL)
LABELS = {CORE: 'REST', GRAPHQL: 'GraphQL'}
READ_EVERY = 60.0  # seconds a budget reading is used before it is read again
DEFAULT_FLOOR = 20  # percent of an hour's budget below which optional polling waits
HOUR = 3600.0
KEEP = 2 * HOUR  # how long call records are kept
FIRST_WAIT, LONGEST_WAIT = 60.0, HOUR  # a secondary limit without retry-after: doubling waits

# gh's own words when GitHub refused for a rate limit: "HTTP 403: API rate limit
# exceeded for user ID …", "GraphQL: API rate limit already exceeded …", "HTTP 403:
# You have exceeded a secondary rate limit …", "HTTP 429: …".
_LIMITED = re.compile(r'rate limit|HTTP 429|abuse detection', re.I)
_SECONDARY = re.compile(r'secondary rate limit|HTTP 429|abuse detection', re.I)
_RETRY_AFTER = re.compile(r'retry[- ]after\D{0,3}(\d{1,6})', re.I)
# Commands GitHub answers from its GraphQL API; the rest of what Imprint runs is REST.
_GRAPHQL = {('pr', None), ('release', 'list'), ('repo', 'view'), ('issue', None)}


class GitHubError(RuntimeError):
    """``gh`` could not run, or GitHub refused what it was asked."""


class Deferred(GitHubError):
    """The gate held the call: GitHub's stop, or an optional call below the floor."""


def _clock() -> float:
    return time.time()


def _report(text: str) -> None:
    print(f'[imprint] github {text}', file=sys.stderr, flush=True)


def resource(args: tuple[str, ...] | list[str]) -> str:
    """Which of GitHub's budgets the ``gh`` command ``args`` spends."""
    words = [a for a in args if not a.startswith('-')]
    if words[:1] == ['api']:
        path = words[1] if len(words) > 1 else ''
        return FREE if path.strip('/') == 'rate_limit' else GRAPHQL if path == 'graphql' else CORE
    command = words[0] if words else ''
    sub = words[1] if len(words) > 1 else None
    return GRAPHQL if (command, None) in _GRAPHQL or (command, sub) in _GRAPHQL else CORE


def floor() -> int:
    from ..config_schema import resolve
    try:
        return int(resolve('dispatch.github.floor')[0])
    except (ValueError, TypeError, KeyError):
        return DEFAULT_FLOOR


# ── The device's record ────────────────────────────────────────────────────

def _record(kind: str, *, optional: bool, outcome: str, at: float) -> None:
    with closing(store._connect()) as conn, conn:
        conn.execute('INSERT INTO github_calls (at, resource, optional, outcome) VALUES (?, ?, ?, ?)',
                     (at, kind, int(optional), outcome))
        conn.execute('DELETE FROM github_calls WHERE at < ?', (at - KEEP,))


def _budget(kind: str) -> dict | None:
    with closing(store._connect()) as conn:
        row = conn.execute('SELECT * FROM github_budget WHERE resource = ?', (kind,)).fetchone()
    return dict(row) if row else None


def _budgets() -> dict[str, dict]:
    with closing(store._connect()) as conn:
        return {row['resource']: dict(row) for row in conn.execute('SELECT * FROM github_budget')}


def _save_budget(kind: str, *, limit: int | None, remaining: int | None, reset: float | None, at: float) -> None:
    with closing(store._connect()) as conn, conn:
        conn.execute('INSERT OR REPLACE INTO github_budget (resource, lim, remaining, reset, read_at)'
                     ' VALUES (?, ?, ?, ?, ?)', (kind, limit, remaining, reset, at))


def _stop(kind: str) -> dict | None:
    with closing(store._connect()) as conn:
        row = conn.execute('SELECT * FROM github_stops WHERE resource = ?', (kind,)).fetchone()
    return dict(row) if row else None


def _stops() -> list[dict]:
    with closing(store._connect()) as conn:
        return [dict(row) for row in conn.execute('SELECT * FROM github_stops ORDER BY resource')]


# ── The budget ─────────────────────────────────────────────────────────────

def _run(args: tuple[str, ...], body: str | None, timeout: float) -> str:
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        done = subprocess.run(['gh', *args], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, check=False,
                              input=body, **({} if body is not None else {'stdin': subprocess.DEVNULL}), **options)
    except (OSError, subprocess.SubprocessError) as error:
        raise GitHubError(f'gh could not run: {error}') from None
    if done.returncode:
        lines = (done.stderr or done.stdout or '').strip().splitlines()
        raise GitHubError(f"gh: {lines[-1] if lines else f'exited with {done.returncode}'}")
    return done.stdout


def read_budget(*, force: bool = False, timeout: float = git.NETWORK_TIMEOUT) -> dict[str, dict]:
    """What is left of each budget, read with ``gh api rate_limit`` (free) when
    the last reading is older than ``READ_EVERY`` or its reset has passed, or
    with ``force``. A reading that fails is kept as unknown for ``READ_EVERY``,
    so a device without access does not ask on every call."""
    now = _clock()
    held = _budgets()
    fresh = held and all(now - row['read_at'] < READ_EVERY and not (row['reset'] and now >= row['reset'])
                         for row in held.values())
    if fresh and not force:
        return held
    try:
        raw = _run(('api', 'rate_limit'), None, timeout)
        answer = json.loads(raw or '{}').get('resources') or {}
    except (GitHubError, ValueError, AttributeError) as error:
        for kind in RESOURCES:
            row = held.get(kind) or {}
            if row.get('reset') and now < row['reset']:  # still this hour: keep what was read
                _save_budget(kind, limit=row.get('lim'), remaining=row.get('remaining'), reset=row['reset'], at=now)
            else:  # unknown until a reading succeeds, asked again after READ_EVERY
                _save_budget(kind, limit=None, remaining=None, reset=None, at=now)
        if not held:
            _report(f'could not read the remaining budget: {error}')
        return _budgets()
    for kind in RESOURCES:
        part = answer.get(kind) if isinstance(answer.get(kind), dict) else {}
        reset = part.get('reset')
        _save_budget(kind, limit=part.get('limit'), remaining=part.get('remaining'),
                     reset=float(reset) if isinstance(reset, (int, float)) else None, at=now)
    return _budgets()


def _below_floor(row: dict | None, now: float) -> bool:
    if not row or not row.get('lim') or row.get('remaining') is None:
        return False  # unknown: never hold a call on a guess
    if row.get('reset') and now >= row['reset']:
        return False  # the hour turned over since it was read
    return row['remaining'] * 100 < floor() * row['lim']


def _hold(kind: str, *, optional: bool, now: float) -> str | None:
    """Why the gate holds a call of ``kind`` now, or None."""
    stop = _stop(kind)
    if stop and now < stop['until']:
        return (f"GitHub asked to wait until {_hhmm(stop['until'])} "
                f"before more {LABELS[kind]} calls ({stop['reason']})")
    if not optional:
        return None
    row = read_budget().get(kind)
    if _below_floor(row, now):
        left = row['remaining'] * 100 // row['lim']
        return (f"{left}% of this hour's {LABELS[kind]} budget is left, under the floor of {floor()}% "
                f"(dispatch.github.floor): optional polling waits until {_hhmm(row['reset'])}")
    return None


def _limited(kind: str, error: str, now: float, timeout: float) -> None:
    """GitHub refused a call of ``kind`` for a rate limit: stop that kind until GitHub's time.
    The budget is read again within the refused call's own ``timeout``, so a caller
    holding a lock keeps its bound."""
    row = read_budget(force=True, timeout=min(timeout, git.NETWORK_TIMEOUT)).get(kind) or {}
    previous = _stop(kind)
    if row.get('remaining') == 0 and row.get('reset') and row['reset'] > now and not _SECONDARY.search(error):
        until, reason, strikes = row['reset'], f'{LABELS[kind]} budget spent', 0
    else:
        given = _RETRY_AFTER.search(error)
        strikes = (previous['strikes'] + 1) if previous and now - previous['at'] < HOUR else 0
        wait = float(given.group(1)) if given else min(LONGEST_WAIT, FIRST_WAIT * 2 ** strikes)
        until, reason = now + wait, 'secondary rate limit' if _SECONDARY.search(error) else 'rate limit'
    with closing(store._connect()) as conn, conn:
        conn.execute('INSERT OR REPLACE INTO github_stops (resource, until, reason, at, strikes)'
                     ' VALUES (?, ?, ?, ?, ?)', (kind, until, reason, now, strikes))
    if not previous or previous['until'] <= now:
        _report(f'GitHub refused a {LABELS[kind]} call ({reason}): no more until {_hhmm(until)}')


_said_held: dict[str, str] = {}  # what this process last reported holding per budget, said once


def gh(*args: str, body: str | None = None, timeout: float = git.NETWORK_TIMEOUT, optional: bool) -> str:
    """``gh``'s standard output; ``GitHubError`` with its reason when it cannot
    run or fails, ``Deferred`` when the gate holds it. ``body`` goes to its
    standard input. ``optional`` is background polling, which waits below
    the floor; the person's requests and merges in progress are not."""
    kind = resource(args)
    now = _clock()
    if kind == FREE:
        return _run(args, body, timeout)
    reason = _quietly(lambda: _hold(kind, optional=optional, now=now))
    if reason:
        _quietly(lambda: _record(kind, optional=optional, outcome='deferred', at=now))
        if _said_held.get(kind) != reason:
            _said_held[kind] = reason
            _report(reason)
        raise Deferred(reason)
    _said_held.pop(kind, None)
    try:
        out = _run(args, body, timeout)
    except GitHubError as error:
        limited = bool(_LIMITED.search(str(error)))
        _quietly(lambda: _record(kind, optional=optional, outcome='limited' if limited else 'failed', at=now))
        if limited:
            _quietly(lambda: _limited(kind, str(error), _clock(), timeout))
        raise
    _quietly(lambda: _record(kind, optional=optional, outcome='ok', at=now))
    return out


def _quietly(step):
    """The gate's own bookkeeping never fails a call: a store that is busy or
    unreadable holds nothing and counts nothing, and says so."""
    try:
        return step()
    except sqlite3.Error as error:
        _report(f'could not use its record in the Dispatcher store: {error}')
        return None


# ── What the status shows ──────────────────────────────────────────────────

def _hhmm(at: float | None) -> str:
    return time.strftime('%H:%M', time.localtime(at)) if at else 'the reset'


def summary(*, now: float | None = None) -> dict:
    """This device's ``gh`` calls in the last hour, the budget left of each
    kind as last read, and what the gate holds now, each said once."""
    at = _clock() if now is None else now
    with closing(store._connect()) as conn:
        rows = conn.execute('SELECT resource, outcome, count(*) AS n FROM github_calls WHERE at > ?'
                            ' GROUP BY resource, outcome', (at - HOUR,)).fetchall()
    calls = {kind: 0 for kind in RESOURCES}
    deferred = 0
    for row in rows:
        if row['outcome'] == 'deferred':
            deferred += row['n']
        elif row['resource'] in calls:
            calls[row['resource']] += row['n']
    budget = {}
    for kind, row in _budgets().items():
        if kind in RESOURCES and row.get('lim'):
            spent_hour = bool(row.get('reset')) and at >= row['reset']
            budget[kind] = {'limit': row['lim'], 'remaining': row['lim'] if spent_hour else row['remaining'],
                            'reset': None if spent_hour else row['reset'], 'read_at': row['read_at']}
    notes = []
    stops = [stop for stop in _stops() if stop['until'] > at]
    for stop in stops:
        notes.append(f"GitHub asked Istaryo to make no {LABELS[stop['resource']]} calls until "
                     f"{_hhmm(stop['until'])} ({stop['reason']}).")
    held = {stop['resource'] for stop in stops}
    for kind, row in budget.items():
        if kind not in held and row['reset'] and row['remaining'] * 100 < floor() * row['limit']:
            notes.append(f"Optional GitHub polling waits until {_hhmm(row['reset'])}: "
                         f"{row['remaining']} of {row['limit']} {LABELS[kind]} left, under the "
                         f"{floor()}% floor (dispatch.github.floor).")
    return {'calls': sum(calls.values()), 'by_kind': calls, 'deferred': deferred, 'budget': budget,
            'floor': floor(), 'stops': [{'kind': s['resource'], 'until': s['until'], 'reason': s['reason']}
                                        for s in stops], 'notes': notes}


def summary_text(found: dict) -> str:
    """One line for ``imprint tasks dispatch status``."""
    parts = [f"GitHub: {found['calls']} gh call{'s' if found['calls'] != 1 else ''} from this device in the last hour"]
    if found['deferred']:
        parts[0] += f" ({found['deferred']} held by the gate)"
    left = [f"{LABELS[kind]} {row['remaining']:,} of {row['limit']:,}"
            + (f" until {_hhmm(row['reset'])}" if row.get('reset') else '')
            for kind, row in sorted(found['budget'].items())]
    if left:
        parts.append('left: ' + ', '.join(left))
    return '; '.join(parts)


def reset() -> None:
    """Forget the record and what this process said (tests)."""
    _said_held.clear()
    with closing(store._connect()) as conn, conn:
        for table in ('github_calls', 'github_budget', 'github_stops'):
            conn.execute(f'DELETE FROM {table}')
