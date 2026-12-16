"""What Mend decides on a Task for the person (ADR 0491).

A settlement is one write Istaryo makes as itself on a running mending's word
(``dispatch.decisions`` checks who asks and the person's switch): the change,
a ``mend_decided`` event with the reason and what the change replaced, and a
comment that says so to the Task's next holder. Every event carries
``'by': 'mend'``, so each reader names Mend and none takes it for the person.

What a mending may never do is refused here, inside the write: touch a Task a
live session holds, one the person took themselves or one that waits on a
``security``, ``data-loss`` or ``spending`` Question; undo what the person set
by hand; or settle one Task a third time for the same reason. The person's
later answer, edit or move stands over any settlement.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable

from ..sqlite_rows import fetch
from .actors import MEND, SYSTEM, _actor
from .changes import _check_blockers, _held
from .comments import _poke, mark_read
from .generations import LAST_GENERATION, _compute
from .questions import _short, pending, recommended
from .state import _set_changes
from .store import _append, _events, _project, _reading, _uid, _writing
from .validation import ASSIGNEES, CRITERION_CHARS, TEXT_CHARS, _criteria, _redacted, _text, option_index
from .view import _view

DECIDED = 'mend_decided'
# The person changed one of those decisions (``settled.change``).
CHANGED = 'mend_changed'
DECISIONS = ('settle_question', 'hand_back', 'correct_task', 'correct_blockers', 'clear_block',
             'release_follow_up', 'settle_comments', 'start_work')
# A Work session started on Mend's word (``start_work``); each counts, on whichever device it ran.
WORK_STARTED = 'mend_work_started'
# How often Mend settles one Task for one reason before it stays with the person,
# and how many Work sessions it may send one Task to.
LIMIT = 2
# The Questions Mend may settle; of an ``access`` one only an option that asks nothing of the person.
CATEGORIES = ('decision', 'access')
ENDED = ('done', 'cancelled')
# How much of a comment's id names it to a mending.
COMMENT_REF = 8
# An ``access`` option that names an act or a thing of the person's. It errs toward the person: a
# word it catches by mistake leaves the Question waiting for them, as it did before.
_PERSONS_PART = re.compile(
    r"\b(?:you|your|user|person|owner|sign(?:s|ed|ing)?[- ]?(?:in|up|on)|log(?:s|ged|ging)?[- ]?in|login|"
    r"passwords?|passphrases?|credentials?|tokens?|secrets?|(?:api|ssh|private|signing)[- ]keys?|"
    r"approv(?:e|es|ed|al|ing)|grant(?:s|ed|ing)?|permissions?|authori[sz]\w*|consent\w*|"
    r"pay(?:s|ing|ment|ments)?|buy(?:s|ing)?|purchas\w*|subscri\w*|billing|"
    r"install(?:s|ed|ing)?|plug(?:s|ged|ging)?|enrol\w*|register(?:s|ed|ing)?)\b", re.I)


@dataclass
class _Settling:
    """One settlement inside its write: what a decision reads and how it writes."""
    conn: object
    uid: str
    state: dict
    view: object
    events: list[dict]
    write: Callable[[str, dict], dict]


@dataclass
class _Settled:
    """What a decision did: ``said`` for the Task's comment, ``changed`` in a
    few words for the list of decisions, ``replaced`` for its history."""
    said: str
    changed: str
    replaced: dict
    to: tuple[str, ...] = ('holder',)
    instructions: str | None = None  # for the session an order starts


@dataclass(frozen=True)
class WorkOrder:
    """Mend's latest ``start_work`` on a Task: what the session is to do, why,
    the mending that said so, and the sessions Mend's word has started on the
    Task so far."""
    id: str
    instructions: str
    why: str
    run: str
    sessions: int

    @property
    def spent(self) -> bool:
        return self.sessions >= LIMIT


def work_order(events: list[dict]) -> WorkOrder | None:
    """The order the Task of ``events`` stands under, or None. Finished work,
    a move, block or assignment of the person's and a later decision of
    Mend's to hand the Task back each end it."""
    order, sessions = None, 0
    for event in events:
        kind, data = event['kind'], event['data']
        if kind == WORK_STARTED and event['actor'] == 'system':
            sessions += 1
        elif kind == DECIDED and event['actor'] == 'system' and data.get('decision') in ('start_work', 'hand_back'):
            order = event if data['decision'] == 'start_work' and isinstance(data.get('instructions'), str) else None
        elif (kind == 'moved' and data.get('status') in ENDED
              or event['actor'] == 'user' and kind in ('moved', 'assigned', 'blocked', 'released')):
            order = None
    if order is None:
        return None
    data = order['data']
    return WorkOrder(order['id'], data['instructions'], str(data.get('why') or ''), str(data.get('run') or ''), sessions)


