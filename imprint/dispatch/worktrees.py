"""Each Dispatched session's worktree (ADR 0223).

A Task's work happens in a git worktree that Imprint makes outside the
project, at ``~/.imprint/worktrees/<project>/<task id>``, on the Task's
branch ``task/<id>-<slug>``. The first dispatch makes the branch from the
branch checked out in the project's folder; later dispatches of the same
Task take in their original base there (ADR 0254). Dispatched sessions
commit there and never push or change the project's own checkout.
"""

from __future__ import annotations

import os
import posixpath
import re
from pathlib import Path

from . import git

SLUG_WORDS = 6
SLUG_CHARS = 40


def slug(title: str) -> str:
    words = re.findall(r'[a-z0-9]+', (title or '').lower())
    return '-'.join(words[:SLUG_WORDS])[:SLUG_CHARS].strip('-') or 'work'


def branch_prefix(task_id: str) -> str:
    """``task/<id>-``: the id without its ``T-``, in lower case."""
    short = task_id[2:] if task_id.upper().startswith('T-') else task_id
    return f'task/{short.lower()}-'


def branch_name(task_id: str, title: str) -> str:
    return branch_prefix(task_id) + slug(title)


def _folder_name(name: str) -> str:
    return re.sub(r'[^A-Za-z0-9._-]+', '-', name).strip('-.') or 'project'


def location(folder: dict, task_id: str) -> str:
    """Where the Task's worktree goes, as git on the project's system sees
    it: under the home of the WSL distribution a project lives in, else
    under this system's home."""
    if folder.get('distro'):
        from . import wsl
        return posixpath.join(wsl.worktree_root(folder['distro']), _folder_name(folder['project']), task_id)
    return os.path.join(str(Path.home()), '.imprint', 'worktrees', _folder_name(folder['project']), task_id)


def _exists(folder: dict, path: str) -> bool:
    if folder.get('distro'):
        from . import wsl
        return os.path.exists(wsl.native(path, folder['distro']))
    return os.path.exists(path)


def _make_parent(folder: dict, path: str) -> None:
    if folder.get('distro'):
        from . import wsl
        wsl.run(folder['distro'], ['mkdir', '-p', posixpath.dirname(path)])
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)


def listing(folder: dict) -> dict[str, dict[str, str]]:
    """Git's worktree records keyed by path, with unquoted paths and reasons."""
    found = {}
    output = git.run(folder['path'], 'worktree', 'list', '--porcelain', '-z')
    for record in output.split('\0\0'):
        if record:
            fields = dict(field.partition(' ')[::2] for field in record.split('\0'))
            found[fields.pop('worktree')] = fields
    return found


def _same(folder: dict, a: str, b: str) -> bool:
    """Whether two paths name one worktree. git lists a worktree by its real
    path, so a local folder reached through a symlink (macOS's /var is
    /private/var) compares by real path; a WSL distribution's paths are
    compared as written, since this runtime cannot resolve them."""
    if folder.get('distro'):
        return posixpath.normpath(a) == posixpath.normpath(b)
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _task_branch(folder: dict, task_id: str) -> str | None:
    """A branch an earlier dispatch made for this Task, whatever its title was then."""
    prefix = branch_prefix(task_id)
    listed = git.run(folder['path'], 'for-each-ref', '--format=%(refname:short)', f'refs/heads/{prefix}*')
    return next((line for line in listed.splitlines() if line.startswith(prefix)), None)


