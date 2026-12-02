"""Questions to the person (ADR 0256): a Blocked mark with options and a recommendation.

An agent that needs the person's decision blocks its Task with a Question
(``changes.block`` with options). The person answers it (``answer``): the
answer unblocks the Task and reaches its next holder as the person's
Comment. Once ``dispatch.decision_wait_hours`` pass without an answer, a
``decision`` Question is answered by its recommendation (``assume_due``,
run by the Dispatcher), recorded as Imprint's assumption; a Question of any
other category waits for the person, which the fold enforces too
(``state._answered``). An answer that differs from an assumption a session
already acted on sends open work back to Ready (and ends any claim on it,
whatever its status, so the old run cannot submit on the superseded
assumption), or follows Done work
with a Ready Task that changes it.
"""

from __future__ import annotations

import os
import time

from .actors import SYSTEM, _actor
from .changes import create
from .comments import _poke
from .store import _append, _events, _project, _reading, _state, _states, _uid, _workspace, _writing
from .validation import QUESTION_CHARS, TITLE_CHARS, _redacted, _text, option_index
from .view import _view

WAIT_SETTING = 'dispatch.decision_wait_hours'
ASSUMABLE = 'decision'
_QUOTED = 120


def wait_hours() -> float:
    """Hours a ``decision`` Question waits for the person before its
    recommendation is assumed; 0 never assumes one."""
    from ..config_schema import resolve
    return float(resolve(WAIT_SETTING)[0])


def pending(state: dict) -> dict | None:
    """The Question the Task's Blocked mark asks, while unanswered."""
    blocked = state.get('blocked') or {}
    asked = next((q for q in state.get('questions') or [] if q['id'] == blocked.get('question')), None)
    return asked if asked and not asked.get('answer') else None


def assumption(state: dict) -> dict | None:
    """The newest Question Imprint answered by its recommendation that the
    person has not answered since."""
    for asked in reversed(state.get('questions') or []):
        if (asked.get('answer') or {}).get('assumed'):
            return asked
    return None


def recommended(asked: dict) -> str:
    """The option a Question recommends."""
    index = asked.get('recommendation')
    options = asked.get('options') or []
    return options[index] if isinstance(index, int) and 0 <= index < len(options) else ''


def _short(text: str) -> str:
    text = ' '.join((text or '').split())
    return text if len(text) <= _QUOTED else text[:_QUOTED - 1] + '…'


def _find(state: dict, question: str | None) -> dict | None:
    """The Question an answer is for: the one named, else the one the Task
    waits on, else the newest one Imprint assumed."""
    asked = state.get('questions') or []
    if question:
        return next((q for q in asked if q['id'] == question), None)
    return pending(state) or assumption(state)


def _differs(asked: dict, held: dict, option: int | None, reply: str) -> bool:
    if option is not None and held.get('option') is not None:
        return option != held['option']
    return reply.strip().lower() != str(held.get('text') or '').strip().lower()


def _acted_on(conn, uid: str, question: str) -> bool:
    """Whether a session took the Task after Imprint assumed ``question``'s
    recommendation, in the Board's order of events (their hybrid logical
    clock), never by comparing devices' wall clocks: a device that imports
    the assumption moves its clock past it, so its later claim comes after
    it however far its own clock runs behind. The assumption that counts is
    the first, as the fold keeps it."""
    assumed = False
    for event in _events(conn, uid):
        data = event['data']
        if not assumed:
            assumed = event['kind'] == 'answered' and data.get('question') == question and data.get('assumed') is True
        elif event['kind'] == 'claimed':
            return True
    return False


def _landed_since_asked(conn, uid: str, question: str) -> bool:
    """Whether a system deployment follows the Question in Board event order."""
    asked = False
    for event in _events(conn, uid):
        if not asked:
            asked = event['kind'] == 'blocked' and event['id'] == question
        elif (event['kind'] == 'comment' and event['actor'] == 'system'
              and (event['data'].get('dispatch') or {}).get('outcome') == 'deployed'):
            return True
    return False


