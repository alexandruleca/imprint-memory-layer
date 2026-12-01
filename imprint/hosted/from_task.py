"""Work on this in Cursor: a hosted session started from a Task (ADR 0295).

The person starts one from a Task's card or its drawer. Imprint checks that
the Task can be worked on (a Task, not a Feature; neither Done nor
Cancelled; held by no live session) and starts a hosted session in the
Task's project whose first message is the Task: its id, its title, its
acceptance criteria and how to take it. The session claims the Task itself,
as any agent session does by the imprint-tasks skill, so the claim names
Cursor's own session and is renewed by its own Imprint server; Imprint holds
no claim for it. A Task assigned to the person is handed over: agents do not
claim the person's Tasks, so starting takes the person off it, as the
person's own change, and puts them back when the session does not start.
"""

from __future__ import annotations

NOTE_CHARS = 4_000
CRITERIA_CHARS = 12_000   # with the title, the instructions and a note, well inside a message's 20,000


class Unavailable(LookupError):
    """The Task cannot be worked on from a hosted session now."""


def unavailable(state: dict) -> str | None:
    """Why a hosted session cannot take this Task now, or None."""
    from .. import tasks
    ref = state['id']
    if state.get('kind') == 'feature':
        return f'{ref} is a Feature: start a session on one of its Tasks'
    if state.get('status') in ('done', 'cancelled'):
        return f"{ref} is {tasks.STATUS_LABELS[state['status']]}: move it back before working on it"
    holder = state.get('holder')
    if holder and not state.get('stale'):
        return f'{ref} is held by {tasks.label(holder)} on {holder.get("device")}: it is being worked on'
    return None


def message(state: dict, workspace: str, note: str | None = None) -> str:
    """The first message: the Task's id, title and criteria, then how to take it."""
    ref = state['id']
    lines = [f"Work on {ref} from Imprint's Board: {state['title']}", '']
    criteria = state.get('acceptance') or []
    if criteria:
        lines.append('Acceptance criteria:')
        used = 0
        for place, criterion in enumerate(criteria):
            if used + len(criterion) > CRITERIA_CHARS:
                lines.append(f'- and {len(criteria) - place} more: read them on the Task')
                break
            lines.append(f'- {criterion}')
            used += len(criterion)
    else:
        lines.append('It has no acceptance criteria yet: its description says what is wanted.')
    lines += ['', (
        f'I started this session for you to work on this Task here, in its project. Follow the imprint-tasks skill and '
        f'pass workspace="{workspace}" on every Imprint call. Choose your name on the Board if you have none, then take '
        f'the Task before anything else: task_edit(action="claim", task="{ref}", workspace="{workspace}"). If the claim '
        f'is refused, another session holds it: tell me and stop. Then read it with tasks(action="get", task="{ref}", '
        f'workspace="{workspace}") for its description and comments, record checkpoints as you go, and move it to '
        f'Review once every criterion holds.')]
    if note:
        lines += ['', note]
    return '\n'.join(lines)


def _note(text) -> str | None:
    if text is None:
        return None
    if not isinstance(text, str):
        raise ValueError('The note is text')
    if len(text) > NOTE_CHARS:
        raise ValueError(f'A note is at most {NOTE_CHARS} characters')
    return text.strip() or None


def start(task, *, text=None, model=None, mode=None, workspace: str | None = None) -> dict:
    """Start a hosted session on ``task`` in its project, with the Task as
    its first message and the person's ``text`` after it. Unavailable when
    the Task cannot be worked on now, Full when ``agents.hosted_max`` run
    already, LookupError or ValueError with why it cannot start."""
    from .. import config, tasks
    from . import clients, sessions
    if not isinstance(task, str) or not task.strip():
        raise ValueError('Name the Task to work on')
    workspace = workspace or config.get_active_workspace()
    note = _note(text)
    model, mode = clients.check_model(model), clients.check_mode(mode)
    state = tasks.get(task.strip(), workspace=workspace)
    why = unavailable(state)
    if why:
        raise Unavailable(why)
    # What can refuse the start is checked before the person is taken off the Task.
    place = clients.place(state['project'], workspace)
    reason = clients.CURSOR.unsupported(place['distro'])
    if reason:
        raise LookupError(reason)
    cap = sessions.limit()
    if len(sessions.running()) >= cap:
        raise sessions.Full(f'{cap} hosted session{"s run" if cap != 1 else " runs"} already, the most '
                            'agents.hosted_max allows on this device: stop one first, or raise the limit in Settings')
    first = message(state, workspace, note)
    handed = 'user' in state['assignees']
    if handed:
        tasks.assign(state['id'], remove=['user'], workspace=workspace)
    try:
        return sessions.start(state['project'], first, model=model, mode=mode, workspace=workspace,
                              task={'id': state['id'], 'title': state['title']})
    except BaseException:
        if handed:
            try:
                tasks.assign(state['id'], add=['user'], workspace=workspace)
            except Exception:  # noqa: BLE001 - the start's own error is the one to report
                pass
        raise
