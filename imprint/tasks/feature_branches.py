"""A Feature's branch, base, mode, pause and landing state per repository (Feature branches).

Board events carry a ``branches`` map on the Feature: each project name holds
``branch``, ``base``, ``mode`` (``branch`` or ``per-task``), ``paused`` and
``landing`` (``open``, ``review``, ``queued``, ``landed``, ``returned``).
Edits merge per project and per field so two devices that change different
fields end with both. Only the person sets ``mode`` and ``paused``; devices
and agents may record the branch, its base and where landing stands.
"""

from __future__ import annotations

import json
import re
import uuid

from .actors import SYSTEM, USER, _actor
from .changes import _change, _is_feature
from .store import ID_ALPHABET, ID_LENGTH, _append, _events, _project, _reading, _uid, _writing
from .validation import _project_name
from .view import _view, get

SETTING = 'dispatch.feature_branches'

MODES = ('branch', 'per-task')
LANDINGS = ('open', 'review', 'queued', 'landed', 'returned')
PERSON_FIELDS = frozenset({'mode', 'paused'})
RECORD_FIELDS = frozenset({'branch', 'base', 'landing'})
BRANCH_FIELDS = PERSON_FIELDS | RECORD_FIELDS

# Only the managed feature/<short Task id>-<slug> namespace is reserved.
_MANAGED = re.compile(rf'feature/[{ID_ALPHABET}]{{{ID_LENGTH}}}-[a-z0-9][a-z0-9-]*')


class Moved(ValueError):
    """The Feature, its base or its branch went on while its review ran: normal on a busy project."""


def enabled() -> bool:
    """Whether Feature branches are on for this device (on by default)."""
    from ..config_schema import resolve
    return bool(resolve(SETTING)[0])


def _per_task_projects() -> set[str]:
    from ..config_schema import resolve
    return {name.strip() for name in resolve('dispatch.per_task_pr_projects')[0].split(',') if name.strip()}


def is_feature_branch(branch: str | None) -> bool:
    return isinstance(branch, str) and _MANAGED.fullmatch(branch) is not None


def _any_started(conn, children: list[dict]) -> bool:
    """Include manual starts even if the person later moved the Task back to Ready."""
    if not children:
        return False
    if any(child.get('holder') or child.get('previous_holder') or child.get('worked_by')
           or child.get('checkpoints') or child['status'] in ('in_progress', 'review', 'done')
           for child in children):
        return True
    # A manual move leaves no holder or checkpoint. Read all the children's moves in one query.
    return conn.execute(
        "SELECT 1 FROM events WHERE task IN (SELECT value FROM json_each(?)) AND kind = 'moved' "
        "AND json_extract(data, '$.status') IN ('in_progress', 'review', 'done') LIMIT 1",
        (json.dumps([child['uid'] for child in children]),)).fetchone() is not None


def feature_has_started(feature: str | dict, workspace: str | None = None) -> bool:
    """Whether any Task of the Feature has started."""
    state = feature if isinstance(feature, dict) else get(feature, workspace=workspace)
    if state.get('kind') != 'feature':
        return False
    with _reading(workspace) as conn:
        view = _view(conn)
        uid = state.get('uid') or _uid(conn, state['id'])
        return _any_started(conn, view.tasks_of.get(uid, []))


def repo_entry(feature: str | dict, project: str, *, workspace: str | None = None) -> dict:
    """The Feature's recorded state for one project, or an empty dict."""
    state = feature if isinstance(feature, dict) else get(feature, workspace=workspace)
    project = _project_name(project)
    entry = (state.get('branches') or {}).get(project) or {}
    return {key: entry[key] for key in BRANCH_FIELDS | {'verification', 'reopened_from'} if key in entry}


