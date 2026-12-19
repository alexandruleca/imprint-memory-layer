"""What waits for the person, one row per reason (ADR 0241).

The dashboard's Needs-you list on Home and the Board: comments agents (or
Imprint) addressed to the person, Tasks no paired device will review,
Tasks assigned to the person, follow-ups of follow-ups that dispatched
work fed (Generation 2, ADRs 0227, 0259), Stale
Tasks whose work is on another device, Blocker cycles and Blockers whose
commits have yet to reach the base, Symptoms such as a recorded Dispatcher
switch-off, the Mend digest of each ended day (ADR 0315), agents
waiting for the person's answer on the Agents page, and Questions agents
asked on Tasks, answered right in the list, with those
Imprint answered by their recommendation, which the person may still
change (ADR 0256), and agents' requests to approve a project folder for
a workspace, approved or declined right in the list (ADR 0386).

A row stays until its reason ends or the person dismisses it, and nothing
of a Cancelled Task waits (ADR 0265). A Done Task waits only while its work
has not landed: Needs you's Waiting to land group (ADR 0288). Dismissing a
comment marks it read; dismissing any other row records a read mark for the
version of its reason (since the person was assigned, since it reached
Review, the Stale claim, the landing reason), so it reaches paired devices
(``merge.py`` exchanges the user's ``read:`` marks) and the row comes back
only when that reason starts again, not on any other change to its Task.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from hashlib import sha256

from . import config, tasks
from .page_reading import page_reading

DISMISSED = 'read:dismissed:'
REASON_CHARS = 240


# The clients whose prompts and hosted sessions name themselves; a prompt without one is Claude Code's.
CLIENTS = {'cursor': 'Cursor', 'grok': 'Grok', 'opencode': 'OpenCode'}


def _row(kind: str, key: str, task: str | None, title: str, reason: str, since: float | None,
         workspace: str, project: str | None = None) -> dict:
    return {'kind': kind, 'id': key, 'task': task, 'title': title, 'reason': reason, 'since': since,
            'workspace': workspace, 'project': project}


def _short(text: str) -> str:
    text = ' '.join((text or '').split())
    return text if len(text) <= REASON_CHARS else text[:REASON_CHARS - 1] + '…'


def _comments(workspaces: list[str]) -> list[dict]:
    found = []
    for workspace in workspaces:
        for item in tasks.user_inbox(mark=False, workspace=workspace):
            who = tasks.label(item['by']) if item.get('by', {}).get('kind') != 'system' else 'Istaryo'
            found.append(_row('comment', item['id'], item['task'], item['title'],
                              _short(f"{who} wrote to you: {item['text']}"), item['at'], workspace,
                              item.get('project')))
    return found


def _reviewed_somewhere(workspace: str) -> bool:
    """Whether a device's Dispatcher, this one or a paired one, reviews this
    workspace's Tasks (ADR 0237); an earlier release's ``on`` counts."""
    from .dispatch import store
    if 'review' in store.roles(workspace) and store.review_branches(workspace):
        return True
    return any(d['on'] and d.get('review_branches', True) and 'review' in (d.get('roles') or [])
               for d in tasks.dispatching(workspace))


def _versioned(kind: str, state: dict, version=None) -> str:
    """A row's key for one version of its reason, by default the Task's
    arrival in its status: a dismissed row returns when its reason starts
    again, not when a comment, a claim or a synced event changes the Task
    (ADR 0265)."""
    version = state['status_at'] if version is None else version
    return f"{kind}:{state['id']}:{version:.3f}" if isinstance(version, float) else f"{kind}:{state['id']}:{version}"


def _assigned_at(state: dict, workspace: str) -> float:
    """When the person was last assigned this Task: the version of its row.

    Prefer the projection field (ADR 0370). A Board written before that field
    still walks history once so dismissal keys stay correct."""
    since = state.get('user_assigned_at')
    if isinstance(since, (int, float)):
        return float(since)
    since = state['created_at']
    for event in tasks.history(state['id'], workspace=workspace):
        if event['kind'] == 'assigned' and 'user' in (event['data'].get('add') or []):
            since = event['recorded_at']
    return since


def _question(asked: dict, hours: float) -> dict:
    """What the list shows of a Question and offers to answer: ``until``,
    when its recommendation is assumed, only while a device would assume it
    (``hours`` is 0 when none would)."""
    answer = asked.get('answer') or {}
    waits = hours > 0 and asked.get('category') == 'decision' and not answer
    return {'id': asked['id'], 'text': asked['text'], 'options': asked['options'],
            'recommendation': asked.get('recommendation'), 'category': asked.get('category'),
            'assumed': answer.get('text') if answer.get('assumed') else None,
            'assumed_at': answer.get('at') if answer.get('assumed') else None,
            'until': asked['at'] + hours * 3600 if waits else None}


def _assumption_hours(workspace: str, asked: dict, memo: dict) -> float:
    """Hours until a decision's recommendation is assumed, or 0 when no
    device would assume it: only a device whose Dispatcher has Work on does,
    or Land for a landing Question (ADR 0256), so without one a decision
    waits for the person and the list promises no deadline. ``memo`` keeps
    the answer for each set of roles within one read."""
    from .tasks import questions
    roles = frozenset(questions.assumers(asked))
    if roles not in memo:
        try:
            memo[roles] = questions.wait_hours() if questions.assumed_here(workspace, asked) else 0.0
        except Exception:  # a broken setting must not empty the list
            memo[roles] = 0.0
    return memo[roles]


def _question_rows(open_states: list[dict], workspace: str) -> list[dict]:
    """A Question waiting on each Task, and one Imprint assumed after the wait
    that the person has not answered: each is answered in the list (ADR
    0256). One Mend settled is in the list of its decisions (ADR 0497)."""
    memo: dict = {}
    found = []
    for state in open_states:
        asked = tasks.pending_question(state)
        assumed = None if asked else tasks.assumption(state)
        if asked:
            hours = _assumption_hours(workspace, asked, memo)
            kind = asked['by'].get('kind')
            who = tasks.label(asked['by']) if kind == 'agent' else 'You' if kind == 'user' else 'Istaryo'
            row = _row('question', f"question:{state['id']}:{asked['id']}", state['id'], state['title'],
                       _short(f"{who} {'ask' if who == 'You' else 'asks'}: {asked['text']}"), asked['at'], workspace, state.get('project'))
            row['question'] = _question(asked, hours)
            found.append(row)
        elif assumed and 'why' not in assumed['answer']:
            row = _row('question', f"assumed:{state['id']}:{assumed['id']}", state['id'], state['title'],
                       _short(f"Nobody answered in time, so Istaryo assumed \"{assumed['answer']['text']}\" for: "
                              + assumed['text']), assumed['answer']['at'], workspace, state.get('project'))
            row['question'] = _question(assumed, 0.0)
            found.append(row)
    return found


def portable_rows(workspace: str) -> list[dict]:
    """Synced reasons only, without consulting a local Dispatcher or git."""
    with page_reading():
        found = _comments([workspace]) + _task_rows(workspace, portable=True)
        dismissed = set(_dismissed([r for r in found if r['kind'] != 'comment'], workspace))
        return sorted((r for r in found if r['id'] not in dismissed), key=lambda r: -(r['since'] or 0))


def _task_rows(workspace: str, *, portable: bool = False) -> list[dict]:
    from .dispatch import guards, store
    states = tasks.listing(workspace=workspace)
    open_states = [s for s in states if s['status'] not in ('done', 'cancelled')]
    landing_questions = [s for s in states if s['status'] == 'done'
                         and (tasks.pending_question(s) or tasks.assumption(s) or {}).get('landing')]
    found = _question_rows(open_states + landing_questions, workspace)
    found.extend(_blocker_cycle_rows(open_states, workspace))
    for state in open_states:
        if 'user' in state['assignees']:
            since = _assigned_at(state, workspace)
            found.append(_row('assigned', _versioned('assigned', state, since), state['id'], state['title'],
                              'Assigned to you.', since, workspace, state.get('project')))
    if not _reviewed_somewhere(workspace):
        for state in open_states:
            if state['status'] == 'review' and not state.get('holder') and 'user' not in state['assignees']:
                found.append(_row('review', _versioned('review', state), state['id'], state['title'],
                                  "Waiting for review, and no device's Dispatcher reviews this workspace: review it, "
                                  'or tick Review on a device.', state['status_at'], workspace, state.get('project')))
    generations = tasks.generations(workspace)
    for state in open_states:
        # A Feature's status follows its Tasks, so the person never moves one (ADR 0242).
        if state['status'] in ('ready', 'review', 'backlog') and not state.get('holder') \
                and state.get('kind') != 'feature' and 'user' not in state['assignees'] \
                and guards.waits_for_person(state['id'], generations):
            found.append(_row('fed', _versioned('fed', state), state['id'], state['title'],
                              'A Dispatched session working on a follow-up of your work made or moved it, so the '
                              'Dispatcher leaves it until you move or edit it.',
                              state['updated_at'], workspace, state.get('project')))
    for state in open_states:
        if not state.get('stale') or 'user' in state['assignees']:
            continue
        claimed = (state.get('previous_holder') or {}).get('since')  # the Stale claim: its version
        if guards.quiet_said(state, workspace):
            found.append(_row('stale', _versioned('quiet', state, claimed), state['id'], state['title'],
                              f'Stale, but held by a session still running on this device, and its work '
                              f'{guards.QUIET_WORK}: have that session push it or release the Task, or mark it '
                              'Ready for pickup.', state['updated_at'], workspace, state.get('project')))
            continue
        commit = tasks.handoff(state['id'], workspace=workspace).get('commit')
        marker = f'{commit[:12]} {guards.MISSING_WORK}' if commit else None
        if marker and any(e['kind'] == 'comment' and e['actor'] == 'system' and marker in e['data'].get('text', '')
                          for e in tasks.history(state['id'], workspace=workspace)):
            found.append(_row('stale', _versioned('stale', state, claimed), state['id'], state['title'],
                              'Stale, and its last commit is on another device: push it, or take it over there.',
                              state['updated_at'], workspace, state.get('project')))
    if portable:
        return found
    # One memo for Blockers and Waiting-to-land: each project folder (and its
    # branch listing) is resolved once per Needs-you read, never twice.
    git_memo: dict = {}
    from . import landing
    candidates = _blocker_candidates(workspace, open_states, {s['id']: s for s in states})
    # The Blocker checks below ask about these commits: landing asks git one question about
    # each, at a base commit they compare it with, which they share, and leaves the rest of
    # its answer to the background (ADR 0303).
    blocked_by: dict[str, list[dict]] = {}
    for state, asked, _ in candidates:
        for commit in asked.values():
            blocked_by.setdefault(commit, []).append(state)
    git_memo[landing.BLOCKER_COMMITS] = blocked_by
    # Done Blockers' landing answers, kept and refreshed in the background (ADR 0302):
    # a Blocker check takes them instead of asking git on every read.
    settled = landing.settled(landing.refresh(workspace, memo=git_memo))
    found += _blocker_rows(workspace, candidates, memo=git_memo, settled=settled)
    # Review-status merge refusals only; Done Tasks wait under Waiting to land (ADR 0288).
    found += _merge_rows(workspace, [s for s in open_states if s['status'] == 'review'])
    found += landing.rows(workspace, memo=git_memo)
    # Work paused while reviewed Tasks wait to land (ADR 0289): one row per gated
    # project, linking the person to Waiting to land; gone once the count drops.
    # paused → unlanded_counts → refresh hits the cache landing.rows just filled.
    if 'work' in store.roles(workspace):
        for pause in landing.paused(workspace):
            since = pause.get('since') or 0.0
            row = _row('dispatcher', f"unlanded:{workspace}:{pause['project']}:{pause['count']}",
                       None, pause['project'], pause['message'], since, workspace, pause['project'])
            # Needs-you filter `?needs=landing` shows the Waiting to land group.
            row['links'] = [{'label': 'Waiting to land', 'url': '/agents/?needs=landing#needs-you'}]
            found.append(row)
    return found


def _cyclic_components(blockers: dict[str, set[str]]) -> Iterator[set[str]]:
    """Find mutually reachable Tasks with iterative Kosaraju traversal."""
    dependents: dict[str, set[str]] = {task: set() for task in blockers}
    for task, prerequisites in blockers.items():
        for prerequisite in prerequisites:
            dependents[prerequisite].add(task)

    finished, seen = [], set()
    for task in blockers:
        visit = [(task, False)]
        while visit:
            current, expanded = visit.pop()
            if expanded:
                finished.append(current)
            elif current not in seen:
                seen.add(current)
                visit.append((current, True))
                visit.extend((blocker, False) for blocker in blockers[current] - seen)

    remaining = set(blockers)
    for task in reversed(finished):
        if task not in remaining:
            continue
        component, pending = {task}, [task]
        remaining.remove(task)
        while pending:
            connected = dependents[pending.pop()] & remaining
            component.update(connected)
            remaining.difference_update(connected)
            pending.extend(connected)
        if len(component) > 1 or task in blockers[task]:
            yield component


def _blocker_cycle_rows(open_states: list[dict], workspace: str) -> Iterator[dict]:
    """Show a stable row for each group of Tasks with circular Blocker links."""
    states = {state['id']: state for state in open_states}
    blockers = {task: set(state['blockers']) & states.keys() for task, state in states.items()}
    for members in sorted(map(sorted, _cyclic_components(blockers))):
        component = set(members)
        links = [(task, blocker) for task in members for blocker in sorted(blockers[task] & component)]
        key = sha256('\n'.join(f'{task} {blocker}' for task, blocker in links).encode()).hexdigest()[:16]
        connections = '; '.join(f'{task} waits on {blocker}' for task, blocker in links)
        task = members[0]
        # Synced dismissal keys use a letters-only prefix before the first colon.
        yield _row('blocker_cycle', f'blockercycle:{key}', task, states[task]['title'],
                   f"Circular Blocker links: {connections}. Break the circular links to resume work.",
                   None, workspace, states[task]['project'])


def _blocker_candidates(workspace: str, open_states: list[dict],
                        known: dict[str, dict]) -> list[tuple[dict, dict[str, str], dict[str, str]]]:
    """Open Tasks with Done Blockers to check: each with the commits of the
    Blockers whose row the person has not dismissed, which stays hidden until
    its reason starts again (ADR 0265), and each Blocker's row key."""
    from .dispatch import guards
    candidates = []
    for state in open_states:
        if state.get('kind') == 'feature':
            continue
        commits = guards.blocker_commits(state, workspace, known)
        if commits:
            candidates.append((state, commits, {blocker: _versioned(f'blocker:{blocker}', state) for blocker in commits}))
    keys = [f'{DISMISSED}{key}' for _, _, keyed in candidates for key in keyed.values()]
    shown = set(tasks.unseen('user', keys, workspace=workspace)) if keys else set()
    return [(state, {blocker: commit for blocker, commit in commits.items() if f'{DISMISSED}{keyed[blocker]}' in shown},
             keyed) for state, commits, keyed in candidates]


