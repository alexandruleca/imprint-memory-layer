"""Ready for pickup (ADR 0266): the person hands a Task back to agents in one step."""

from __future__ import annotations

from .actors import _actor
from .comments import read_task_for_user
from .questions import pending
from .store import _append, _project, _uid, _writing
from .view import _view


ENDED = ('done', 'cancelled')


def ready_for_pickup(task: str, *, actor: dict | None = None, workspace: str | None = None,
                     shepherd: bool = False) -> dict:
    """Hand a Task back to agents: clear its block, release a Stale claim,
    take the person off its assignees, mark every comment to the person on
    it read, and move it to Ready, or leave it in Review for an agent to
    review. Every change is one event of the person's, written together,
    so a paired device sees the same; the person's unassignment is where
    the Dispatcher starts counting failed sessions and returned reviews
    again (``dispatch.guards.handed_back_at``). The person does it, or
    Imprint on a Shepherd session's verdict (``shepherd``, ADR 0271), whose
    unassignment says so; Imprint never clears a Question the person has
    not answered (ADR 0256). Returns ``{'task': state, 'read': comments marked
    read}``."""
    actor = _actor(actor)
    if not (actor['kind'] == 'user' or (shepherd and actor['kind'] == 'system')):
        raise PermissionError('Only the person marks a Task ready for pickup')
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        view = _view(conn)
        state = view.by_uid[uid]
        if uid in view.features:
            raise ValueError(f"{state['id']} is a Feature: its status follows its Tasks, so mark those ready for pickup")
        if state['status'] in ENDED:
            raise ValueError(f"{state['id']} is {state['status'].title()}: move it back first if there is more to do")
        if shepherd and pending(state):
            raise ValueError(f"{state['id']} waits for the person's answer to a Question")
        holder = state['holder']
        stale = bool(holder) and view.claim(state)[1]
        if holder and not stale:
            raise ValueError(f"{state['id']} is held by {holder.get('name') or holder['session']}, who is working on it: "
                             'release the claim first if it should stop')
        target = 'review' if state['status'] == 'review' else 'ready'
        if target == 'ready' and not state['acceptance']:
            raise ValueError(f"{state['id']} has no acceptance criteria: add some so an agent knows when it is done, "
                             'then mark it ready for pickup')
        if state['blocked']:
            _append(conn, uid, 'unblocked', {}, actor)
        if holder:
            _append(conn, uid, 'released', {'claim': holder['claim']}, actor)  # the move below sets its status
        if 'user' in state['assignees']:
            _append(conn, uid, 'assigned', {'add': [], 'remove': ['user'], **({'by': 'shepherd'} if shepherd else {})},
                    actor)
        # The person's move, even to the status it has: the Dispatcher leaves
        # work Dispatched sessions fed until the person moves it (ADR 0227).
        _append(conn, uid, 'moved', {'status': target}, actor)
        read = read_task_for_user(conn, uid)
        _project(conn, uid)
        view = _view(conn)
    return {'task': view.public(view.by_uid[uid]), 'read': read}