def inferred_mode(feature: str | dict, project: str, workspace: str | None = None) -> str:
    """The mode Land and later Tasks use: recorded, else grandfathered, else branch when the setting is on."""
    if not enabled():
        return 'per-task'
    state = feature if isinstance(feature, dict) else get(feature, workspace=workspace)
    entry = repo_entry(state, project)
    if entry.get('mode') in MODES:
        return entry['mode']
    if project in _per_task_projects():
        return 'per-task'
    if state.get('branch_default') in MODES:
        return state['branch_default']
    return 'per-task' if feature_has_started(state, workspace=workspace) else 'branch'


def lands_as_branch(feature: str | dict, project: str, workspace: str | None = None) -> bool:
    """Whether this Feature's Tasks for ``project`` must not land on the project base."""
    return inferred_mode(feature, project, workspace=workspace) == 'branch'


def blocks_task_landing(task: dict, workspace: str | None = None) -> bool:
    """Whether Land must refuse to merge this Task into the project base.

    A Feature in ``branch`` mode lands as a whole later; its Tasks never go
    onto the base alone. Older releases that ignore ``branches`` still merge
    into a Task's recorded base: when that base is the Feature branch they
    never touch the project base either.
    """
    feature_id = task.get('feature')
    if not feature_id or not enabled():
        return False
    project = task.get('project')
    if not project:
        return False
    try:
        feature = get(feature_id, workspace=workspace)
    except LookupError:
        return False
    return lands_as_branch(feature, project, workspace=workspace)


def _clean_branch(value) -> str:
    name = str(value or '').strip()
    if not is_feature_branch(name) or len(name) > 256:
        raise ValueError('Use feature/<short Task id>-<slug> for the Feature branch')
    return name


def _clean_base(value) -> str:
    name = str(value or '').strip()
    if not name or len(name) > 256 or '\n' in name or '\0' in name:
        raise ValueError('base is a non-empty git branch name of at most 256 characters')
    if is_feature_branch(name) or name.startswith('task/'):
        raise ValueError('base is the project base the Feature branch came from, never a Feature or Task branch')
    return name


def _clean_mode(value) -> str:
    mode = str(value or '').strip().lower()
    if mode not in MODES:
        raise ValueError('mode is "branch" (Feature branch) or "per-task" (each Task lands on the base)')
    return mode


def _clean_landing(value) -> str:
    landing = str(value or '').strip().lower()
    if landing not in LANDINGS:
        raise ValueError('landing is open, review, queued, landed or returned')
    return landing


def _clean_paused(value) -> bool:
    if not isinstance(value, bool):
        raise ValueError('paused is true or false')
    return value


def merge_branches(current: dict | None, update: dict, *, actor: str) -> dict:
    """Merge a ``branches`` edit into the Feature's map (per project, per field)."""
    merged = {project: dict(entry) for project, entry in (current or {}).items() if isinstance(entry, dict)}
    if not isinstance(update, dict):
        return merged
    for project, fields in update.items():
        if not isinstance(project, str) or not project or not isinstance(fields, dict):
            continue
        try:
            name = _project_name(project)
        except ValueError:
            continue
        entry = dict(merged.get(name) or {})
        if fields.get('branch') and fields['branch'] != entry.get('branch'):
            entry.pop('verification', None)
        for key, value in fields.items():
            if key == 'verification' and actor == 'system' and isinstance(value, dict):
                entry[key] = value
                continue
            if key not in BRANCH_FIELDS:
                continue
            if key == 'mode' and actor == 'system' and value in MODES:
                entry.setdefault('mode', value)  # a default never replaces an explicit choice
                continue
            if key in PERSON_FIELDS and actor != 'user':
                continue  # only the person opts out or pauses, whatever a device sends
            entry[key] = value
        # Rebuild the publication history from existing system verdicts too.
        # A Task keeps its landing when this project starts the next branch.
        proof = fields.get('verification')
        if (actor == 'system' and fields.get('landing') == 'landed' and isinstance(proof, dict)
                and proof.get('landed') and isinstance(proof.get('members'), dict)):
            published = dict(entry.get('published') or {})
            for task in proof['members']:
                published[task] = dict(branch=entry.get('branch'), base=entry.get('base'),
                                       commit=proof['landed'])
            entry['published'] = published
        merged[name] = entry
    return merged