def _blocker_rows(workspace: str, candidates: list[tuple[dict, dict[str, str], dict[str, str]]],
                  *, memo: dict | None = None, settled: dict[str, bool] | None = None) -> list[dict]:
    """Done Blockers whose work has not reached their Task's base (ADR
    0254), of ``_blocker_candidates``. git runs on the device's projects: once
    per folder, base and commit for the whole list, and never over the
    network. ``memo`` is shared with Waiting-to-land in the same read."""
    from .dispatch import guards
    shared = {} if memo is None else memo
    found = []
    for state, asked, keyed in candidates:
        for blocker in guards.unlanded_blockers(state, workspace, memo=shared, commits=asked, settled=settled):
            found.append(_row('blocker', keyed[blocker], state['id'], state['title'],
                              f"Waiting for {blocker}'s work to reach this Task's base.",
                              state['updated_at'], workspace, state.get('project')))
    return found


_LINK = re.compile(r'https?://[^\s)>\]]+')
# What a passed Dispatched review writes to the person (dispatched.finish).
PASSED_NOTE = 'is ready to merge.'


def _merged_somewhere(workspace: str) -> bool:
    """Whether a device's Dispatcher, this one or a paired one, deploys or shepherds this workspace's Tasks."""
    from .dispatch import store
    if 'land' in store.roles(workspace):
        return True
    return any(d['on'] and {'land', 'deploy', 'shepherd'} & set(d.get('roles') or []) for d in tasks.dispatching(workspace))