def work_orders(workspace: str | None = None) -> dict[str, WorkOrder]:
    """Every Task that stands under an order, by id."""
    found = {}
    with _reading(workspace) as conn:
        if conn is None:
            return found
        rows = fetch(conn, 'SELECT tasks.id AS id, events.task AS uid, events.data AS data FROM events '
                           'JOIN tasks ON tasks.uid = events.task WHERE events.kind = ?', (DECIDED,))
        sent = {row['uid']: row['id'] for row in rows if json.loads(row['data']).get('decision') == 'start_work'}
        for uid, task in sent.items():
            if order := work_order(_events(conn, uid)):
                found[task] = order
    return found


def work_started(task: str, order: str, *, run: str, workspace: str | None = None) -> None:
    """Count a Work session that started under ``order``."""
    with _writing(workspace) as conn:
        _append(conn, _uid(conn, task), WORK_STARTED, {'order': order, 'run': run, 'by': MEND}, _actor(SYSTEM))


def session_of_order(events: list[dict], run: str) -> bool:
    """Whether the Dispatched run ``run`` was a session of an order."""
    return any(event['kind'] == WORK_STARTED and event['data'].get('run') == run for event in events)


def _put_by(events: list[dict], value: str, *, created: str, kind: str, add: str, remove: str) -> str | None:
    """Who put ``value`` on the Task and left it there: the actor's kind, or
    None when it is not there. The person adding what was there already
    makes it theirs."""
    by = None
    for event in events:
        data = event['data']
        if event['kind'] == 'created':
            by = event['actor'] if value in (data.get(created) or []) else None
        elif event['kind'] == kind:
            if value in (data.get(remove) or []):
                by = None
            if value in (data.get(add) or []) and (by is None or event['actor'] == 'user'):
                by = event['actor']
    return by


def assigned_by(events: list[dict]) -> str | None:
    """Who assigned the Task to the person, ``user``, ``agent`` or ``system``; None when nobody did."""
    return _put_by(events, 'user', created='assignees', kind='assigned', add='add', remove='remove')


def _linked_by(events: list[dict], blocker: str) -> str | None:
    return _put_by(events, blocker, created='blockers', kind='linked', add='add_blockers', remove='remove_blockers')


def settled(events: list[dict], decision: str) -> int:
    """How often Mend, on any device, made ``decision`` on this Task."""
    return sum(1 for event in events if event['kind'] == DECIDED and event['actor'] == 'system'
               and event['data'].get('decision') == decision)


def stays(events: list[dict], decision: str) -> str | None:
    """Why ``decision`` is not Mend's to make on the Task of ``events`` again:
    ``'taken back'`` by the person or past the ``'limit'``; else None."""
    if any(event['kind'] == CHANGED and event['actor'] == 'user' and event['data'].get('decision') == decision
           for event in events):
        return 'taken back'
    if settled(events, decision) >= LIMIT:
        return 'limit'
    return None