def record(feature: str, project: str, *, branch: str | None = None, base: str | None = None,
           landing: str | None = None, actor: dict | None = None,
           workspace: str | None = None) -> dict:
    """Record the Feature's branch, base or landing state for one project."""
    project = _project_name(project)
    fields = {}
    if branch is not None:
        fields['branch'] = _clean_branch(branch)
    if base is not None:
        fields['base'] = _clean_base(base)
    if landing is not None:
        fields['landing'] = _clean_landing(landing)
    if not fields:
        raise ValueError('Nothing to record: pass branch, base or landing')

    def check(conn, uid, state):
        if state.get('kind') != 'feature' and not _is_feature(conn, uid):
            raise ValueError(f"{state['id']} is not a Feature")
    return _change(feature, 'edited', {'branches': {project: fields}}, actor or SYSTEM, workspace, check)


def verification(feature: dict, project: str, standing: str, result: dict, *, workspace: str,
                 findings=(), claim: tuple[str, str] | None = None) -> None:
    """Compare and replace one repository's complete verdict, including any new Tasks.

    A second watcher, a late verdict or a changed claim must not create another
    set of findings. Compare under the same Board lock that appends the events.
    """
    from .store import _draw_id
    from .validation import _redacted

    previous = feature['branches'][project]
    updates = {'landing': _clean_landing(standing), 'verification': dict(result)}
    if 'detail' in result:
        updates['verification']['detail'] = _redacted([result['detail']])[0]
    if not findings and all(previous.get(k) == v for k, v in updates.items()):
        return
    children = []
    handback = result['review'] == 'needs_user'
    for path, reason in findings:
        title, description, criterion = _redacted([
            f"Fix {path} after review of {feature['id']}"[:200],
            f"Combined review of {feature['id']} at {result['head']}\n{path}\n{reason}",
            f"Resolve the finding in {path} and verify the combined behavior."[:500],
        ])
        children.append(dict(title=title, description=description, project=project,
                             status='backlog' if handback else 'ready',
                             priority=feature['priority'], acceptance=[criterion],
                             tags=['feature-review'], assignees=['user'] if handback else []))

    def apply(conn, uid):
        view = _view(conn)
        current = view.public(view.by_uid[uid])
        if (current.get('branches', {}).get(project) != previous or current.get('status') == 'cancelled'
                or current.get('dispatch') is not True or current['tasks'] != feature['tasks']):
            raise Moved('The Feature changed during verification')
        if claim:
            task, session = claim
            state = view.by_uid[_uid(conn, task)]
            holder = state.get('holder') or {}
            if (state['feature'] != uid or state['status'] != 'done' or holder.get('session') != session
                    or not holder.get('landing') or 'user' in state['assignees']):
                raise ValueError('The combined review no longer holds its Task')
        if standing == 'queued' or claim:
            members = [t for t in view.tasks_of[uid] if t['project'] == project and t['status'] != 'cancelled'
                       and t['id'] not in view.by_uid[uid]['branches'][project].get('published', {})]
            if (any(t['status'] != 'done' or t.get('blocked') for t in members)
                    or {t['id']: (t.get('landing_commit') or {}).get('commit') for t in members} != result['members']):
                raise Moved('The Feature has more work')
        for child in children:
            child_id = uuid.uuid4().hex
            _append(conn, child_id, 'created', dict(child, id=_draw_id(conn), feature=uid), _actor(SYSTEM))
            _project(conn, child_id)
        return {'branches': {project: updates}}

    _change(feature['id'], 'edited', apply, SYSTEM, workspace)