def _merge_rows(workspace: str, in_review: list[dict]) -> list[dict]:
    """Reviewed Tasks still in Review that Deploy or the Shepherd may not
    merge, waiting for the person, with the link Imprint wrote (ADR 0270).
    Done Tasks wait under Waiting to land instead (ADR 0288)."""
    from .dispatch import deploy
    refusals = (deploy.DEFAULT_REFUSED, deploy.NO_REMOTE, deploy.NOT_HERE, deploy.TASK_BASE, deploy.BASE_GONE,
                deploy.FAILED)  # ADR 0274: a failed deploy, a Task's branch as base
    # A passed review's note waits too, when no device's Deploy or Shepherd would merge it.
    passed = () if _merged_somewhere(workspace) else (PASSED_NOTE,)
    found = []
    for state in in_review:
        note = None
        for comment in state.get('comments') or []:
            if (comment.get('by') or {}).get('kind') != 'system':
                continue
            text = comment.get('text') or ''
            if any(marker in text for marker in (*refusals, *passed)):
                note = comment
            elif text.startswith('Deployed '):
                note = None
        if note is None:
            continue
        if PASSED_NOTE in note['text']:
            reason = f"{note['text']} No device has Land on: merge it yourself."
        else:
            reason = 'Reviewed and ready to merge, but Istaryo ' + note['text'].replace('The Dispatcher on this device ', '', 1)
        row = _row('merge', f"merge:{state['id']}:{note['id']}", state['id'], state['title'], _short(reason),
                   note['at'], workspace, state.get('project'))
        row['links'] = [{'label': 'Pull request' if '/pull/' in url else 'Compare and merge', 'url': url}
                        for url in dict.fromkeys(_LINK.findall(note['text']))][:3]
        found.append(row)
    return found