def _refuse_persons(at: _Settling, decision: str) -> None:
    """The boundary every decision keeps (ADR 0491)."""
    state, asked = at.state, pending(at.state)
    if at.uid in at.view.features:
        raise ValueError(f"{state['id']} is a Feature: its status follows its Tasks, so decide on those")
    landing = decision == 'settle_question' and state['status'] == 'done' and (asked or {}).get('landing')
    if state['status'] in ENDED and not landing:
        raise ValueError(f"{state['id']} is {state['status'].title()}: nothing on it waits for the person")
    if holder := _held(at.conn, at.uid):
        raise PermissionError(f"{state['id']} is held by {holder.get('name') or holder['session']}, who is working "
                              'on it: Mend only comments to the holder')
    if assigned_by(at.events) == 'user':
        raise PermissionError(f"The person assigned {state['id']} to themselves: it stays with them")
    if asked and asked.get('category') not in CATEGORIES:
        raise PermissionError(f"{state['id']} waits for the person's answer to a {asked.get('category')} Question: "
                              'only the person answers it, and Mend leaves the Task alone until then')
    if asked and decision not in ('settle_question', 'settle_comments'):
        raise ValueError(f"{state['id']} waits on a Question: settle that first")
    if why := stays(at.events, decision):
        raise PermissionError(f"Mend made the decision {decision} on {state['id']} {LIMIT} times already: it stays "
                              'with the person now' if why == 'limit' else
                              f"The person took the decision {decision} on {state['id']} back: it stays with them")


def keep_boundary(task: str, decision: str, *, workspace: str | None = None) -> None:
    """Raise what refuses ``decision`` on ``task`` as it stands, for a caller
    with slower checks of its own to run before the write asks again."""
    with _reading(workspace) as conn:
        uid, view = _uid(conn, task), _view(conn)
        _refuse_persons(_Settling(conn, uid, view.by_uid[uid], view, _events(conn, uid), lambda kind, data: None),
                        decision)


def _settle(task: str, decision: str, change: Callable[[_Settling], _Settled], *, why: str, run: str,
            workspace: str | None, check: Callable[[dict], None] | None) -> dict:
    """Make one decision as Mend, or raise and change nothing. ``check(state)``
    is the caller's own, run inside the write too."""
    why = _redacted([_text(why, 'reason', CRITERION_CHARS, required=True)])[0]
    system = _actor(SYSTEM)
    with _writing(workspace) as conn:
        uid = _uid(conn, task)
        view = _view(conn)
        at = _Settling(conn, uid, view.by_uid[uid], view, _events(conn, uid),
                       lambda kind, data: _append(conn, uid, kind, {**data, 'by': MEND}, system))
        _refuse_persons(at, decision)
        if check:
            check(view.public(at.state))
        did = change(at)
        at.write(DECIDED, {'decision': decision, 'why': why, 'run': run, 'changed': did.changed, 'replaced': did.replaced,
                           **({'instructions': did.instructions} if did.instructions else {})})
        at.write('comment', {'text': _text(f'{did.said}\n\nWhy: {why}', 'comment', TEXT_CHARS), 'to': list(did.to)})
        _project(conn, uid)
        view = _view(conn)
        shown = view.public(view.by_uid[uid])
    _poke(shown, list(did.to), workspace)
    return shown