def _initialize(conn, view, uid: str, project: str) -> None:
    """Choose once, in the transaction that starts the first Task, before it counts as started."""
    feature = view.by_uid[uid]
    children = view.tasks_of.get(uid, [])
    default = feature.get('branch_default')
    if default is None:
        default = 'per-task' if _any_started(conn, children) else 'branch'
    projects = {project, *(child['project'] for child in children)}
    branches = feature.get('branches') or {}
    per_task = _per_task_projects()
    missing = {name: {'mode': 'per-task' if name in per_task else default}
               for name in sorted(projects) if 'mode' not in branches.get(name, {})}
    if missing or 'branch_default' not in feature:
        _append(conn, uid, 'edited', {'branch_default': default, 'branches': missing}, _actor(SYSTEM))
        _project(conn, uid)


def starting(conn, task: dict, view=None) -> None:
    """Called under the Board write lock by both claims and manual moves."""
    if task.get('feature') and enabled():
        view = view or _view(conn)
        if task['feature'] in view.features:
            _initialize(conn, view, task['feature'], task['project'])


def ensure_mode(feature: str, project: str, *, workspace: str | None = None) -> dict:
    """Initialize a Feature from its pre-start state, preserving repository overrides."""
    if enabled():
        with _writing(workspace) as conn:
            uid = _uid(conn, feature)
            view = _view(conn)
            if uid not in view.features:
                raise ValueError(f'{feature} is not a Feature')
            _initialize(conn, view, uid, _project_name(project))
    return get(feature, workspace=workspace)


def record_manual_start(conn, task: dict, data: dict, branch: str, base: str, start: str) -> None:
    """Bind the first manual Git checkpoint to its verified base, also for older peers."""
    from .work import checkpoint_base

    uid, project = task['feature'], task['project']
    parent = _view(conn).by_uid[uid]
    entry = repo_entry(parent, project)
    if (not enabled() or parent['status'] == 'cancelled' or entry.get('mode') != 'branch'
            or entry.get('landing') == 'landed' or (entry.get('branch') or branch) != branch
            or entry.get('base', base) != base or not branch.startswith(f"feature/{parent['id'][2:]}-")):
        raise ValueError('The Feature branch changed. Read the Task again before continuing.')
    history = _events(conn, task['uid'])
    if checkpoint_base(history) or any(e['kind'] == 'checkpoint' and e['data'].get('commit') for e in history):
        raise ValueError('The Task already has Git work. Check its recorded base.')
    actor = _actor(SYSTEM)
    if not entry.get('branch') or not entry.get('base'):
        fields = dict(branch=_clean_branch(branch), base=_clean_base(base), landing='open')
        _append(conn, uid, 'edited', {'branches': {project: fields}}, actor)
        _project(conn, uid)
    # The system correction format is also read by devices predating Feature fields.
    origin = dict(text=f'Repointed the Task base to {branch} at {start}.',
                  branch=data['branch'], commit=data['commit'])
    _append(conn, task['uid'], 'checkpoint', origin, actor)


def check_checkpoint(conn, state: dict) -> None:
    """Older peers only see the recorded base. Refuse an unsafe git checkpoint atomically."""
    if not state.get('feature') or not enabled():
        return
    from .work import checkpoint_base
    feature = _view(conn).by_uid.get(state['feature'])
    if not feature:
        return
    entry = repo_entry(feature, state['project'])
    if entry.get('mode', feature.get('branch_default')) != 'branch':
        return
    history = _events(conn, state['uid'])
    # A link or project change also brings along the Task's earlier git work.
    # Its most recent progress note may not name that work.
    if not any(event['kind'] == 'checkpoint' and event['data'].get('commit') for event in history):
        return
    origin = checkpoint_base(history)
    if not origin or not is_feature_branch(origin[0]) or origin[0] != entry.get('branch'):
        raise ValueError("This Task's git checkpoints must record its Feature branch as the base. "
                         "Fetch the shared branch, include its tip in your Task branch, then push and "
                         "checkpoint the Task branch on that remote.")


