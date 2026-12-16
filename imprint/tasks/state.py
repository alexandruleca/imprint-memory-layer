"""A Task's state, computed from its events in clock order (ADR 0209). Each kind of event changes the
state it is applied to; for a field the last edit wins, appended text and comments accumulate. Rules
are checked when a change is made, not here: an event from a paired device is applied as written."""

from __future__ import annotations

from .actors import MEND, _who


def _created(state: dict | None, event: dict) -> dict:
    data = event['data']
    assignees = list(data.get('assignees', []))
    state = {
        'uid': event['task'], 'id': data['id'], 'title': data['title'],
        'description': data.get('description', ''), 'appended': [], 'project': data['project'],
        'status': data.get('status', 'backlog'), 'priority': data.get('priority', 'P2'), 'position': None,
        'acceptance': list(data.get('acceptance', [])), 'tags': list(data.get('tags', [])),
        'assignees': assignees, 'feature': data.get('feature'),
        'kind': data.get('kind', 'task'), 'platform': data.get('platform'),
        'blockers': list(data.get('blockers', [])), 'blocked': None,
        'holder': None, 'previous_holder': None, 'worked_by': None, 'lost_claims': [],
        'last_checkpoint': None, 'checkpoints': 0, 'comments': [], 'comment_count': 0,
        'created_at': event['recorded_at'], 'created_hlc': event['hlc'], 'created_by': _who(event),
        'updated_at': event['recorded_at'], 'ended_at': None, 'status_at': event['recorded_at'], 'former_ids': [],
    }
    # Needs-you versions an assigned row by when the person was last added (ADR 0370).
    if 'user' in assignees:
        state['user_assigned_at'] = event['recorded_at']
    return state


# An edited field a newer release added is not applied, nor an unknown key of a
# created event: so earlier releases ignore 'platform' (ADR 0438) and 'branches'.
_EDITABLE = ('title', 'description', 'project', 'priority', 'acceptance', 'position', 'kind', 'dispatch', 'platform')


def _edited(state: dict, event: dict) -> dict:
    from .feature_branches import merge_branches
    for field, value in event['data'].items():
        if field == 'dispatch' and (event.get('actor') != 'user' or not isinstance(value, bool)):
            continue  # only the person lets the Dispatcher work a Feature, whatever a device sends (ADR 0258)
        if field == 'branch_default' and event['actor'] == 'system' and value in ('branch', 'per-task'):
            state.setdefault('branch_default', value)
            continue
        if field == 'feature_trial' and event['actor'] == 'system':
            from .feature_trials import apply
            apply(state, value)
            continue
        if field == 'branches':
            # Per-project Feature branch state; person-only mode/pause (Feature branches ADR).
            state['branches'] = merge_branches(state.get('branches'), value, actor=event.get('actor') or '')
            continue
        if field in _EDITABLE:
            state[field] = value
            if field == 'description':
                state['appended'] = []  # A replacement was written seeing what was appended before it.
    return state


def _appended(state: dict, event: dict) -> dict:
    state['appended'].append(event['data']['text'])
    return state


def _short(holder: dict) -> dict:
    return {key: holder[key] for key in ('session', 'name', 'client', 'device', 'since') if key in holder}


def _end_claim(state: dict) -> None:
    holder = state['holder']
    if holder:
        state['worked_by'] = holder['session']
        state['previous_holder'] = _short(holder)
        state['holder'] = None


def _moved(state: dict, event: dict) -> dict:
    status = event['data']['status']
    if status in ('review', 'done', 'cancelled'):
        if state['holder']:
            _end_claim(state)
        elif status == 'review' and event['actor'] == 'agent':
            state['worked_by'] = event['session']
    if status == 'review' and event['actor'] == 'agent':
        # The session that hands the work in counts as having done it too, even
        # when another session held the claim (a Dispatched worker that never
        # took the Dispatcher's claim over), so it cannot also mark it Done.
        state['submitted_by'] = event['session']
    if status in ('done', 'cancelled') and state['status'] not in ('done', 'cancelled'):
        state['ended_at'] = event['recorded_at']
    elif status not in ('done', 'cancelled'):
        state['ended_at'] = None
    if status != state['status']:
        state['status_at'] = event['recorded_at']
    state['status'] = status
    if 'position' in event['data']:
        state['position'] = event['data']['position']
    return state


def _set_changes(values: list, data: dict) -> list:
    values = [v for v in values if v not in data.get('remove', [])]
    return values + [v for v in data.get('add', []) if v not in values]


