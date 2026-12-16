"""What Mend may decide for the person: a running mending asks, Istaryo checks and acts (ADR 0491).

``mend_decide`` reaches this module. It accepts a decision only from a running
mending, only while the person has Mend and "Decides for you" on for the
workspace on this device, and only on a Task this device may take. The
decision itself, with the boundary it keeps, is ``tasks.settlements``. Each
request is a Mend log entry, performed or refused, beside the repairs.

A mending of what waits for the person (``waiting``, ADR 0494) decides only
on the Tasks it was given, and says of what it does not settle why the person
is needed (``LEAVE``).
"""

from __future__ import annotations

from .. import tasks
from ..tasks import settlements
from ..tasks.validation import CRITERION_CHARS
from . import mending, repairs, store, waiting

DECISIONS = settlements.DECISIONS
# Not a decision: what waits stays with the person, with the reason they read.
LEAVE = 'leave_with_person'


class DecisionError(ValueError):
    """The caller is not a running mending, or the decision is unknown."""


def allowed(workspace: str) -> bool:
    """Whether the person lets Mend decide in ``workspace`` on this device:
    with the Mend role off the switch beside it means nothing."""
    return mending.ROLE in store.roles(workspace) and store.mend_decides(workspace)


def _check(run: dict):
    """The caller's part of the check, read again inside the write."""
    workspace = run['workspace']
    of_a_batch = (mending.symptom_of(run) or {}).get('kind') == waiting.KIND

    def check(state: dict) -> None:
        if not allowed(workspace):
            raise PermissionError('The person has not let Mend decide here ("Decides for you", beside Mend)')
        if left := mending.left_elsewhere(state, workspace):
            raise PermissionError(left)
        if of_a_batch and not waiting.open_rows(run, state['id']):
            raise PermissionError(f"{state['id']} is not among the Tasks this mending was given, or you left it with "
                                  'the person already')
    return check


def _leave(run: dict, task: str, reason: str) -> None:
    if (mending.symptom_of(run) or {}).get('kind') != waiting.KIND:
        raise ValueError('Only a mending of what waits for the person leaves something with them: put it in your '
                         'diagnosis')
    if not reason.strip():
        raise ValueError('Say in the reason what it needs from the person')
    if not waiting.open_rows(run, task):
        raise PermissionError(f'{task} is not among the Tasks this mending was given, or you left it with the '
                              'person already')
    waiting.leave(run, task, reason.strip()[:CRITERION_CHARS])


def _numbered(instructions: str) -> str:
    if not repairs._NUMBERED.search(instructions):
        raise ValueError('instructions must include numbered steps (1. … or 1) …) for the next worker')
    return instructions


def _start_work(task: str, given: dict, common: dict) -> dict:
    from . import mend_work
    settlements.keep_boundary(task, 'start_work', workspace=common['workspace'])  # before anything asks git
    if why := mend_work.refusal(tasks.get(task, workspace=common['workspace']), common['workspace']):
        raise ValueError(why)
    return settlements.start_work(task, _numbered(given['instructions']), **common)


_MAKE = {
    'settle_question': lambda task, given, common: settlements.settle_question(
        task, given['option'], question=given['question'], **common),
    'hand_back': lambda task, given, common: settlements.hand_back(task, _numbered(given['instructions']), **common),
    'correct_task': lambda task, given, common: settlements.correct_task(
        task, description=given['description'] or None, acceptance=given['acceptance'] or None, **common),
    'correct_blockers': lambda task, given, common: settlements.correct_blockers(
        task, add=given['add_blockers'] or (), remove=given['remove_blockers'] or (), **common),
    'clear_block': lambda task, given, common: settlements.clear_block(task, **common),
    'release_follow_up': lambda task, given, common: settlements.release_follow_up(task, **common),
    'settle_comments': lambda task, given, common: settlements.settle_comments(
        task, given['comments'] or [], reply=given['reply'], **common),
    'start_work': _start_work,
}


def request(decision: str, *, task: str = '', reason: str = '', option: str = '', question: str = '',
            instructions: str = '', description: str = '', acceptance: list[str] | None = None,
            add_blockers: list[str] | None = None, remove_blockers: list[str] | None = None,
            comments: list[str] | None = None, reply: str = '', workspace: str = '') -> dict:
    """Make one decision for a running mending, or refuse it with the reason.

    Returns ``{performed, decision, reason, log}``. Raises DecisionError when
    the caller is not a running mending or the decision is unknown.
    """
    run = repairs.running_mending()
    if run is None:
        raise DecisionError('mend_decide is only for a running mending session')
    name = (decision or '').strip()
    if name not in (*DECISIONS, LEAVE):
        raise DecisionError(f"unknown decision {decision!r}: choose one of {', '.join((*DECISIONS, LEAVE))}")
    given = {'option': option, 'question': question, 'instructions': instructions, 'description': description,
             'acceptance': acceptance, 'add_blockers': add_blockers, 'remove_blockers': remove_blockers,
             'comments': comments, 'reply': reply}
    try:
        if workspace and workspace != run['workspace']:
            raise ValueError('A mending decides only in its own workspace')
        if not task.strip():
            raise ValueError('Name the Task the decision is for')
        check = _check(run)
        state = tasks.get(task, workspace=run['workspace'])
        if name == LEAVE:
            _leave(run, state['id'], reason)
            performed, said = True, f"{state['id']} stays with the person"
        else:
            check(state)  # the switch is the first thing to refuse on
            _MAKE[name](task, given, {'why': reason, 'run': run['id'], 'workspace': run['workspace'], 'check': check})
            performed, said = True, f"done on {state['id']}"
    except (ValueError, LookupError, PermissionError) as error:
        performed, said = False, str(error)
    entry = repairs._log(run, name, performed=performed, reason=said, evidence=reason,
                         words='Left with you' if name == LEAVE and performed else '',
                         task=(tasks.task_ref(task) if task.strip() else run.get('task') or None))
    return {'performed': performed, 'decision': name, 'reason': said, 'log': entry}
