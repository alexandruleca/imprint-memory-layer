"""The repository Deploy and Land merge in (ADR 0395).

A project's repository is shared with the sessions that work in its
worktrees, and some clients' sandboxes let a session write its object store.
git does not hash a stored object again when it reads it, so a merge made
there could read content a session put under the id of reviewed work and
write it into a new object that a push then sends.

Deploy and Land therefore merge in a bare repository of Imprint's own, one
per project, beside the Dispatcher's worktrees. Every object reaches it
through ``index-pack``, which takes an object's id from its content, so no
object there can differ from its id. The base and the reviewed commit come in
by fetch from the project's repository, by id; the merge is made there with
git's own plumbing; and the project's repository fetches the result back, by
id, before it pushes as before. The remote checks every object it receives,
so an object changed between that fetch and the push makes the push fail.
"""

from __future__ import annotations

import os
import posixpath
from pathlib import Path

from .. import git_isolation as isolation
from ..projects import worktree_folder_name as _folder_name
from . import git, worktrees

# Where the base and the reviewed commit wait while one Task lands.
REFS = 'refs/imprint/landing'
# The last base taken in: what the next landing's fetch need not bring again.
KEPT = 'refs/imprint/kept/base'


def location(folder: dict) -> str:
    """Where the project's merge repository is, as git on the project's
    system sees it: beside the Dispatcher's worktrees, in the home of the
    WSL distribution the project lives in, else in this system's home."""
    name = _folder_name(folder['project']) + '.git'
    if folder.get('distro'):
        from . import wsl
        return posixpath.join(wsl.home(folder['distro']), '.imprint', 'merge', name)
    return os.path.join(str(Path.home()), '.imprint', 'merge', name)


def _whole(folder: dict) -> str:
    """The project's object format. GitError when its repository lacks
    history the merge repository would need: a shallow or partial clone."""
    path = folder['path']
    if git.run(path, 'rev-parse', '--is-shallow-repository') == 'true':
        raise git.GitError(f"{path} is a shallow clone: Land merges in a repository of Istaryo's own, which needs "
                           'the history it lacks. Fetch it whole (git fetch --unshallow), or merge it yourself')
    code, promisors, _ = git.result(path, 'config', '--get-regexp', r'^(remote\..+\.promisor|extensions\.partialclone)$')
    if code == 0 and any(not line.endswith(' false') for line in promisors.splitlines()):
        raise git.GitError(f"{path} is a partial clone: Land merges in a repository of Istaryo's own, which needs "
                           'every object it lacks. Merge it yourself')
    return git.run(path, 'rev-parse', '--show-object-format')


def ensure(folder: dict) -> str:
    """The project's merge repository, made when missing, in the project's
    object format; its path as this runtime reaches it. GitError when
    something else is in its place, the vault's object format differs from
    the project's, or the project's repository lacks history it would need."""
    object_format = _whole(folder)
    path = location(folder)
    native = worktrees.wsl_native(folder, path)
    if not os.path.isfile(os.path.join(native, 'HEAD')):
        if os.path.exists(native) and (not os.path.isdir(native) or os.listdir(native)):
            raise git.GitError(f"{path} is in the way of Istaryo's merge repository for {folder['project']}: "
                               'move it away')
        worktrees._make_parent(folder, path)
        join = posixpath if folder.get('distro') else os.path
        parent = worktrees.wsl_native(folder, join.dirname(path))
        git.run(parent, 'init', '--quiet', '--bare', f'--object-format={object_format}', join.basename(path))
    else:
        have = git.run(native, 'rev-parse', '--show-object-format')
        if have != object_format:
            raise git.GitError(
                f"{path} is a {have} repository, but {folder['project']} is {object_format}: "
                f"move {path} away so Istaryo can make a {object_format} merge repository")
    # The project's repository fetches the merge back by its id.
    git.run(native, 'config', 'uploadpack.allowAnySHA1InWant', 'true')
    return native


def _identity(folder: dict, vault: str) -> None:
    """Merges made in ``vault`` carry the identity the project's repository
    gives its own commits, as a merge made there did."""
    ident = git.run(folder['path'], 'var', 'GIT_AUTHOR_IDENT')
    name, _, rest = ident.partition(' <')
    email = rest.partition('>')[0]
    if name and email:
        git.run(vault, 'config', 'user.name', name)
        git.run(vault, 'config', 'user.email', email)


