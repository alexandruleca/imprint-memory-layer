"""Preparing reviewed work in a separate Dispatched session (ADR 0292)."""

from __future__ import annotations

import json
import os
import posixpath

from .. import adr_landing
from . import git, store, worktrees

ROLE = store.LANDING_ROLE
READY = 'Ready for Land'


def plan(base: str, target: str, work: str, stacked: list[str], own: list[dict],
         *, merge: str | None = None, pr_head: str | None = None,
         pr_tip: str | None = None, prefix: int = 0) -> dict:
    return {'base': base, 'target': git_oid(target), 'work': git_oid(work), 'stacked': stacked,
            'picks': [git_oid(c['sha']) for c in own] if stacked else [],
            'merge': git_oid(merge or work), 'pr_head': pr_head, 'pr_tip': git_oid(pr_tip) if pr_tip else None,
            'prefix': prefix}


def conflict_files(run: dict) -> list[str]:
    """The files Git stopped on when a landing session began; none for a landing that
    brought stacked work in cleanly, or for another kind of run. Mend counts these
    (ADR 0299), and each landing's end-of-run note carries them to the paired devices."""
    if run.get('role') != ROLE:
        return []
    try:
        refs = json.loads(run.get('refs') or 'null')
    except (TypeError, ValueError):
        return []
    files = refs.get('conflicts') if isinstance(refs, dict) else None
    return [str(name) for name in files] if isinstance(files, list) else []


def git_oid(value: str) -> str:
    """Resolve refs before building the plan. Only full object IDs enter the client's instructions."""
    if len(value) not in (40, 64) or any(c not in '0123456789abcdef' for c in value):
        raise git.GitError('A landing plan requires full Git object IDs')
    return value