def set_mode(feature: str, project: str, mode: str, *, actor: dict | None = None,
             workspace: str | None = None, before_start: bool = False) -> dict:
    """Opt a Feature out (``per-task``) or back to a Feature branch (``branch``). Only the person."""
    actor = _actor(actor)
    if actor.get('kind', 'user') != 'user':
        raise PermissionError('Only the person opts a Feature out of Feature branches, or back in')
    project = _project_name(project)
    mode = _clean_mode(mode)

    def check(conn, uid, state):
        if state.get('kind') != 'feature' and not _is_feature(conn, uid):
            raise ValueError(f"{state['id']} is not a Feature")
        # A stale dashboard tab must not change the workflow after a claim or manual start.
        if before_start and (state.get('branch_default') or _any_started(conn, _view(conn).tasks_of.get(uid, []))):
            raise ValueError('A Task has already started in this Feature.')
        if mode == 'branch' and repo_entry(state, project).get('mode') != 'branch':
            children = _view(conn).tasks_of.get(uid, [])
            if _any_started(conn, [child for child in children if child['project'] == project]):
                raise ValueError('This repository already has started Tasks. Keep landing per Task.')
    return _change(feature, 'edited', {'branches': {project: {'mode': mode}}}, actor, workspace, check)


def set_paused(feature: str, project: str, paused: bool, *, actor: dict | None = None,
               workspace: str | None = None) -> dict:
    """Pause or resume a Feature's landing for one project. Only the person."""
    actor = _actor(actor)
    if actor.get('kind', 'user') != 'user':
        raise PermissionError('Only the person pauses a Feature, or resumes it')
    project = _project_name(project)
    paused = _clean_paused(paused)

    def check(conn, uid, state):
        if state.get('kind') != 'feature' and not _is_feature(conn, uid):
            raise ValueError(f"{state['id']} is not a Feature")
    return _change(feature, 'edited', {'branches': {project: {'paused': paused}}}, actor, workspace, check)


def opt_out(feature: str, project: str, *, workspace: str | None = None) -> dict:
    """The person opts the Feature out: each Task lands on the base as before."""
    return set_mode(feature, project, 'per-task', actor=USER, workspace=workspace)


def pause(feature: str, project: str, *, workspace: str | None = None) -> dict:
    return set_paused(feature, project, True, actor=USER, workspace=workspace)


def resume(feature: str, project: str, *, workspace: str | None = None) -> dict:
    return set_paused(feature, project, False, actor=USER, workspace=workspace)


def landed(feature: dict, project: str, commit: str, run_id: str, workspace: str) -> None:
    """Record the same remote publication on the Feature and its children atomically."""
    from .comments import _dispatch_tag

    expected = feature['branches'][project]
    proof = expected['verification']
    with _writing(workspace) as conn:
        uid = _uid(conn, feature['id'])
        view = _view(conn)
        current = view.by_uid[uid]['branches'][project]
        if current.get('landing') == 'landed':
            return
        if current.get('branch') != expected['branch'] or current.get('base') != expected['base']:
            raise ValueError('The Feature changed branches after publication')
        actor = _actor(SYSTEM)
        for child in [view.by_uid[uid], *view.tasks_of[uid]]:
            if child['uid'] == uid:
                source = proof['head']
            else:
                if child['project'] != project or child['id'] not in proof['members']:
                    continue
                work = child.get('landing_commit') or {}
                if work.get('commit') != proof['members'][child['id']] or child['status'] != 'done':
                    raise ValueError('The completed Tasks changed after publication')
                source = work.get('reviewed') or proof['head']
            tag = _dispatch_tag(dict(run=run_id, role='land', outcome='deployed', started=False,
                                     landing={'reviewed': source, 'commit': commit}), actor)
            text = f"Feature {feature['id']} landed on {expected['base']} at {commit}."
            _append(conn, child['uid'], 'comment', dict(text=text, to=[], dispatch=tag), actor)
            _project(conn, child['uid'])
        result = dict(landing='landed', verification=dict(proof, landed=commit))
        _append(conn, uid, 'edited', {'branches': {project: result}}, actor)
        _project(conn, uid)