def _tagged(state: dict, event: dict) -> dict:
    state['tags'] = _set_changes(state['tags'], event['data'])
    return state


def _assigned(state: dict, event: dict) -> dict:
    state['assignees'] = _set_changes(state['assignees'], event['data'])
    # Last time the person was added: Needs-you dismissal version (ADR 0370).
    if 'user' in (event['data'].get('add') or []):
        state['user_assigned_at'] = event['recorded_at']
    elif 'user' not in state['assignees']:
        state.pop('user_assigned_at', None)
    return state


def _linked(state: dict, event: dict) -> dict:
    data = event['data']
    if 'feature' in data:
        state['feature'] = data['feature']
    state['blockers'] = _set_changes(state['blockers'], {'add': data.get('add_blockers', []),
                                                         'remove': data.get('remove_blockers', [])})
    return state


def _blocked(state: dict, event: dict) -> dict:
    data = event['data']
    state['blocked'] = {'reason': data['reason'], 'by': _who(event), 'at': event['recorded_at']}
    question = data.get('question')
    if isinstance(question, dict) and isinstance(question.get('options'), list):
        # A Question (ADR 0256): the Blocked mark's text, its options, the recommended one and its category.
        asked = {'id': event['id'], 'text': data['reason'], 'options': list(question['options']),
                 'recommendation': question.get('recommendation'), 'category': question.get('category'),
                 'by': _who(event), 'at': event['recorded_at'], 'answer': None}
        if question.get('stopgap'):
            asked['stopgap'] = question['stopgap']
        if (state['holder'] or {}).get('landing') and state['holder']['session'] == event['session']:
            asked['landing'] = True
        state['blocked']['question'] = asked['id']
        state['questions'] = [*state.get('questions', []), asked]
    return state


def _answered(state: dict, event: dict) -> dict:
    """The person's answer to a Question, or Imprint's assumption of its
    recommendation once its wait is over (ADR 0256), or Mend's choice of an
    option (ADR 0488). An assumption applies only to an unanswered
    ``decision`` Question, or an ``access`` one when Mend made it, whatever
    a device sends; the person's first answer stands, and replaces an
    assumption, which is kept beside it."""
    data = event['data']
    question = next((q for q in state.get('questions', []) if q['id'] == data.get('question')), None)
    if question is None:
        return state
    assumed = data.get('assumed') is True
    mend = event['actor'] == 'system' and data.get('by') == MEND
    held = question.get('answer')
    if assumed and (held or question.get('category') not in (('decision', 'access') if mend else ('decision',))):
        return state
    if held and not held.get('assumed'):
        return state
    if held:
        question['assumption'] = held
    question['answer'] = {'text': data.get('answer', ''), 'option': data.get('option'), 'assumed': assumed,
                          'by': _who(event), 'at': event['recorded_at']}
    if assumed and mend:
        question['answer']['why'] = data.get('why') or ''  # only Mend's choices carry a reason
    if (state.get('blocked') or {}).get('question') == question['id']:
        state['blocked'] = None
    return state


def _unblocked(state: dict, event: dict) -> dict:
    state['blocked'] = None
    return state


def _claimed(state: dict, event: dict) -> dict:
    """A claim takes a free Task, or replaces the claim it names (a Stale
    holder's, which is then told, or its own after a restart, which is not).
    Any other claim lost: of two made on two devices before they synced, the
    earlier one holds."""
    data, holder = event['data'], state['holder']
    if holder and data.get('replaces') != holder['claim']:
        state['lost_claims'].append({'claim': event['id'], 'session': event['session'], 'name': event['agent'],
                                     'client': event['client'], 'device': event['device'],
                                     'at': event['recorded_at'], 'to': _short(holder)})
        return state
    if holder:
        state['previous_holder'] = _short(holder)
        if data.get('token_hash') != holder.get('token_hash') and event['session'] != holder['session']:
            # Another session took a Stale claim over: its holder is told (ADR 0317).
            state.setdefault('taken_over', []).append({
                'claim': holder['claim'], 'session': holder['session'], 'at': event['recorded_at'],
                'why': data.get('stale'), 'by': {'session': event['session'], 'name': event['agent'],
                                                 'client': event['client'], 'device': event['device']}})
    state['holder'] = {'claim': event['id'], 'session': event['session'], 'name': event['agent'],
                       'client': event['client'], 'device': event['device'], 'since': event['recorded_at'],
                       'token_hash': data.get('token_hash'), 'progress_at': event['recorded_at']}
    if data.get('landing'):
        state['holder']['landing'] = True
    if state['status'] in ('backlog', 'ready'):
        state['status'], state['status_at'] = 'in_progress', event['recorded_at']
    return state