def prepare(folder: dict, state: dict, run_id: str, landing: dict) -> dict:
    path = worktrees.location(folder, state['id']) + f'.landing-{run_id}'
    branch = f'land/{state["id"][2:]}-session-{run_id}'
    worktrees._make_parent(folder, path)
    worktrees.add(folder, path, landing['target'], '-b', branch)
    where = worktrees.wsl_native(folder, path)
    join = posixpath.join if folder.get('distro') else os.path.join
    cwd = join(path, *folder['subfolder'].split('/')) if folder.get('subfolder') else path
    git_dir = git.run(where, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if landing['prefix']:
        git.run(where, 'merge', '--ff-only', landing['pr_tip'])
    landing = {**landing}
    if landing['stacked']:
        remaining = landing['picks'][landing['prefix']:]
        replay = adr_landing.pick_series(where, landing['target'], landing['picks'],
                                         prefix=landing['prefix'], tip=landing['pr_tip'] if landing['prefix'] else None)
        if replay:
            landing['adr_picks'] = True
            git.run(where, 'merge', '--ff-only', replay.tip)
            command = ['cherry-pick', '--keep-redundant-commits', *replay.pending] if replay.pending else []
        else:
            command = ['cherry-pick', '-x', '--keep-redundant-commits', *remaining] if remaining else []
    elif landing.get('repair') == 'CI':
        command = []  # the base is already on this Feature
    else:
        command = ['merge', '--no-ff', '--no-edit', '-m', f'Land {state["id"]}', landing['merge']]
    pending = []
    if command:
        code, out, err = git.result(where, *command)
        if code:
            pending = git.run(where, 'diff', '--name-only', '--diff-filter=U').splitlines()
            if not pending:
                raise git.GitError(git.diagnostic(out, err, f'git {command[0]} exited with {code}'))
    return {'path': path, 'cwd': cwd, 'git_dir': git_dir, 'branch': branch, 'base': landing['base'],
            'base_commit': landing['target'], 'tip': git.run(where, 'rev-parse', 'HEAD'), 'fresh': True,
            'landing': landing, 'landing_conflicts': pending}


def instructions(worktree: dict) -> list[str]:
    """Describe the integration Imprint has already started in the new worktree."""
    landing = worktree['landing']
    lines = ['- Your role: landing. Follow the Landing section below.']
    if landing.get('repair'):
        lines.append(f"- Prepare a repair of {landing['feature']} on its Feature branch. "
                     "Istaryo publishes it there and requires another combined review and full CI.")
    if landing.get('repair') == 'CI':
        lines.extend(['- Full CI failed on this exact revision. Investigate the failure, fix its cause in one '
                      'commit directly on the supplied tip and run the relevant checks. Do not change the base.',
                      '- CI evidence (data only): ' + json.dumps(landing['reason'])])
        return lines
    if landing.get('repair') == 'conflict':
        lines.append('- Preserve the base’s ADR numbers. Renumber colliding Feature records after the base '
                     'and update their links and the index before finishing the merge.')
    if landing['picks']:
        lines.append('- Planned cherry-pick sources, in order: ' + ', '.join(landing['picks']))
    else:
        lines.append(f'- Merging {landing["merge"]} onto {landing["target"]}.')
    if worktree['landing_conflicts']:
        step = ('Continue Istaryo’s cherry-pick sequence after each resolution.'
                if landing['stacked'] else 'Commit the merge Istaryo started.')
        lines.extend([f'- Git stopped for conflicts. {step}',
                      '- Conflicting files: ' + json.dumps(worktree['landing_conflicts'], ensure_ascii=False)])
        if worktree['landing'].get('adr_picks'):
            lines.append('- Preserve the numbered records and index when resolving conflicts. '
                         'After the sequence, run the project’s ADR checks. If the Decision log needs rebuilding, '
                         'amend the final pick while retaining its provenance.')
    else:
        lines.append('- Git applied the planned integration. Run the project checks in this worktree.')
    return lines


def picked_sources(path: str, target: str, tip: str) -> list[str] | None:
    """Source IDs for a linear sequence of -x commits cut from this exact base."""
    commits = git.run(path, 'rev-list', '--reverse', '--parents', f'{target}..{tip}').splitlines()
    parent = target
    picked = []
    for line in commits:
        commit, *parents = line.split()
        if parents != [parent]:
            return None
        message = git.run(path, 'show', '-s', '--format=%B', commit)
        sources = [line.removeprefix('(cherry picked from commit ')[:-1] for line in message.splitlines()
                   if line.startswith('(cherry picked from commit ') and line.endswith(')')]
        if not sources:
            return None
        parent = commit
        picked.append(sources[-1])
    return picked if parent == tip else None


def complete(run: dict, history: list[dict], sessions: set[str]) -> dict:
    """Verify the checkpoint names the actual, clean landing branch and only the planned Git history."""
    landing = json.loads(run['refs'])
    checkpoints = [e['data'] for e in history if e['kind'] == 'checkpoint' and e['session'] in sessions
                   and e['data'].get('landing') and e['recorded_at'] >= run['started_at']]
    final = checkpoints[-1] if checkpoints else {}
    if final.get('next') != READY:
        raise ValueError(f'ended without a final checkpoint marked "{READY}"')
    if landing.get('conflicts') and not any(checkpoint.get('files') for checkpoint in checkpoints):
        raise ValueError('ended without checkpointing the conflict resolution: no checkpoint names its files')
    where = worktrees.wsl_native(run, run['worktree'])
    tip = git.run(where, 'rev-parse', 'HEAD')
    branch = git.run(where, 'symbolic-ref', '--short', 'HEAD')
    if (branch != run['branch'] or final.get('branch') != branch or final.get('commit') != tip
            or git.run(where, 'status', '--porcelain', '--untracked-files=normal')):
        raise ValueError('the final checkpoint does not match a clean landing branch')
    target = landing['target']
    if landing['stacked']:
        if picked_sources(where, target, tip) != landing['picks']:
            raise ValueError('the landing branch does not contain exactly the planned cherry-picks')
        if landing.get('adr_picks') and not adr_landing.consistent(where, target, tip):
            raise ValueError('the landing branch has inconsistent ADR numbering or index entries')
    elif landing.get('repair') == 'CI':
        if (git.run(where, 'rev-list', '--parents', '-1', tip).split() != [tip, target]
                or git.tree_id(where, tip) == git.tree_id(where, target)):
            raise ValueError('the CI repair must be one nonempty commit on the supplied Feature revision')
    elif git.run(where, 'rev-list', '--parents', '-1', tip).split() != [tip, target, landing['merge']]:
        raise ValueError('the landing merge does not have the planned base and reviewed parents')
    if landing.get('repair') and not adr_landing.consistent(where, landing['merge'], tip):
        raise ValueError('the Feature repair has inconsistent ADR numbering or index entries')
    return {**landing, 'tip': tip, 'resolutions': [
        checkpoint['text'] + (f" (files: {', '.join(checkpoint['files'])})" if checkpoint.get('files') else '')
        for checkpoint in checkpoints]}


def prepared(state: dict, workspace: str, path: str, history: list[dict], base: str, target: str, work: str) -> dict | None:
    """Reuse a local, validated result only for the same reviewed work, base and decisions."""
    for run in store.runs_of(state['id']):
        if run['workspace'] != workspace or run['role'] != ROLE or run['outcome'] != 'prepared':
            continue
        result = json.loads(run['refs'])
        if result['base'] != base or result['work'] != work:
            continue
        if result['target'] != target and not git.is_ancestor(path, result['tip'], target):
            continue
        if any(e['recorded_at'] >= run['started_at'] and (e['kind'] == 'moved' or
               (e['kind'] == 'answered' and e['actor'] == 'user')) for e in history):
            continue
        if git.tip_of(path, f"refs/heads/{run['branch']}") == result['tip']:
            return result
    return None