def _answers(workspace: str, report: dict | None = None) -> list[dict]:
    """Agents on this device waiting for the person's answer, from the
    Agents page's live state when it reports them (``needs_answer``):
    ``report`` when the caller has it, else their pending prompts and known transcript tails."""
    try:
        from . import agents_live
        report = agents_live.answer_report() if report is None else report
    except Exception as error:  # The list must not fail because a transcript could not be read.
        print(f'[imprint] needs-you could not read the live agents: {error}', file=sys.stderr, flush=True)
        return []
    found = []
    for agent in report.get('agents', []):
        if agent.get('state') != 'needs_answer':
            continue
        activity = agent.get('activity') or {}
        question = agent.get('question') or activity.get('question') or 'It is waiting for your answer.'
        since = agent.get('since') or activity.get('since')
        task = agent.get('task') or {}
        name = agent.get('name') or agent.get('client') or 'An agent'
        title = task.get('title') or name
        if agent.get('hosted'):
            name = CLIENTS.get(str(agent.get('client') or '').removesuffix('-hosted'), 'An agent')
            title = f"{name} (hosted) in {agent.get('project') or agent.get('directory') or 'a session'}"
        row = _row('answer', f"answer:{agent['id']}:{since or 0}", task.get('id'),
                   title, _short(f"{name} asks: {question}"),
                   since, agent.get('workspace') or workspace, agent.get('project') or task.get('project'))
        if agent.get('prompts'):  # its client's prompt, which the list answers (ADR 0249)
            row['prompt'] = agent['prompts'][0]
        found.append(row)
    for prompt in report.get('prompts') or []:
        # A Claude Code or Cursor session without a running Imprint server of its own: the prompt alone.
        said = (prompt['questions'][0]['question'] if prompt.get('questions')
                else f"{prompt['tool']}: {prompt.get('description') or prompt.get('preview') or ''}")
        client = CLIENTS.get(prompt.get('client'), 'Claude Code')
        if prompt.get('hosted'):  # a session this device hosts, named by its project (ADR 0281)
            title = f"{client} (hosted) in {prompt.get('project') or prompt.get('cwd') or 'a session'}"
        else:
            title = f"{client} in {prompt.get('cwd') or 'a session'}"
        row = _row('answer', f"prompt:{prompt['id']}", None, title, _short(f'{client} asks: {said}'),
                   prompt.get('created_at'), workspace, prompt.get('project'))
        row['prompt'] = prompt
        found.append(row)
    return found