def occupied(folder: dict, task_id: str, title: str, *, prior_branch: str | None = None,
             prune: bool = False, listed: dict | None = None) -> dict | None:
    """Find a checkout that would prevent prepare from using the Task branch."""
    if listed is None:
        listed = listing(folder)
    prefix = f'refs/heads/{branch_prefix(task_id)}'
    matching = [(path, fields) for path, fields in listed.items()
                if fields.get('branch', '').startswith(prefix)]
    if not matching:
        return None
    path = location(folder, task_id)
    if any(_same(folder, other, path) for other, _ in matching):
        return None  # prepare will reuse the Dispatcher's own worktree, already on a Task branch
    branch = _task_branch(folder, task_id) or prior_branch or branch_name(task_id, title)
    for other, fields in matching:
        if fields['branch'] != f'refs/heads/{branch}':
            continue
        locked = 'locked' in fields
        if 'prunable' in fields and not locked:
            try:
                os.lstat(wsl_native(folder, other))
            except FileNotFoundError:
                if prune:
                    # The non-forced, path-specific Git command also checks the lock.
                    git.run(folder['path'], 'worktree', 'remove', '--', other)
                continue
        lock_reason = fields.get('locked') or None
        lock = f'locked: {lock_reason}' if lock_reason else 'locked' if locked else 'unlocked'
        return {'branch': branch, 'path': other, 'locked': locked, 'lock_reason': lock_reason,
                'reason': f'{branch} is checked out in another worktree at {other} ({lock})'}
    return None


def _merge(where: str, target: str, message: str) -> str | None:
    """Merge a commit, returning MERGE_HEAD if Git left conflicts."""
    code, out, err = git.result(where, 'merge', '--no-ff', '--no-edit', '-m', message, target)
    if code:
        _, conflicts, _ = git.result(where, 'diff', '--name-only', '--diff-filter=U')
        if conflicts and git.run(where, 'rev-parse', '--verify', 'MERGE_HEAD') == target:
            return target
        raise git.GitError(git.diagnostic(out, err, f'git merge exited with {code}'))
    return None