def _released(state: dict, event: dict) -> dict:
    holder = state['holder']
    if holder and holder['claim'] == event['data'].get('claim'):
        state['previous_holder'] = _short(holder)
        state['holder'] = None
        if event['data'].get('status') and event['data']['status'] != state['status']:
            state['status'], state['status_at'] = event['data']['status'], event['recorded_at']
        if event['actor'] == 'system' and event['data'].get('ready_at') is not None and _can_promote(state):
            state['ready_to_go'] = {'id': event['id'], 'at': event['data']['ready_at']}
    return state


def _can_promote(state: dict) -> bool:
    return (state['status'] == 'backlog' and bool(state['acceptance']) and not state['blocked']
            and not state['holder'] and state['kind'] != 'feature' and 'user' not in state['assignees'])


def _refinement_promoted(state: dict, event: dict) -> dict:
    # Recheck the exact mark on replay: another device may sync a timely objection later.
    mark = state.get('ready_to_go')
    if (event['actor'] == 'system' and mark and mark['id'] == event['data'].get('mark')
            and event['recorded_at'] >= mark['at'] and _can_promote(state)):
        return _moved(state, {**event, 'data': {'status': 'ready'}})
    return state


def _checkpoint(state: dict, event: dict) -> dict:
    if not event['data'].get('landing'):
        state['last_checkpoint'] = {**event['data'], 'by': _who(event), 'at': event['recorded_at']}
    state['checkpoints'] += 1
    return state


COMMENTS_KEPT = 20


def _commented(state: dict, event: dict) -> dict:
    comment = {'id': event['id'], 'text': event['data']['text'], 'to': list(event['data'].get('to', [])),
               'by': _who(event), 'at': event['recorded_at']}
    state['comments'] = (state['comments'] + [comment])[-COMMENTS_KEPT:]
    state['comment_count'] += 1
    tag = event['data'].get('dispatch')
    if event['actor'] == 'system' and isinstance(tag, dict) and (tag.get('role'), tag.get('outcome')) == ('land', 'deployed'):
        if isinstance(tag.get('landing'), dict):
            state['landing_commit'] = tag['landing']
            state['_landing_at'] = event['recorded_at']
    return state


def _renamed(state: dict, event: dict) -> dict:
    """Every device that noticed the clash records the same new id; the
    second record changes nothing."""
    new = event['data'].get('id')
    if new and new != state['id']:
        state['former_ids'] = [*state.get('former_ids', []), state['id']]
        state['id'] = new
    return state


_APPLY = {'renamed': _renamed, 'created': _created, 'comment': _commented, 'claimed': _claimed, 'released': _released, 'checkpoint': _checkpoint, 'edited': _edited, 'appended': _appended, 'moved': _moved, 'tagged': _tagged,
          'assigned': _assigned, 'linked': _linked, 'blocked': _blocked, 'unblocked': _unblocked,
          'answered': _answered, 'refinement_promoted': _refinement_promoted}


def _fold(events: list[dict]) -> dict:
    tombstone = next((event for event in events if event['kind'] == 'deleted'), None)
    if tombstone is not None:  # Nothing else applies, and the other events lost their content.
        return {'uid': tombstone['task'], 'id': tombstone['data'].get('id'), 'deleted': True,
                'deleted_at': tombstone['recorded_at'], 'updated_at': tombstone['recorded_at']}
    state = None
    for event in events:
        apply = _APPLY.get(event['kind'])
        if apply is None or (state is None and event['kind'] != 'created'):
            continue  # A kind from a newer release, or an event before its Task's creation arrived.
        mark = state.get('ready_to_go') if state else None
        if (mark and event['actor'] == 'user' and event['recorded_at'] <= mark['at']
                and event['kind'] in ('comment', 'edited', 'appended', 'tagged', 'assigned', 'linked')):
            state.pop('ready_to_go')
        state = apply(state, event)
        if state.get('ready_to_go') and (event['kind'] == 'moved' or not _can_promote(state)):
            state.pop('ready_to_go')
        state['updated_at'] = max(state['updated_at'], event['recorded_at'])
        holder = state['holder']
        if holder and event['session'] == holder['session']:  # Anything the holder writes is progress.
            holder['progress_at'] = max(holder['progress_at'], event['recorded_at'])
    if state is None:
        raise LookupError('task has no created event')
    return state