WORKSPACE_REQUEST = 'workspace:'


def _workspace_requests(workspace: str) -> list[dict]:
    """Agents' requests to approve a project folder for a workspace on this
    device (ADR 0386), each answered in the list: Approve, or Decline, which
    dismissing it does too. Device-wide, so they show whatever workspace is
    on show."""
    from . import workspace_policy
    try:
        requests = workspace_policy.use_requests()
    except Exception as error:  # the list must not fail because the policy could not be read
        print(f'[imprint] needs-you could not read workspace requests: {error}', file=sys.stderr, flush=True)
        return []
    found = []
    for request in requests:
        who = request['client'] or 'An agent'
        shared = f" It would share the folder with {', '.join(request['overlaps'])}." if request['overlaps'] else ''
        row = _row('workspace', f"{WORKSPACE_REQUEST}{request['id']}", None,
                   f"Use workspace {request['workspace']} for {request['folder']}",
                   _short(f"{who} asks to approve this folder as a root of workspace '{request['workspace']}' "
                          f"on this device and write .imprint/workspace.json there.{shared}"),
                   request['asked_at'], workspace)
        row['approval'] = request
        found.append(row)
    return found


def task_rows(workspace: str) -> list[dict]:
    """What waits for the person on the Tasks of ``workspace``, without what
    they dismissed: what Mend looks at first (``dispatch.waiting``, ADR 0494)."""
    found = [*_comments([workspace]), *_task_rows(workspace)]
    dismissed = set(_dismissed([r for r in found if r['kind'] != 'comment'], workspace))
    return [r for r in found if r['id'] not in dismissed]