def settle_question(task: str, option, *, question: str = '', why: str, run: str, workspace: str | None = None,
                    check=None) -> dict:
    """Answer the Question a Task waits on with one of its options, kept as
    an Assumption the person may still overturn (ADR 0256)."""
    def change(at: _Settling) -> _Settled:
        asked = pending(at.state)
        if not asked or (question and asked['id'] != question):
            raise ValueError(f"{at.state['id']} has no such Question waiting for an answer")
        if asked.get('stopgap') or asked['by'].get('kind') != 'agent':
            # Istaryo's own Questions are about a setting (ADR 0331) or a release (ADR 0332).
            raise PermissionError("No agent asked that Question, so it is the person's to answer")
        picked = option_index(asked['options'], option)
        if picked is None:
            raise ValueError("option must be one of the Question's options (its text or its number, from 1)")
        choice = asked['options'][picked]
        if asked['category'] == 'access' and (named := _PERSONS_PART.search(choice)):
            raise PermissionError(f'That option asks something of the person ("{named.group()}"): of an access '
                                  'Question Mend takes only an option that needs nothing from them')
        at.write('answered', {'question': asked['id'], 'answer': choice, 'option': picked, 'assumed': True,
                              'why': _redacted([why])[0]})
        return _Settled(f'Mend settled the Question "{_short(asked["text"])}" with: {choice}. The next session goes '
                        'ahead with it and records it as an Assumption; an answer from the person that differs '
                        'sends the work back.', f'"{_short(asked["text"])}" → {choice}',
                        {'question': asked['id'], 'recommended': recommended(asked)})
    return _settle(task, 'settle_question', change, why=why, run=run, workspace=workspace, check=check)


def hand_back(task: str, instructions: str, *, why: str, run: str, workspace: str | None = None, check=None) -> dict:
    """Give a Task that Istaryo or an agent assigned to the person back to
    agents with instructions for the next one. The Dispatcher counts its
    failed sessions and returned reviews from here (``guards.handed_back_at``).
    Work in Review stays there, Backlog stays Backlog, the rest is Ready."""
    instructions = _redacted([_text(instructions, 'instructions', TEXT_CHARS, required=True)])[0]

    def change(at: _Settling) -> _Settled:
        state = at.state
        if 'user' not in state['assignees']:
            raise ValueError(f"{state['id']} is not assigned to the person")
        _to_agents(at, state['status'] if state['status'] in ('backlog', 'review') else 'ready')
        return _Settled(f'Mend took the person off this Task and gave it back to agents.\n\n{instructions}',
                        'Back with agents, with instructions for the next one',
                        {'assignees': list(state['assignees']), 'status': state['status']})
    return _settle(task, 'hand_back', change, why=why, run=run, workspace=workspace, check=check)


def _to_agents(at: _Settling, status: str) -> None:
    """Take the person and a Stale claim off the Task and move it to ``status``."""
    state = at.state
    if status == 'ready' and not state['acceptance']:
        raise ValueError(f"{state['id']} has no acceptance criteria: correct the Task first")
    if state['holder']:  # a Stale claim: a live one was refused
        at.write('released', {'claim': state['holder']['claim']})
    if 'user' in state['assignees']:
        at.write('assigned', {'add': [], 'remove': ['user']})
    if status != state['status']:
        at.write('moved', {'status': status})
    # Istaryo's own notes that gave the person the Task are settled; agents' comments are not.
    mark_read(at.conn, [event['id'] for event in at.events if event['kind'] == 'comment' and event['actor'] == 'system'
                        and 'user' in (event['data'].get('to') or [])])


def start_work(task: str, instructions: str, *, why: str, run: str, workspace: str | None = None, check=None) -> dict:
    """Send a Task that needs work to a Work session, with what the mending
    found as its instructions (ADR 0496). The Dispatcher starts the session
    (``dispatch.mend_work``); this only makes the Task Ready for it. What the
    person has not scheduled, Backlog, stays theirs."""
    instructions = _redacted([_text(instructions, 'instructions', TEXT_CHARS, required=True)])[0]

    def change(at: _Settling) -> _Settled:
        state = at.state
        if state['status'] == 'backlog':
            raise PermissionError(f"{state['id']} is in Backlog: the person decides when its work starts")
        if state['blocked']:
            raise ValueError(f"{state['id']} is marked Blocked: decide clear_block first, if its reason is over")
        if waits := [at.view.by_uid[uid]['id'] for uid in state['blockers']
                     if uid in at.view.by_uid and at.view.by_uid[uid]['status'] != 'done']:
            raise ValueError(f"{state['id']} waits for {', '.join(waits)}: no session takes it before that is done")
        if sum(1 for event in at.events if event['kind'] == WORK_STARTED) >= LIMIT:
            raise PermissionError(f"Mend sent {state['id']} to {LIMIT} Work sessions already: it stays with the person now")
        _to_agents(at, 'ready')
        return _Settled(f'Mend sent this Task to a Work session.\n\n{instructions}',
                        'Sent to a Work session, with what it is to do',
                        {'assignees': list(state['assignees']), 'status': state['status']}, instructions=instructions)
    return _settle(task, 'start_work', change, why=why, run=run, workspace=workspace, check=check)