def take(folder: dict, vault: str, task: str, wanted: dict[str, str]) -> None:
    """Fetch ``wanted`` (name -> object id; ``target`` the base) from the
    project's repository into ``vault`` under :data:`REFS`, through
    ``index-pack``. The project's repository serves them with an upload-pack
    that runs none of the programs its settings could name
    (``local_upload_pack``). The base is kept (:data:`KEPT`), so the next
    landing brings only what is new, and its ``.gitattributes`` are the
    ones the merge reads, as a merge in a checkout of it did."""
    refspecs = [f'+{oid}:{REFS}/{task}/{name}' for name, oid in wanted.items()]
    git.run(vault, 'fetch', '--quiet', '--no-tags', '--no-write-fetch-head', '--', folder['git_dir'], *refspecs,
            upload_pack=isolation.local_upload_pack(), timeout=git.NETWORK_TIMEOUT)
    _identity(folder, vault)
    if 'target' in wanted:
        git.run(vault, 'update-ref', KEPT, wanted['target'])
        git.run(vault, 'config', 'attr.tree', wanted['target'])
        # git before 2.43 has no attr.tree: the base's top-level attributes, as
        # every git reads them, in the merge repository's own attributes file.
        code, attributes, _ = git.result(vault, 'cat-file', 'blob', f"{wanted['target']}:.gitattributes")
        info = Path(vault, 'info')
        info.mkdir(exist_ok=True)
        (info / 'attributes').write_text(attributes + '\n' if code == 0 and attributes else '', encoding='utf-8')


def _setting(path: str, key: str, *options: str) -> str:
    code, out, _ = git.result(path, 'config', *options, '--get', key)
    return out.strip() if code == 0 else ''


def signing(folder: dict, vault: str) -> tuple[str, ...]:
    """The option that signs a merge made in ``vault`` as git's own merge in
    the project's repository signed it: by its ``commit.gpgSign``,
    ``user.signingKey`` and ``gpg.format``, from the person's settings or
    the repository's own. None of them names a program; the program that
    signs is the person's own, never one the repository names (ADR 0394).
    ``commit-tree`` signs only when asked, whatever its settings say."""
    path = folder['path']
    if path != vault:
        form = _setting(path, 'gpg.format')
        if form:
            git.run(vault, 'config', 'gpg.format', form)
        else:
            git.result(vault, 'config', '--unset-all', 'gpg.format')
    if _setting(path, 'commit.gpgSign', '--type=bool') != 'true':
        return ()
    key = _setting(path, 'user.signingKey')
    return (f'-S{key}',) if key else ('-S',)


def merge(vault: str, target: str, work: str, message: str,
          sign: tuple[str, ...] = ()) -> tuple[str | None, list[str]]:
    """Merge ``work`` onto ``target`` in ``vault`` as git's own merge does:
    (the merge commit, []) or (None, the conflicting files). ``sign`` is
    :func:`signing`'s option."""
    code, out, err = git.result(vault, 'merge-tree', '--write-tree', '--name-only', '--no-messages', target, work)
    lines = [line for line in out.splitlines() if line.strip()]
    if code == 1:
        return None, lines[1:] or ['(unknown files)']
    if code or not lines:
        raise git.GitError(git.diagnostic(out, err, f'git merge-tree exited with {code}'))
    commit = git.run(vault, 'commit-tree', lines[0], '-p', target, '-p', work, *sign, '-m', message)
    return commit, []


def give(folder: dict, vault: str, commit: str) -> None:
    """Fetch ``commit`` from ``vault`` into the project's repository, by its
    id: whatever answers there, an object with that id is the merge."""
    git.run(folder['path'], 'fetch', '--quiet', '--no-tags', '--no-write-fetch-head', '--', location(folder), commit,
            timeout=git.NETWORK_TIMEOUT)


def forget(vault: str, task: str) -> None:
    """Drop the refs one Task's landing kept in ``vault``."""
    listed = git.run(vault, 'for-each-ref', '--format=%(refname)', f'{REFS}/{task}/')
    for ref in listed.splitlines():
        git.result(vault, 'update-ref', '-d', ref)