def rows(workspace: str | None = None, *, live: dict | None = None) -> dict:
    """Everything waiting for the person, newest first: comments from every
    workspace, the rest from the workspace on show. ``live``: Live's report
    when the caller has just read it (``agents_live.live``)."""
    with page_reading():
        return _rows(workspace, live)


def _rows(workspace: str | None, live: dict | None) -> dict:
    active = workspace or config.get_active_workspace()
    workspaces = [active, *(w for w in config.get_known_workspaces() if w != active)]
    from .dispatch import mend_log, symptoms, waiting
    from . import board_device
    found = [*_answers(active, live), *_workspace_requests(active)]
    if board_device.enabled():
        found.extend([*_comments(workspaces), *_task_rows(active),
                      *symptoms.needs_you_rows(active), *mend_log.needs_you_rows(active)])
    # A comment is read and a workspace request declined; nothing marks them dismissed.
    dismissed = set(_dismissed([r for r in found if r['kind'] not in ('comment', 'workspace')], active))
    found = [r for r in found if r['id'] not in dismissed]
    for name in {row['workspace'] for row in found}:
        waiting.mark(found, name)
    # Escalated Waiting-to-land first (ADR 0288), then newest.
    found.sort(key=lambda r: (0 if r.get('kind') == 'landing' and r.get('escalated') else 1, -(r['since'] or 0)))
    return {'workspace': active, 'rows': found}


