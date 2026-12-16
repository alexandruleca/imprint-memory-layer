"""A Feature's branch, base, mode, pause and landing state per repository (Feature branches).

Board events carry a ``branches`` map on the Feature: each project name holds
``branch``, ``base``, ``mode`` (``branch`` or ``per-task``), ``paused`` and
``landing`` (``open``, ``review``, ``queued``, ``landed``, ``returned``).
Edits merge per project and per field so two devices that change different
fields end with both. Only the person sets ``mode`` and ``paused``; devices
and agents may record the branch, its base and where landing stands.
"""

from __future__ import annotations

from .actors import SYSTEM, USER, _actor
from .changes import _change, _is_feature
from .store import _reading, _uid
from .validation import _project_name
from .view import _view, get

SETTING = 'dispatch.feature_branches'

MODES = ('branch', 'per-task')
LANDINGS = ('open', 'review', 'queued', 'landed', 'returned')
PERSON_FIELDS = frozenset({'mode', 'paused'})
RECORD_FIELDS = frozenset({'branch', 'base', 'landing'})
BRANCH_FIELDS = PERSON_FIELDS | RECORD_FIELDS

FEATURE_PREFIX = 'feature/'


def enabled() -> bool:
    """Whether Feature branches are on for this device (off by default)."""
    from ..config_schema import resolve
    return bool(resolve(SETTING)[0])


def is_feature_branch(branch: str | None) -> bool:
    return bool(branch) and branch.startswith(FEATURE_PREFIX)


def _started(state: dict) -> bool:
    """Whether a Task of a Feature has already been worked (claim, progress or past Ready)."""
    if state.get('status') in ('in_progress', 'review', 'done'):
        return True
    if state.get('holder') or state.get('previous_holder') or state.get('worked_by'):
        return True
    return int(state.get('checkpoints') or 0) > 0


def feature_has_started(feature: str | dict, workspace: str | None = None) -> bool:
    """Whether any Task of the Feature has started."""
    state = feature if isinstance(feature, dict) else get(feature, workspace=workspace)
    if state.get('kind') != 'feature':
        return False
    with _reading(workspace) as conn:
        view = _view(conn)
        uid = state.get('uid') or _uid(conn, state['id'])
        children = view.tasks_of.get(uid, [])
    return any(_started(child) for child in children)


def repo_entry(feature: str | dict, project: str) -> dict:
    """The Feature's recorded state for one project, or an empty dict."""
    state = feature if isinstance(feature, dict) else get(feature)
    project = _project_name(project)
    entry = (state.get('branches') or {}).get(project) or {}
    return {key: entry[key] for key in BRANCH_FIELDS if key in entry}


def inferred_mode(feature: str | dict, project: str, workspace: str | None = None) -> str:
    """The mode Land and later Tasks use: recorded, else grandfathered, else branch when the setting is on."""
    if not enabled():
        return 'per-task'
    entry = repo_entry(feature, project)
    if entry.get('mode') in MODES:
        return entry['mode']
    return 'per-task' if feature_has_started(feature, workspace=workspace) else 'branch'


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
    if not name or len(name) > 256 or '\n' in name or '\0' in name:
        raise ValueError('branch is a non-empty git branch name of at most 256 characters')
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
        for key, value in fields.items():
            if key not in BRANCH_FIELDS:
                continue
            if key in PERSON_FIELDS and actor != 'user':
                continue  # only the person opts out or pauses, whatever a device sends
            entry[key] = value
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


def ensure_mode(feature: str, project: str, *, workspace: str | None = None) -> dict:
    """Record the Feature's mode for a project when unset: per-task if it already started, else branch."""
    if not enabled():
        return get(feature, workspace=workspace)
    project = _project_name(project)
    state = get(feature, workspace=workspace)
    if state.get('kind') != 'feature':
        raise ValueError(f"{state['id']} is not a Feature")
    if (state.get('branches') or {}).get(project, {}).get('mode') in MODES:
        return state
    mode = 'per-task' if feature_has_started(state, workspace=workspace) else 'branch'
    return set_mode(feature, project, mode, actor=USER, workspace=workspace)


def set_mode(feature: str, project: str, mode: str, *, actor: dict | None = None,
             workspace: str | None = None) -> dict:
    """Opt a Feature out (``per-task``) or back to a Feature branch (``branch``). Only the person."""
    actor = _actor(actor)
    if actor.get('kind', 'user') != 'user':
        raise PermissionError('Only the person opts a Feature out of Feature branches, or back in')
    project = _project_name(project)
    mode = _clean_mode(mode)

    def check(conn, uid, state):
        if state.get('kind') != 'feature' and not _is_feature(conn, uid):
            raise ValueError(f"{state['id']} is not a Feature")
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
