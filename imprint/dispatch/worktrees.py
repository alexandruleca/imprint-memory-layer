"""Each Dispatched session's worktree (ADR 0223).

A Task's work happens in a git worktree that Imprint makes outside the
project, at ``~/.imprint/worktrees/<project>/<task id>``, on the Task's
branch ``task/<id>-<slug>``. The first dispatch makes the branch from the
project's main branch (ADR 0268) at its remote tip, fetched then, never at
the possibly older commit the project's folder has checked out; later
dispatches of the same Task take in their original base there (ADR 0254).
Dispatched sessions commit there and never push or change the project's
own checkout.
"""

from __future__ import annotations

import os
import posixpath
import re
import sys
from pathlib import Path

from ..projects import worktree_folder_name as _folder_name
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
    """Git's worktree records keyed by path, with unquoted paths and reasons;
    within ``folders.reuse``, a listing young enough stands."""
    from . import folders
    return folders.kept(('worktrees', folder['path']), lambda: _listing(folder))


def _listing(folder: dict) -> dict[str, dict[str, str]]:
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


def _local_tip(folder: dict, branch: str) -> str | None:
    return git.tip_of(folder['path'], f'refs/heads/{branch}')


def _abandoned(folder: dict, branch: str, start: str) -> bool:
    """Whether every commit of the Task branch ``branch`` is in ``start``, the
    commit the Task's Handoff names, or on a remote as last fetched here: the
    work went on elsewhere and left nothing on this branch that only this
    device has."""
    code, only_here, _ = git.result(folder['path'], 'rev-list', '--max-count=1', f'refs/heads/{branch}',
                                    '--not', start, '--remotes')
    return code == 0 and not only_here


def _edited(folder: dict, where: str, *incoming: str | None) -> bool:
    """Whether the worktree holds changes of its own. The workspace file
    Istaryo itself writes into a project (ADR 0072) is none, unless one of
    the ``incoming`` commits tracks it: git would not write over it."""
    from ..workspace_policy import PROJECT_FILE
    own = posixpath.join(folder.get('subfolder') or '', PROJECT_FILE.as_posix())
    listed = git.run(where, 'status', '--porcelain', '-z', '--untracked-files=all')
    entries = {entry for entry in listed.split('\0') if entry}
    if entries == {f'?? {own}'}:
        return any(git.result(where, 'cat-file', '-e', f'{commit}:{own}')[0] == 0 for commit in incoming if commit)
    return bool(entries)


def _move_to(folder: dict, where: str, existing: str, handoff: tuple[str, str]) -> bool:
    """Move the Task's worktree from an abandoned Task branch to the one its
    Handoff names (ADR 0495), and say whether it moved. It stays where it is
    when it holds edits, when the branch it is on has a commit only this
    device has, and when git will not switch (a merge in progress, the
    branch checked out elsewhere). The old branch keeps its commits, and
    files the repository ignores stay in the folder."""
    branch, start = handoff
    if _edited(folder, where, start) or not _abandoned(folder, existing, start):
        return False
    to = (branch,) if _local_tip(folder, branch) else ('-c', branch, start)
    code, out, err = git.result(where, 'switch', '--no-guess', '--no-recurse-submodules', *to)
    if code:
        print(f'[imprint] dispatcher left {where} on {existing}: {git.diagnostic(out, err, f"git exited with {code}")}',
              file=sys.stderr, flush=True)
    return code == 0


def _branch_here(folder: dict, task_id: str, handoff: tuple[str, str] | None) -> str | None:
    """The local Task branch a new worktree continues: the one the Handoff
    names before an abandoned one, else any earlier dispatch's; None when
    there is none to continue, and a branch is made."""
    branch = _task_branch(folder, task_id)
    if handoff and branch and branch != handoff[0] and _abandoned(folder, branch, handoff[1]):
        return handoff[0] if _local_tip(folder, handoff[0]) else None
    return branch


