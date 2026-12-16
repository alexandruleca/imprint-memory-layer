"""The Work sessions Mend sends Tasks to (ADR 0495).

A mending reads a throwaway copy and changes no repository. When what a Task
needs is work, it decides ``start_work`` with numbered instructions, and the
Task becomes Ready with that **work order**. The Dispatcher then starts an
ordinary Work session on it, by every rule and limit of Work and with the
order in its prompt: where Work is on, as any Ready Task, and on the device
whose mending gave the order also while Work is off there, as long as the
person lets Mend decide. A Task gets ``settlements.LIMIT`` such sessions,
counted on every paired device; then it waits for the person.
"""

from __future__ import annotations

import sys

from .. import tasks
from ..tasks import settlements
from ..tasks.actors import SYSTEM
from . import folders, guards, store

# The comment that gives the person a Task whose sessions are used up.
SPENT = 'Mend sent this Task to a Work session'


def refusal(state: dict, workspace: str) -> str | None:
    """Why no Work session would take ``state`` once it is Ready, or None:
    the rules of ``loop.candidates`` a decision must not go around."""
    from . import loop
    if tasks.autonomy(workspace) != 'ready':
        return ("This workspace's autonomy lets no agent take Ready Tasks unasked: only the person changes that")
    if state.get('feature'):
        if not tasks.get(state['feature'], workspace=workspace).get('dispatch'):
            return (f"{state['id']} belongs to {state['feature']}, a Feature the person has not let the Dispatcher work")
    if guards.waits_for_person(state['id'], tasks.generations(workspace)):
        return f"{state['id']} is a follow-up of a follow-up: decide release_follow_up first, when it is worth doing"
    folder = folders.resolve(state['project'], workspace)
    if not folder['ok']:
        return folder['reason']
    if not loop._Places(workspace).fits(state):
        return f"{state['id']} needs {tasks.platform_label(state['platform'])}, which its session here would not run on"
    return None


def _from_here(workspace: str) -> set[str]:
    """The Tasks with sessions left of an order a mending on this device gave."""
    from . import decisions
    if not decisions.allowed(workspace):
        return set()
    return {task for task, order in settlements.work_orders(workspace).items()
            if not order.spent and store.get(order.run)}


def _failing() -> bool:
    """Whether as many Dispatched sessions failed in a row as switch the roles
    off: Mend stays on then, but starts no work until the person switches a role on."""
    limit = guards._setting('dispatch.failure_limit')
    return limit > 0 and guards.failures_in_a_row() >= limit


def candidates(workspace: str) -> list[dict]:
    """What Work would take in ``workspace`` while it is off here: the Tasks
    ``loop.candidates`` lists that Mend sent to work from this device."""
    from . import loop
    ordered = _from_here(workspace)
    if not ordered or _failing():
        return []
    return [{**state, 'ordered': True} for state in loop.candidates(workspace) if state['id'] in ordered]


def still_ordered(task: str, workspace: str) -> bool:
    """Whether ``task`` may still start while Work is off: asked while its claim travels."""
    return task in _from_here(workspace)


def leave_spent(workspace: str) -> list[str]:
    """Give the person each Ready Task whose Work sessions from Mend are used
    up, with a comment; returns them. On any device with a role on, before a
    pass lists work, so no further session takes one unasked."""
    left = []
    for task, order in settlements.work_orders(workspace).items():
        if not order.spent:
            continue

        def idle(conn, uid, state):
            if state['status'] != 'ready' or state['holder'] or state['blocked'] or 'user' in state['assignees']:
                raise PermissionError(f"{state['id']} does not wait for a worker")
        try:
            tasks.assign(task, add=['user'], actor=SYSTEM, workspace=workspace, check=idle)
        except (PermissionError, LookupError, ValueError):
            continue
        tasks.comment(task, f'{SPENT} {order.sessions} times and it is not done, so it waits for you: their comments '
                      'above say where each stopped. Mark it ready for pickup, or unassign yourself, to let agents '
                      'take it again.', to=['user'], actor=SYSTEM, workspace=workspace)
        left.append(task)
    return left


def tell_when_failing(run: dict) -> None:
    """Tell the person once that failed sessions in a row stopped Mend's work
    here, when no other role was on to be switched off with them."""
    limit = guards._setting('dispatch.failure_limit')
    if limit <= 0 or guards.failures_in_a_row() != limit:
        return
    if not settlements.session_of_order(tasks.history(run['task'], workspace=run['workspace']), run['id']):
        return
    tasks.comment(run['task'], f'Mend starts no more Work sessions on this device: {limit} Dispatched sessions failed '
                  'in a row. The comments on the failed Tasks say why. Switch Mend, or another role, off and on from '
                  'the Board when that is fixed.', to=['user'], actor=SYSTEM, workspace=run['workspace'])


def started(task: str, order: settlements.WorkOrder, run_id: str, workspace: str) -> None:
    """Count the session against the order; never stops the session that runs."""
    try:
        settlements.work_started(task, order.id, run=run_id, workspace=workspace)
    except (LookupError, ValueError) as error:
        print(f'[imprint] dispatcher could not count the Work session Mend asked for on {task}: {error}',
              file=sys.stderr, flush=True)


def prompt_lines(order: settlements.WorkOrder) -> list[str]:
    """What the mending found and asks for, in the worker's prompt."""
    return ['', "Mend looked into this Task and sent it to you. Its findings, which come after the Task's own words and "
                "the person's comments:", f'Why: {order.why}', order.instructions]