def assumers(asked: dict | None = None) -> set[str]:
    """The Dispatcher roles that assume ``asked``'s recommendation: Work any
    decision's (ADR 0256), Land a landing Question's too."""
    return {'work', 'land'} if (asked or {}).get('landing') else {'work'}


def assumed_here(workspace: str | None = None, asked: dict | None = None) -> bool:
    """Whether any device's Dispatcher, this one or a paired one, has a role
    on for the workspace that assumes ``asked``'s recommendation
    (``assumers``): without one the Question waits for the person, and
    nothing may promise a deadline. An earlier release's ``on`` counts as
    Work."""
    from ..dispatch import store as dispatch_store
    from .work import dispatching
    roles = assumers(asked)
    if roles & dispatch_store.roles(_workspace(workspace)):
        return True
    return any(d['on'] and roles & set(d['roles']) for d in dispatching(workspace))


def answer(task: str, text: str = '', *, option=None, question: str | None = None,
           actor: dict | None = None, workspace: str | None = None) -> dict:
    """The person answers a Question on ``task``: ``option`` (its number
    from 1, or its text) or their own ``text``. Unblocks the Task and leaves
    the answer as the person's Comment for its next holder. Returns
    ``{'task', 'reopened', 'follow_up'}``: when the answer differs from an
    assumption already acted on, any claim on the open Task ends so the old
    run cannot submit, work In progress or in Review goes back to Ready
    (``reopened``, also when a held Task was Ready already), and Done work
    gets a Ready Task that changes it (``follow_up``, its id)."""
    actor = _actor(actor)
    if actor['kind'] != 'user':
        raise PermissionError('Only the person answers a Question')
    stopgap_asked = None
    stopgap_reply, stopgap_option = '', None
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        state = _state(conn, uid)
        if 'release-offer' in (state.get('tags') or []) and os.environ.get('IMPRINT_DISPATCH_RUN'):
            raise PermissionError('A prerelease is the person\'s answer: refused inside a Dispatched session (ADR 0332)')
        asked = _find(state, question)
        if asked is None:
            raise ValueError(f"{state['id']} has no Question waiting for an answer")
        if asked.get('stopgap'):
            from ..dispatch.stopgaps import refuse_dispatched
            refuse_dispatched('answering a stopgap restore Question')  # the person's answer only (ADR 0331)
        held = asked.get('answer')
        if held and not held.get('assumed'):
            raise ValueError(f"That Question on {state['id']} is answered already")
        options = asked['options']
        if option not in (None, ''):
            picked = option_index(options, option)
            if picked is None:
                raise ValueError("option must be one of the Question's options (its text or its number, from 1)")
            reply = options[picked]
        else:
            reply = _redacted([_text(text, 'answer', QUESTION_CHARS)])[0]
            if not reply:
                raise ValueError('Answer with one of the options or in your own words')
            picked = option_index(options, reply)
            if picked is not None:
                reply = options[picked]
        _append(conn, uid, 'answered', {'question': asked['id'], 'answer': reply, 'option': picked,
                                        'assumed': False}, actor)
        changed = bool(held) and _differs(asked, held, picked, reply)
        acted = changed and _acted_on(conn, uid, asked['id'])
        said = f'Answer to the Question "{_short(asked["text"])}": {reply}'
        if changed:
            said += (f' (Imprint had assumed "{held["text"]}"' +
                     ('; change what was done on that assumption)' if acted else ')'))
        _append(conn, uid, 'comment', {'text': said, 'to': ['holder']}, actor)
        landed = not asked.get('landing') or _landed_since_asked(conn, uid, asked['id'])
        open_work = acted and (state['status'] not in ('done', 'cancelled')
                               or (state['status'] == 'done' and not landed))
        back = open_work and state['status'] in ('in_progress', 'review') and bool(state['acceptance']) \
            and uid not in _view(conn).features
        holder = state['holder'] if open_work else None
        if holder:
            # End the claim whatever the status: a move to Ready or Backlog keeps
            # the holder (state._moved), so a session still holding a Task the
            # person moved could submit on the superseded assumption. The person's
            # release stops a Dispatched session (ADR 0225) and frees the Task.
            released = {'claim': holder['claim']}
            if state['status'] == 'in_progress' and not back:
                released['status'] = 'ready' if state['acceptance'] else 'backlog'  # as claims.release
            _append(conn, uid, 'released', released, actor)
        if back:
            _append(conn, uid, 'moved', {'status': 'ready'}, actor)
        _project(conn, uid)
        view = _view(conn)
        shown = view.public(view.by_uid[uid])
        reopened = bool(back or holder) and shown['status'] == 'ready'
        stopgap_asked = asked if asked.get('stopgap') else None
        stopgap_reply, stopgap_option = reply, picked
    if stopgap_asked:
        from ..dispatch import stopgaps
        stopgaps.apply_answer(stopgap_asked, stopgap_reply, stopgap_option)
    _poke(shown, ['holder'], workspace)
    follow_up = None
    if acted and state['status'] == 'done' and landed:
        title = _text(f'Change "{_short(held["text"])}" to "{_short(reply)}"'[:TITLE_CHARS], 'title', TITLE_CHARS)
        made = create(
            title, project=state['project'], status='ready', priority=state['priority'],
            description=(f"{state['id']} was finished on an assumption Imprint made when nobody answered its "
                         f"Question (ADR 0256). The person has answered since.\n\n- Question: {asked['text']}\n"
                         f"- Assumed: {held['text']}\n- The person's answer: {reply}"),
            acceptance=[f"What {state['id']} did on the assumption \"{_short(held['text'])}\" follows the "
                        f"person's answer \"{_short(reply)}\" instead"],
            tags=['assumption'], feature=shown.get('feature'), blockers=[state['id']], actor=actor,
            workspace=workspace)
        follow_up = made['id']
    return {'task': shown, 'reopened': reopened, 'follow_up': follow_up}


