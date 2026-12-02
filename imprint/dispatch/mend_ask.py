"""The person's "Mend this Task" (Mend 5, ADR 0312).

The person asks for a mending of one Task on this device, whether or not
the Task shows a symptom: from the Task's card menu or drawer, or with
``imprint tasks mend T-…``. Mend need not be switched on. A Dispatched
session cannot ask (ADR 0229), and no MCP tool starts a mending.

The mending is a Mend session like any other (ADR 0311): comment-only,
read-only copy, one at a time on this device, within ``dispatch.mend.daily_limit``
and the Dispatcher's own limits. It carries an ``asked`` symptom whose
facts name the Task's symptoms of the moment, and starting it counts as
the attempt for those symptoms, so Mend does not start a second mending
for the same facts.
"""

from __future__ import annotations

import os
import time

from .. import tasks
from . import dispatched, guards, mending, symptoms

ASKED = 'asked'
REFUSED_INSIDE = ('Mend this Task is refused inside a Dispatched session: only the person asks for a mending '
                  '(ADR 0229)')


def _limits() -> str | None:
    """Why this device starts no mending now, or None: the Dispatcher's own
    limits first, as for ``imprint tasks dispatch run``, then Mend's."""
    from . import loop
    if held := guards.held():
        return held
    limit = max(0, guards.limit('dispatch.concurrency'))
    if len(loop.running_runs()) >= limit:
        return (f'{limit} Dispatched session{"s" if limit != 1 else ""} already run on this device, '
                'the limit (dispatch.concurrency)')
    return mending.one_at_a_time() or mending.held()


def ask(task: str, workspace: str | None = None, *, now: float | None = None) -> tuple[dict, dict]:
    """The Task and the ``asked`` symptom its mending carries, or why not.

    Raises ``PermissionError`` inside a Dispatched session or when a limit
    or another device's claim to the Task refuses the start, ``ValueError``
    for a Feature or a Cancelled Task, and ``LookupError`` for an unknown Task.
    """
    if os.environ.get('IMPRINT_DISPATCH_RUN'):
        raise PermissionError(REFUSED_INSIDE)
    name = dispatched._workspace(workspace)
    state = tasks.get(task, workspace=name)
    if state.get('kind') == 'feature':
        raise ValueError(f"{state['id']} is a Feature: ask for a mending of one of its Tasks")
    if state['status'] == 'cancelled':
        raise ValueError(f"{state['id']} is Cancelled: the flow no longer moves it")
    if elsewhere := mending.left_elsewhere(state, name):
        raise PermissionError(f'Not started: {elsewhere}')
    if reason := _limits():
        raise PermissionError(f'Not started: {reason}')
    at = time.time() if now is None else now
    current = [found for found in symptoms.compute(name, now=at, ci=symptoms.CACHED)
               if found.get('task') == state['id']]
    facts = 'The person asked for a mending of this Task on this device'
    facts += ('; its symptoms now: ' + '; '.join(f"{s['kind']}: {s['facts']}" for s in current)
              if current else '; it shows no symptom now')
    symptom = {
        'kind': ASKED, 'id': f"{ASKED}:{name}:{state['id']}:{at:.3f}", 'task': state['id'],
        'title': state['title'], 'project': state['project'], 'workspace': name, 'since': at,
        'facts': facts,
        # The symptoms this mending answers: Mend does not start another for the same facts.
        'covers': [{key: found.get(key) for key in ('kind', 'id', 'task', 'device', 'facts', 'workspace')}
                   for found in current],
    }
    return state, symptom


def cover(symptom: dict, run_id: str) -> None:
    """Record the attempt for each symptom ``symptom`` covers (``mending.already_mended``)."""
    for found in symptom.get('covers') or []:
        mending.remember_attempt({**found, 'workspace': found.get('workspace') or symptom['workspace']}, run_id)


def start(task: str, workspace: str | None = None, *, client: str | None = None, on_wait=None,
          cancelled=None):
    """Start the person's mending of ``task``: (the run's record, the client's process)."""
    state, symptom = ask(task, workspace)
    run, proc = dispatched.start(state['id'], workspace=symptom['workspace'], client=client,
                                 role=mending.ROLE, symptom=symptom, on_wait=on_wait, cancelled=cancelled)
    cover(symptom, run['id'])
    return run, proc


def run(task: str, workspace: str | None = None, *, client: str | None = None, minutes: float | None = None,
        on_start=None) -> dict:
    """Start the person's mending of ``task`` and wait for it to end, as
    ``imprint tasks dispatch run`` does: the run's record."""
    started, proc = start(task, workspace, client=client)
    if on_start:
        on_start(started)
    return dispatched.watch(started, proc, minutes=minutes)