def _persons_again(events: list[dict], field: str) -> bool:
    """Whether the person edited ``field`` after Mend did: their text stands."""
    mended = False
    for event in events:
        if event['kind'] == 'edited' and field in event['data']:
            if mended and event['actor'] == 'user':
                return True
            mended = mended or (event['actor'] == 'system' and event['data'].get('by') == MEND)
    return False


_FIELDS = {'description': 'description', 'acceptance': 'acceptance criteria'}


def correct_task(task: str, *, description: str | None = None, acceptance: list[str] | None = None, why: str,
                 run: str, workspace: str | None = None, check=None) -> dict:
    """Replace a Task's description, its acceptance criteria or both. What
    they said before stays in the Task's history."""
    fields: dict = {}
    if description is not None:
        fields['description'] = _redacted([_text(description, 'description', TEXT_CHARS, required=True)])[0]
    if acceptance is not None:
        fields['acceptance'] = _redacted(_criteria(acceptance))
        if not fields['acceptance']:
            raise ValueError('A correction leaves at least one acceptance criterion')
    if not fields:
        raise ValueError('Give the corrected description, the acceptance criteria or both')

    def change(at: _Settling) -> _Settled:
        state = at.state
        wanted = {field: value for field, value in fields.items() if value != state[field]}
        if not wanted:
            raise ValueError(f"{state['id']} says that already")
        if 'acceptance' in wanted and state['status'] == 'review':
            raise PermissionError(f"{state['id']} is in Review: its work is judged by the criteria it was done for")
        if again := [_FIELDS[field] for field in wanted if _persons_again(at.events, field)]:
            raise PermissionError(f"The person edited the {' and the '.join(again)} of {state['id']} after Mend did: "
                                  'their text stands')
        replaced = {field: state[field] for field in wanted}
        if 'description' in wanted and state['appended']:
            replaced['appended'] = list(state['appended'])  # a new description takes their place
        at.write('edited', wanted)
        what = ' and '.join(_FIELDS[field] for field in wanted)
        return _Settled(f"Mend corrected this Task's {what}. What stood there before is in the Task's history.",
                        f'Corrected its {what}', replaced)
    return _settle(task, 'correct_task', change, why=why, run=run, workspace=workspace, check=check)


def correct_blockers(task: str, *, add=(), remove=(), why: str, run: str, workspace: str | None = None,
                     check=None) -> dict:
    """Add the Tasks this one really waits for and remove those it does not.
    A Blocker the person linked stays."""
    if not add and not remove:
        raise ValueError('Name the Blockers to add or remove')

    def change(at: _Settling) -> _Settled:
        state, ids = at.state, {uid: other['id'] for uid, other in at.view.by_uid.items()}
        added = [_uid(at.conn, ref) for ref in add]
        removed = [_uid(at.conn, ref) for ref in remove]
        for uid in removed:
            if uid not in state['blockers']:
                raise ValueError(f"{ids[uid]} is not a Blocker of {state['id']}")
            if _linked_by(at.events, uid) == 'user':
                raise PermissionError(f"The person linked {ids[uid]} as a Blocker of {state['id']}: only they take it off")
        if there := [ids[uid] for uid in added if uid in state['blockers']]:
            raise ValueError(f"{', '.join(there)} already blocks {state['id']}")
        _check_blockers(at.conn, at.uid, _set_changes(state['blockers'], {'add': added, 'remove': removed}))
        at.write('linked', {'add_blockers': added, 'remove_blockers': removed})
        did = [f"{verb} {', '.join(ids[uid] for uid in uids)}"
               for verb, uids in (('added', added), ('removed', removed)) if uids]
        return _Settled(f"Mend corrected this Task's Blockers: {' and '.join(did)}.",
                        f"Blockers: {' and '.join(did)}",
                        {'blockers': [ids.get(uid, uid) for uid in state['blockers']]})
    return _settle(task, 'correct_blockers', change, why=why, run=run, workspace=workspace, check=check)