def occupied(folder: dict, task_id: str, title: str, *, prior_branch: str | None = None,
             handoff: tuple[str, str] | None = None, prune: bool = False, listed: dict | None = None) -> dict | None:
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
    branch = (_branch_here(folder, task_id, handoff) or (handoff or (None,))[0] or prior_branch
              or branch_name(task_id, title))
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


def _take_in(where: str, tip: str, message: str) -> str | None:
    """Bring ``tip`` into HEAD: fast-forward when HEAD is its ancestor, else a
    merge commit. None when HEAD already has it or the take-in finished;
    MERGE_HEAD when Git left conflicts."""
    if git.is_ancestor(where, tip, 'HEAD'):
        return None
    if git.is_ancestor(where, 'HEAD', tip):
        git.run(where, 'merge', '--ff-only', tip)
        return None
    return _merge(where, tip, message)


def _fresh_base(folder: dict, base: str, target: str | None = None,
                refresh_error: str | None = None) -> tuple[str, str | None, str, str]:
    """Where a new Task branch starts (T-0cdkz): (commit, fetch error, source, why).

    It starts from the base's remote tip, fetched now, whenever the base
    tracks a remote. That holds even when the project's folder has the base
    checked out, because that checkout's own commit lags the remote until
    someone pulls there, and Deploy pushes from worktrees of its own. The
    folder's commit is used when its checked-out base tracks no remote or
    the fetch fails. The folder's checkout is only read, never moved.

    ``source`` is ``remote`` (fetched now), ``cached`` (the remote-tracking
    ref as last fetched), ``folder`` (the folder's commit), ``local`` (a
    local branch that tracks no remote) or ``detached`` (the folder's
    detached HEAD). A ``target`` the Blocker check already fetched (with its
    ``refresh_error``) stays the start, since the Blockers were checked
    against it; only its source and reason are worked out."""
    path = folder['path']
    if target is not None:
        from .guards import is_feature_branch
        if is_feature_branch(base):
            return target, None, 'remote', f"{base}'s remote tip, refreshed for this run"
    if not folder.get('branch') and base == folder['commit']:
        return target or base, refresh_error, 'detached', "the folder's detached HEAD"
    checked_out = base == folder.get('branch')
    remote = git.upstream_remote(path, base)
    if not remote:
        if target is None and checked_out:
            return folder['commit'], None, 'folder', f"the folder's commit, as {base} tracks no remote"
        if target is None:
            target, _ = git.base_tip(path, base, refresh=False)
        return target, None, 'local', f'the local {base}, as it tracks no remote'
    if target is None:
        try:
            target, refresh_error = git.base_tip(path, base, refresh=True)
        except git.GitError as failure:
            if not checked_out:
                raise
            # The folder's own commit is the start, so the fetch's error is the reason.
            refresh_error = getattr(failure, 'fetch_error', None) or str(failure)
        if refresh_error is not None and checked_out:
            return (folder['commit'], refresh_error, 'folder',
                    f"the folder's commit, as fetching {base} from {remote} failed")
    if refresh_error is None:
        return target, None, 'remote', f"{base}'s remote tip, fetched from {remote}"
    return target, refresh_error, 'cached', f"{base}'s remote tip as last fetched, as fetching it from {remote} failed"