def prepare(folder: dict, task_id: str, title: str, *, start: str | None = None,
            base: str | None = None, target: str | None = None,
            refresh_error: str | None = None, prior_branch: str | None = None,
            prior_tip: str | None = None) -> dict:
    """Make or reuse the Task's worktree. A continued branch takes in its
    original base before the session starts. ``start`` is the last recorded
    work, and ``target`` may pin a base already fetched for Blocker checks.
    A prior Task branch and tip seed a new worktree for interactive reviews
    so it preserves the earlier Task history before integrating ``start``."""
    path = location(folder, task_id)
    base = base or folder.get('branch') or folder['commit']
    existing = next((fields.get('branch', '').removeprefix('refs/heads/')
                     for listed, fields in listing(folder).items() if _same(folder, listed, path)), None)
    branch = existing if existing is not None else _task_branch(folder, task_id)
    if existing is not None and not existing.startswith(branch_prefix(task_id)):
        raise git.GitError(f'{path} is not on the branch of {task_id}')
    fresh = not branch and start is None
    where = wsl_native(folder, path)
    if target is None:
        if fresh and base == (folder.get('branch') or folder['commit']):
            target = folder['commit']
        else:
            target, refresh_error = git.base_tip(where if existing is not None else folder['path'], base, refresh=True)
    if existing is None:
        if _exists(folder, path):
            raise FileExistsError(f'{path} exists and is not a worktree of {folder["repository"]}: move it away')
        _make_parent(folder, path)
        if branch:
            git.run(folder['path'], 'worktree', 'add', path, branch)
        else:
            branch = prior_branch or branch_name(task_id, title)
            git.run(folder['path'], 'worktree', 'add', '-b', branch, path, prior_tip or start or target)
    dirty = bool(git.run(where, 'status', '--porcelain', '--untracked-files=normal'))
    status, pending, _ = git.result(where, 'rev-parse', '--verify', 'MERGE_HEAD')
    pending = pending if status == 0 else ''
    before = git.run(where, 'rev-parse', 'HEAD')
    catch_up = start if start and not git.is_ancestor(where, start, before) else None
    handoff_pending = pending if pending and pending == catch_up else None
    if catch_up and not (dirty or pending):
        if git.is_ancestor(where, before, catch_up):
            git.run(where, 'merge', '--ff-only', catch_up)
        else:
            handoff_pending = _merge(where, catch_up, 'Merge Task handoff')
        catch_up = None
    if handoff_pending:
        pending = catch_up = None
    elif pending and not git.is_ancestor(where, pending, target):
        raise git.GitError('The in-progress merge does not come from the Task base')
    base_missing = not git.is_ancestor(where, target, 'HEAD')
    deferred = dirty and not (pending or handoff_pending) and base_missing
    if base_missing and not (fresh or deferred or pending or catch_up or handoff_pending):
        pending = _merge(where, target, f'Merge base {base}')
    tip = git.run(where, 'rev-parse', 'HEAD')
    join = posixpath.join if folder.get('distro') else os.path.join
    cwd = join(path, *folder['subfolder'].split('/')) if folder.get('subfolder') else path
    git_dir = git.run(where, 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not folder.get('distro'):
        git_dir = os.path.normpath(git_dir)  # Windows git answers with forward slashes; clients get the native form
    return {'path': path, 'cwd': cwd, 'branch': branch, 'base': base, 'base_commit': target,
            'tip': tip, 'fresh': fresh, 'git_dir': git_dir, 'created': existing is None,
            'merge_pending': pending, 'handoff_pending': handoff_pending, 'previous_tip': before,
            'integrated': tip != before and tip != start, 'merge_deferred': deferred,
            'catch_up': catch_up, 'refresh_error': refresh_error}


def scratch_location(folder: dict, task_id: str) -> str:
    """Where a refinement's throwaway copy goes: beside the Task's own worktree's place."""
    return location(folder, task_id) + '.refine'


def scratch(folder: dict, task_id: str) -> dict:
    """A throwaway copy of the project at its checked-out commit, for a
    refinement to read (ADR 0230): a detached worktree with no branch,
    made afresh each time; ``remove_scratch`` takes it away. Returns the
    keys ``prepare`` returns, ``branch`` None and ``scratch`` True."""
    path = scratch_location(folder, task_id)
    if any(_same(folder, listed, path) for listed in listing(folder)):
        git.run(folder['path'], 'worktree', 'remove', '--force', path)
    elif _exists(folder, path):
        raise FileExistsError(f'{path} exists and is not a worktree of {folder["repository"]}: move it away')
    _make_parent(folder, path)
    git.run(folder['path'], 'worktree', 'add', '--detach', path, folder['commit'])
    join = posixpath.join if folder.get('distro') else os.path.join
    cwd = join(path, *folder['subfolder'].split('/')) if folder.get('subfolder') else path
    git_dir = git.run(wsl_native(folder, path), 'rev-parse', '--path-format=absolute', '--git-common-dir')
    if not folder.get('distro'):
        git_dir = os.path.normpath(git_dir)
    return {'path': path, 'cwd': cwd, 'branch': None, 'base': folder.get('branch') or folder['commit'],
            'base_commit': folder['commit'], 'tip': folder['commit'], 'fresh': False, 'git_dir': git_dir,
            'created': True, 'scratch': True}


def remove_scratch(folder: dict, task_id: str) -> bool:
    """Remove a refinement's throwaway copy; False when there was none."""
    path = scratch_location(folder, task_id)
    if not any(_same(folder, listed, path) for listed in listing(folder)):
        return False
    git.run(folder['path'], 'worktree', 'remove', '--force', path)
    return True


def wsl_native(folder: dict, path: str) -> str:
    """A worktree path as this runtime reaches it, for running git there."""
    if folder.get('distro'):
        from . import wsl
        return wsl.native(path, folder['distro'])
    return path


def remove(folder: dict, task_id: str) -> bool:
    """Remove the Task's worktree, keeping its branch and commits; False when it had none."""
    path = location(folder, task_id)
    if not any(_same(folder, listed, path) for listed in listing(folder)):
        return False
    git.run(folder['path'], 'worktree', 'remove', '--force', path)
    return True


def remove_recorded(path: str, distro: str | None) -> bool:
    """Best-effort removal of a run's linked worktree without a project mapping."""
    where = wsl_native({'distro': distro}, path)
    try:
        if not os.path.isabs(where) or not (Path(where) / '.git').is_file():
            return False
        git_dir = git.run(where, 'rev-parse', '--path-format=absolute', '--git-common-dir')
        # Run outside the worktree so Git can remove it on Windows too.
        git.run(str(Path(where).parent), f'--git-dir={git_dir}', 'worktree', 'remove', '--force', path)
    except (git.GitError, OSError):
        return False
    return True