def beyond(rows_: list[dict], waiting_ids) -> list[dict]:
    """The rows an agents-waiting count does not already hold: an agent
    waiting for the person's answer is one of the waiting agents too, and
    counts once (ADR 0241). Waiting-to-land rows under a day old stay on the
    list but do not count on the orb or tray (ADR 0288), nor does what Mend
    looks at first (ADR 0497)."""
    waiting_ids = set(waiting_ids)
    return [r for r in rows_
            if not (r['kind'] == 'answer' and r['id'].split(':')[1] in waiting_ids)
            and not (r['kind'] == 'landing' and not r.get('escalated'))
            and (r.get('mend') or {}).get('state') != 'looking']


def entries(rows_: list[dict]) -> int:
    """How many entries the dashboard shows for these rows: one per Task of
    a workspace, and one per row without a Task (ADR 0248)."""
    return len({(r.get('workspace'), r.get('task') or r['id']) for r in rows_})


def _dismissed(rows_: list[dict], workspace: str) -> list[str]:
    keys = [f'{DISMISSED}{r["id"]}' for r in rows_]
    unseen = set(tasks.unseen('user', keys, workspace=workspace)) if keys else set()
    return [r['id'] for r, key in zip(rows_, keys) if key not in unseen]


def _checked(row_id) -> str:
    if not isinstance(row_id, str) or not row_id or len(row_id) > 200:
        raise ValueError('a row id is a short text')
    return row_id


def dismiss(row_id: str, workspace: str | None = None) -> bool:
    """Dismiss one row: a comment is marked read, an agent's workspace
    request declined; any other row is hidden until its reason starts again.
    True when it was shown."""
    return dismiss_many([row_id], workspace) == 1


def dismiss_many(row_ids: list[str], workspace: str | None = None) -> int:
    """Dismiss several rows of one workspace at once, as :func:`dismiss` does
    each: an entry of the list holding one Task's rows, or every row the
    person's filter shows. Returns how many were shown; every id is checked
    before any is dismissed. No count limit: the list grows with the Board,
    and "Dismiss all" must take every row it shows in one call (ADR 0248)."""
    active = workspace or config.get_active_workspace()
    if not isinstance(row_ids, list):
        raise ValueError('ids must be a list of row ids')
    ids = [_checked(row_id) for row_id in row_ids]
    comments = [i for i in ids if ':' not in i]  # a comment's id has no kind prefix
    requests = [i[len(WORKSPACE_REQUEST):] for i in ids if i.startswith(WORKSPACE_REQUEST)]
    others = [f'{DISMISSED}{i}' for i in ids if ':' in i and not i.startswith(WORKSPACE_REQUEST)]
    done = tasks.mark_user_read(comments, workspace=active) if comments else 0
    if others:
        done += len(tasks.take_unseen('user', others, workspace=active))
    return done + sum(_decline(request) for request in requests)


def _decline(request: str) -> bool:
    """Dismissing an agent's workspace request declines it (ADR 0386). True when it was waiting."""
    from . import workspace_policy
    try:
        workspace_policy.decline_request(request)
    except LookupError:
        return False
    return True


def dismiss_rows(rows_: list[dict]) -> int:
    """Dismiss rows of any workspaces at once, each workspace's as
    :func:`dismiss_many` does: "Dismiss all" over a list that holds comments
    from other workspaces, in one call (ADR 0248). Each row is
    ``{id, workspace}``, a missing workspace the active one. Every id and
    workspace is checked before any row is dismissed; returns how many were
    shown."""
    if not isinstance(rows_, list):
        raise ValueError('rows must be a list of {id, workspace}')
    known = set(config.get_known_workspaces())
    by_workspace: dict[str, list[str]] = {}
    for row in rows_:
        if not isinstance(row, dict):
            raise ValueError('a row is {id, workspace}')
        workspace = row.get('workspace') or config.get_active_workspace()
        if not isinstance(workspace, str) or workspace not in known:
            raise ValueError(f'Unknown workspace {workspace!r}')
        by_workspace.setdefault(workspace, []).append(_checked(row.get('id')))
    return sum(dismiss_many(ids, workspace) for workspace, ids in by_workspace.items())