def clear_block(task: str, *, why: str, run: str, workspace: str | None = None, check=None) -> dict:
    """Take off a Blocked mark that no longer holds. One the person set stays."""
    def change(at: _Settling) -> _Settled:
        blocked = at.state['blocked']
        if not blocked:
            raise ValueError(f"{at.state['id']} has no Blocked mark")
        if (blocked.get('by') or {}).get('kind') == 'user':
            raise PermissionError(f"The person marked {at.state['id']} Blocked: only they take the mark off")
        at.write('unblocked', {})
        return _Settled(f'Mend took off the Blocked mark "{_short(blocked["reason"])}".',
                        f'No longer Blocked: "{_short(blocked["reason"])}"', {'blocked': blocked['reason']})
    return _settle(task, 'clear_block', change, why=why, run=run, workspace=workspace, check=check)


def release_follow_up(task: str, *, why: str, run: str, workspace: str | None = None, check=None) -> dict:
    """Let the Dispatcher take a follow-up of a follow-up (Generation 2, ADR
    0259). The Task becomes Generation 1, so what its own sessions create
    waits again; ``generations._compute`` reads this event."""
    def change(at: _Settling) -> _Settled:
        generation = _compute(at.conn)[0].get(at.uid, 0)
        if generation < LAST_GENERATION:
            raise ValueError(f"{at.state['id']} does not wait for that: it is Generation {generation}")
        return _Settled('Mend let the Dispatcher take this follow-up of a follow-up.',
                        'The Dispatcher may take this follow-up', {'generation': generation})
    return _settle(task, 'release_follow_up', change, why=why, run=run, workspace=workspace, check=check)


def settle_comments(task: str, comments: list[str], *, reply: str = '', why: str, run: str,
                    workspace: str | None = None, check=None) -> dict:
    """Take comments to the person off their list: answered with ``reply``,
    which reaches whoever wrote them, or, without one, as information only."""
    if not comments:
        raise ValueError('Name the comments to settle')
    reply = _redacted([_text(reply, 'reply', TEXT_CHARS)])[0]

    def change(at: _Settling) -> _Settled:
        asked = {event['id']: event for event in at.events if event['kind'] == 'comment'
                 and event['actor'] in ('agent', 'system') and 'user' in (event['data'].get('to') or [])}
        named = {}
        for ref in comments:
            found = [event for key, event in asked.items() if len(ref) >= COMMENT_REF and key.startswith(ref)]
            if len(found) != 1:
                raise ValueError(f"No comment to the person on {at.state['id']} with the id {ref!r}")
            named[found[0]['id']] = found[0]
        if not mark_read(at.conn, list(named)):
            raise ValueError('The person has read those already')
        authors = dict.fromkeys(event['agent'].lower() for event in named.values() if event['agent'])
        quoted = '; '.join(f'"{_short(event["data"].get("text", ""))}"' for event in named.values())
        said = (f'{reply}\n\nMend answered for the person: {quoted}' if reply
                else f'Mend took this as information only, for nobody to act on: {quoted}')
        count = 'A comment' if len(named) == 1 else f'{len(named)} comments'
        return _Settled(said, f"{count} to you {'answered' if reply else 'taken as information only'}",
                        {'comments': list(named)},
                        tuple(['holder', *authors][:ASSIGNEES]) if reply else ('holder',))
    return _settle(task, 'settle_comments', change, why=why, run=run, workspace=workspace, check=check)