def due(workspace: str | None = None, *, hours: float | None = None, now: float | None = None,
        landing_only: bool = False) -> list[str]:
    """The Tasks whose ``decision`` Question waited longer than the wait,
    by id: read without the write lock, so a Dispatcher pass with nothing
    due writes nothing."""
    hours = wait_hours() if hours is None else float(hours)
    if hours <= 0:
        return []
    now = time.time() if now is None else now
    with _reading(workspace) as conn:
        states = _states(conn)
    found = []
    for state in states:
        if state.get('deleted') or state.get('status') == 'cancelled':
            continue
        asked = pending(state)
        if (asked and (asked.get('landing') or (not landing_only and state['status'] != 'done'))
                and asked.get('category') == ASSUMABLE and now - asked['at'] >= hours * 3600):
            found.append(state['id'])
    return found


def assume_due(workspace: str | None = None, *, hours: float | None = None, now: float | None = None,
               landing_only: bool = False) -> list[str]:
    """Answer every ``decision`` Question nobody answered within the wait by
    its recommendation, as Imprint: the Task is unblocked for the next
    session, which goes ahead and records the Assumption. Questions of other
    categories are never assumed. Returns the Tasks' ids."""
    hours = wait_hours() if hours is None else float(hours)
    now = time.time() if now is None else now
    assumed, system = [], _actor(SYSTEM)
    for task in due(workspace, hours=hours, now=now, landing_only=landing_only):
        with _writing(workspace) as conn:
            uid = _uid(conn, task)
            state = _state(conn, uid)
            asked = pending(state)
            if (not asked or (landing_only and not asked.get('landing')) or state['status'] == 'cancelled'
                    or (state['status'] == 'done' and not asked.get('landing'))
                    or asked.get('category') != ASSUMABLE or now - asked['at'] < hours * 3600):
                continue  # answered, or asked again, since it was read
            choice = recommended(asked)
            _append(conn, uid, 'answered', {'question': asked['id'], 'answer': choice,
                                            'option': asked['recommendation'], 'assumed': True}, system)
            _append(conn, uid, 'comment', {'text': (
                f'Nobody answered the Question "{_short(asked["text"])}" within {hours:g} hours, so Imprint assumes '
                f'its recommendation: {choice}. The next session goes ahead with it and records it as an '
                'Assumption; an answer from the person that differs sends the work back.'), 'to': ['holder']}, system)
            _project(conn, uid)
        assumed.append(state['id'])
    return assumed
