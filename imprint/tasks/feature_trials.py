"""A Feature pair shares one advisory result, including a clean merge (ADR 0464)."""
from __future__ import annotations

import json
from dataclasses import dataclass

from .actors import SYSTEM, _actor
from .feature_branches import enabled, is_feature_branch
from .store import _append, _project, _reading, _writing
from .text import one_line
from .view import _view
from .work import _project_base


def _open(state: dict, project: str) -> dict | None:
    # A Feature with all children Done is still open until its branch lands.
    entry = (state.get('branches') or {}).get(project) or {}
    branch = entry.get('branch')
    if (state['status'] != 'cancelled' and entry.get('mode') == 'branch'
            and entry.get('landing') != 'landed' and is_feature_branch(branch)
            and branch.startswith(f"feature/{state['id'][2:]}-") and _project_base(entry.get('base'))):
        return entry
    return None


@dataclass
class Branch:
    uid: str
    name: str
    base: str
    commits: dict[str, str]  # commit Land published -> Task uid
    trials: dict[str, dict]  # other Feature uid -> previous result


def branches(project: str, workspace: str) -> list[Branch]:
    """Take a single Board snapshot before any Git work."""
    with _reading(workspace) as conn:
        view = _view(conn)
    found = []
    for uid in sorted(view.features):
        state = view.by_uid[uid]
        entry = _open(state, project)
        if entry:
            commits = {commit: child['uid'] for child in view.tasks_of.get(uid, ())
                       if child['project'] == project
                       and isinstance(commit := (child.get('landing_commit') or {}).get('commit'), str)}
            found.append(Branch(uid, entry['branch'], entry['base'], commits,
                                state.get('_trials', {}).get(project, {})))
    return found


def record(workspace: str, results: list[tuple[Branch, dict]]) -> None:
    """One edit per pair, on the lower uid. Discard observations overtaken during Git work."""
    if not results:
        return
    with _writing(workspace) as conn:
        view = _view(conn)
        changed = set()
        actor = _actor(SYSTEM)
        for owner, trial in results:
            if not _matches(view, owner.uid, trial):
                continue
            project, peer = trial['project'], trial['peer']
            current = view.by_uid[owner.uid].get('_trials', {}).get(project, {}).get(peer)
            if current != owner.trials.get(peer):
                continue
            _append(conn, owner.uid, 'edited', {'feature_trial': trial}, actor)
            changed.add(owner.uid)
        for uid in changed:
            _project(conn, uid)


def apply(state: dict, trial: dict) -> None:
    """Fold one system observation per repository and peer in Board event order."""
    if not isinstance(trial, dict) or not all(isinstance(trial.get(k), str) and trial[k] for k in ('project', 'peer')):
        return
    for key in ('branches', 'tips', 'files', 'tasks'):
        values = trial.get(key)
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            return
    if len(trial['branches']) != 2 or len(trial['tips']) != 2 or state['uid'] >= trial['peer']:
        return
    state.setdefault('_trials', {}).setdefault(trial['project'], {})[trial['peer']] = trial


def _matches(view, uid: str, trial: dict) -> bool:
    for feature, branch in zip((uid, trial['peer']), trial['branches']):
        if feature not in view.features:
            return False
        entry = _open(view.by_uid[feature], trial['project'])
        if not entry or entry['branch'] != branch:
            return False
    return True


def warnings(view) -> dict[str, list[dict]]:
    """Project both sides together. Landing, cancellation and opt-out clear both immediately."""
    found = {}
    for uid in sorted(view.features):
        for peers in view.by_uid[uid].get('_trials', {}).values():
            for peer, trial in peers.items():
                if not trial['files'] or not _matches(view, uid, trial):
                    continue
                if not found and not enabled():
                    return {}
                tasks = sorted(task for key in trial['tasks'] if (task := view.id(key)))
                for here, other in ((uid, peer), (peer, uid)):
                    found.setdefault(here, []).append({
                        'project': trial['project'], 'feature': view.id(other),
                        'files': trial['files'], 'tasks': tasks,
                    })
    return found


def lines(state: dict) -> list[str]:
    """File names are data, including any line breaks they contain."""
    result = []
    for row in state.get('branch_warnings', ()):
        files = ', '.join(json.dumps(name, ensure_ascii=False) for name in row['files'])
        tasks = ', '.join(row['tasks'])
        result.append(f"Possible merge conflict with {row['feature']} in {one_line(row['project'])} "
                      "(advisory only). "
                      f"Files: {files}." + (f" Tasks: {tasks}." if tasks else ''))
    return result