def prepare(folder: dict, task_id: str, title: str, *, start: str | None = None,
            base: str | None = None, target: str | None = None,
            refresh_error: str | None = None, prior_branch: str | None = None,
            prior_tip: str | None = None, required_tip: str | None = None,
            handoff: tuple[str, str] | None = None) -> dict:
    """Make or reuse the Task's worktree. A continued branch takes in its
    original base before the session starts. ``start`` is the last recorded
    work, and ``target`` may pin a base already fetched for Blocker checks.
    A prior Task branch and tip seed a new worktree for interactive reviews
    so it preserves the earlier Task history before integrating ``start``;
    when the branch already exists locally and ``prior_tip`` is ahead, it is
    taken in first (fast-forward or merge) on a clean worktree with no merge
    in progress (T-ef2d4). A fresh branch starts from the base's remote tip
    (``_fresh_base``); ``base_source`` and ``base_reason`` say which commit
    that was and why. ``handoff`` is the Task branch the Handoff names with
    the commit to start from: a worktree or local branch left on another of
    the Task's branches, with nothing on it only this device has, gives way
    to it (``_move_to``, ``_branch_here``)."""
    path = location(folder, task_id)
    base = base or folder.get('branch') or folder['commit']
    existing = next((fields.get('branch', '').removeprefix('refs/heads/')
                     for listed, fields in listing(folder).items() if _same(folder, listed, path)), None)
    if existing is not None and not existing.startswith(branch_prefix(task_id)):
        raise git.GitError(f'{path} is not on the branch of {task_id}')
    if existing is not None and handoff and existing != handoff[0] \
            and _move_to(folder, wsl_native(folder, path), existing, handoff):
        existing = handoff[0]
    branch = existing if existing is not None else _branch_here(folder, task_id, handoff)
    if required_tip:
        local_ref = f'refs/heads/{branch}' if branch else None
        for source in filter(None, (local_ref, prior_tip, start)):
            if not git.is_ancestor(folder['path'], required_tip, source):
                raise git.GitError(f'{source} does not contain the verified ported tip {required_tip[:12]}. '
                                   'Preserve the old work and align the Task branch with the published tip before retrying.')
    fresh = not branch and start is None
    where = wsl_native(folder, path)
    base_source = base_reason = None
    if fresh:
        target, refresh_error, base_source, base_reason = _fresh_base(folder, base, target, refresh_error)
    elif target is None:
        target, refresh_error = git.base_tip(where if existing is not None else folder['path'], base, refresh=True)
    if existing is None:
        if _exists(folder, path):
            raise FileExistsError(f'{path} exists and is not a worktree of {folder["repository"]}: move it away')
        _make_parent(folder, path)
        if branch:
            add(folder, path, branch)
        else:
            branch = (handoff or (None,))[0] or prior_branch or branch_name(task_id, title)
            add(folder, path, prior_tip or start or target, '-b', branch)
    dirty = _edited(folder, where, target, start, prior_tip)
    status, pending, _ = git.result(where, 'rev-parse', '--verify', 'MERGE_HEAD')
    pending = pending if status == 0 else ''
    before = git.run(where, 'rev-parse', 'HEAD')
    # Published Task history first (T-ef2d4): an existing local tip can lag the
    # fetched prior_tip from another device's review. Only on a clean tree with
    # no merge already in progress; conflicts become handoff_pending so the
    # session finishes the merge Imprint started, as with start.
    prior_pending = None
    if prior_tip and not (dirty or pending) and not git.is_ancestor(where, prior_tip, 'HEAD'):
        prior_pending = _take_in(where, prior_tip, 'Merge published Task branch')
    head = git.run(where, 'rev-parse', 'HEAD')
    catch_up = start if start and not git.is_ancestor(where, start, head) else None
    handoff_pending = prior_pending or (pending if pending and pending == catch_up else None)
    if catch_up and not (dirty or pending or prior_pending):
        handoff_pending = _take_in(where, catch_up, 'Merge Task handoff')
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
            'catch_up': catch_up, 'refresh_error': refresh_error,
            'base_source': base_source, 'base_reason': base_reason}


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
    add(folder, path, folder['commit'], '--detach')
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


def add(folder: dict, path: str, commit: str, *options: str) -> None:
    """``git worktree add [options] path commit`` without its checkout, then
    the checkout by Imprint's own git inside the new worktree. git's own
    checkout there would read the repository's settings as the new worktree
    sees them (a conditional include for its branch or git folder) after
    Imprint read them in ``folder``, and run a filter only those define
    (ADR 0387). A worktree whose checkout fails is removed again; a branch
    ``-b`` made stays, as git leaves it."""
    git.run(folder['path'], 'worktree', 'add', '--no-checkout', *options, path, commit)
    try:
        git.run(wsl_native(folder, path), 'reset', '--hard', '--no-recurse-submodules', '-q')
    except git.GitError:
        git.result(folder['path'], 'worktree', 'remove', '--force', path)
        raise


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
