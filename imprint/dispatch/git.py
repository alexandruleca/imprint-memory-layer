"""Running git on a folder where the folder lives.

A Windows runtime reaches a WSL project through its ``\\\\wsl.localhost``
share, where git is slow and sees Windows paths. git runs inside the
distribution instead, on the folder's Linux path, as ingest already does
([`cli_index.py`](../cli_index.py), ``_git_tracked_files``; ADR 0222).
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar

from ..wsl_paths import windows_to_linux

TIMEOUT = 30


class GitError(RuntimeError):
    """git could not run, or refused, on a folder."""


def location(path: str) -> tuple[str | None, str]:
    """(WSL distribution, path git works with) of a folder: the distribution
    and the folder's Linux path for a WSL folder on a Windows runtime, else
    (None, the path itself)."""
    if sys.platform == 'win32' and (located := windows_to_linux(path)):
        return located
    return None, path


# Fetching and pushing reach the network; nobody is there to answer a prompt for credentials.
NETWORK_TIMEOUT = 120
_NO_PROMPTS = {'GIT_TERMINAL_PROMPT': '0'}


_local_deadline: ContextVar[float | None] = ContextVar('git_local_deadline', default=None)


@contextmanager
def local_reads(seconds: float):
    """Give this operation's Git reads one deadline and keep them local.
    Helpers called inside the scope share it, including WSL Git calls."""
    deadline = time.monotonic() + seconds
    previous = _local_deadline.get()
    token = _local_deadline.set(min(previous, deadline) if previous is not None else deadline)
    try:
        yield
    finally:
        _local_deadline.reset(token)


def command(path: str, *args: str, env: dict | None = None) -> tuple[list[str], dict]:
    """The argv and subprocess options that run ``git -C <folder> <args>``
    where the folder lives, with ``env`` added to git's environment."""
    distro, where = location(path)
    options: dict = {}
    if sys.platform == 'win32':
        # Output is captured; the windowless desktop service must not open a console (ADR 0026).
        options['creationflags'] = subprocess.CREATE_NO_WINDOW
    if distro:
        # wsl.exe's own errors in UTF-8 rather than UTF-16; variables reach git inside through env.
        options['env'] = {**os.environ, 'WSL_UTF8': '1'}
        added = [f'{key}={value}' for key, value in (env or {}).items()]
        return ['wsl.exe', '-d', distro, '--exec', *(['env', *added] if added else []), 'git', '-C', where, *args], \
            options
    if env:
        options['env'] = {**os.environ, **env}
    return ['git', '-C', where, *args], options


def result(path: str, *args: str, timeout: float = TIMEOUT, network: bool = False) -> tuple[int, str, str]:
    """git's exit code, standard output and standard error, both stripped,
    for a caller that tells failures apart; GitError only when git is
    missing or slow. ``network``: a fetch or push, which never prompts for
    credentials."""
    env = _NO_PROMPTS if network else None
    if (deadline := _local_deadline.get()) is not None:
        timeout = min(timeout, deadline - time.monotonic())
        if timeout <= 0:
            raise GitError('Local Git time budget expired')
        # A partial clone may otherwise fetch missing objects during a read.
        env = {'GIT_NO_LAZY_FETCH': '1', 'GIT_ALLOW_PROTOCOL': ''}
    argv, options = command(path, *args, env=env)
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout, check=False, **options)
    except FileNotFoundError:
        raise GitError(f'{argv[0]} is not installed') from None
    except subprocess.TimeoutExpired:
        raise GitError(f'git did not answer within {timeout:g} seconds on {path}') from None
    return (proc.returncode, proc.stdout.decode('utf-8', 'replace').strip(),
            proc.stderr.decode('utf-8', 'replace').strip())


def diagnostic(out: str, err: str, fallback: str) -> str:
    lines = (err or out or fallback).splitlines()
    return next((line for line in lines if line.startswith(('fatal:', 'error:'))),
                next((line for line in out.splitlines() if line.startswith('CONFLICT')), lines[0]))


def run(path: str, *args: str, timeout: float = TIMEOUT, network: bool = False) -> str:
    """git's standard output, stripped; GitError when git is missing, slow or
    fails. ``network``: a fetch or push, which never prompts for credentials."""
    code, out, err = result(path, *args, timeout=timeout, network=network)
    if code:
        raise GitError(diagnostic(out, err, f'git exited with {code}'))
    return out


def has_commit(path: str, commit: str) -> bool:
    """Whether ``commit`` is in the repository of the folder at ``path``."""
    try:
        run(path, 'cat-file', '-e', f'{commit}^{{commit}}')
        return True
    except GitError:
        return False


def upstream_remote(path: str, branch: str | None) -> str | None:
    """The remote ``branch`` tracks in the folder's repository; None when it
    tracks none, tracks a local branch, or is not a branch (ADR 0238)."""
    if not branch:
        return None
    try:
        remote = run(path, 'config', '--get', f'branch.{branch}.remote')
    except GitError:
        return None
    return remote if remote and remote != '.' else None


def push_branch(path: str, remote: str, branch: str) -> None:
    """Push ``branch`` to the same name on ``remote``, never with force (ADR 0238)."""
    run(path, 'push', '--quiet', remote, f'refs/heads/{branch}:refs/heads/{branch}', timeout=NETWORK_TIMEOUT,
        network=True)


def fetch_branch(path: str, remote: str, branch: str) -> None:
    """Fetch ``branch`` from ``remote`` into its remote-tracking ref, so its
    commits are here (ADR 0238)."""
    run(path, 'fetch', '--quiet', '--no-tags', remote, f'+refs/heads/{branch}:refs/remotes/{remote}/{branch}',
        timeout=NETWORK_TIMEOUT, network=True)


def is_ancestor(path: str, older: str, newer: str) -> bool:
    """Whether ``older`` is in ``newer``'s history (or is it)."""
    code, _, err = result(path, 'merge-base', '--is-ancestor', older, newer)
    if code not in (0, 1):
        raise GitError((err or f'git exited with {code}').splitlines()[-1])
    return code == 0


def tree_id(path: str, commit: str) -> str:
    """The tree object ``commit`` points at."""
    return run(path, 'rev-parse', f'{commit}^{{tree}}')


def merge_tree_ours(path: str, base: str, work: str) -> str | None:
    """The tree of merging ``work`` into ``base`` with ``-Xours`` (conflicting
    hunks keep ``base``), or None when git cannot produce one. Used to tell
    whether bringing ``work`` in would change ``base``'s tree (ADR 0286)."""
    code, out, _ = result(path, 'merge-tree', '--write-tree', '-Xours', base, work)
    line = (out.splitlines() or [''])[0].strip()
    return line if code == 0 and len(line) in (40, 64) and all(c in '0123456789abcdef' for c in line) else None


def content_noop(path: str, base: str, work: str) -> bool:
    """Whether merging ``work`` into ``base`` with ``-Xours`` leaves ``base``'s
    tree unchanged: every change in ``work`` is already in ``base`` or
    conflicts with a later change there (ADR 0286)."""
    tree = merge_tree_ours(path, base, work)
    return tree is not None and tree == tree_id(path, base)


def commits_naming(path: str, base: str, needles: list[str], *, since: float | None = None) -> list[str]:
    """Commits reachable from ``base`` whose subject or body names one of
    ``needles`` (Task id, branch, …), newest first; optionally only those
    after ``since`` (unix time). Empty when there are none or git refuses."""
    if not needles:
        return []
    import datetime
    args = ['log', '--pretty=%H', '--fixed-strings', '-i', *([f'--since={datetime.datetime.fromtimestamp(since, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}'] if since else [])]
    for needle in dict.fromkeys(n for n in needles if n):
        args.append(f'--grep={needle}')
    args.append(base)
    code, out, _ = result(path, *args)
    return out.splitlines() if code == 0 and out else []


def tip_of(path: str, ref: str) -> str | None:
    """The commit ``ref`` names, or None when it is not here."""
    code, out, _ = result(path, 'rev-parse', '--verify', f'{ref}^{{commit}}')
    return out if code == 0 and out else None


def base_tip(path: str, base: str, *, refresh: bool) -> tuple[str, str | None]:
    """Return the base commit and any refresh error, using the cached upstream on fetch failure."""
    refresh_error = None
    remote = upstream_remote(path, base)
    if remote:
        code, ref, _ = result(path, 'config', '--get', f'branch.{base}.merge')
        if code != 0 or not ref.startswith('refs/heads/'):
            raise GitError(f'Cannot determine the upstream branch for {base}')
        branch = ref.removeprefix('refs/heads/')
        if refresh:
            try:
                fetch_branch(path, remote, branch)
            except GitError as error:
                refresh_error = str(error)
                logging.getLogger(__name__).warning("Could not refresh %s/%s in %s: %s",
                                                    remote, branch, path, error)
        ref = f'refs/remotes/{remote}/{branch}'
    else:
        # A Task first dispatched from a detached HEAD records that commit as its base.
        ref = base if len(base) in (40, 64) and all(c in '0123456789abcdef' for c in base) else f'refs/heads/{base}'
    return run(path, 'rev-parse', '--verify', f'{ref}^{{commit}}'), refresh_error


def branches(path: str) -> dict:
    """The repository's local branches, each as (commit, the remote it
    tracks, the branch it merges), its remote-tracking branches' commits,
    and what each remote's HEAD names: one git call for what ``base_tip``
    asks three for each base, and the project's base its own few."""
    out = run(path, 'for-each-ref',
              '--format=%(refname)%09%(objectname)%09%(upstream:remotename)%09%(upstream:remoteref)%09%(symref)',
              'refs/heads', 'refs/remotes')
    heads: dict[str, tuple[str, str, str]] = {}
    remotes: dict[str, str] = {}
    symrefs: dict[str, str] = {}
    for line in out.splitlines():
        ref, commit, remote, merge, symref = (line.split('\t') + ['', '', '', ''])[:5]
        if ref.startswith('refs/heads/'):
            heads[ref[len('refs/heads/'):]] = (commit, remote, merge)
        elif ref:
            remotes[ref] = commit
            if symref:
                symrefs[ref] = symref
    return {'heads': heads, 'remotes': remotes, 'symrefs': symrefs}


def listed_remote(listing: dict, branch: str | None) -> str | None:
    """``upstream_remote`` for a local branch, read from a ``branches`` listing."""
    remote = listing['heads'].get(branch or '', ('', '', ''))[1]
    return remote if remote and remote != '.' else None


def upstream_ref(listing: dict, base: str) -> str | None:
    """The ref ``base_tip(refresh=False)`` reads for ``base``, from a
    ``branches`` listing: the remote-tracking branch its ``branch.<base>.merge``
    names when it tracks a remote, whatever that branch is called, else the
    local branch itself; None when ``base`` is not a local branch or its
    upstream names no branch."""
    if base not in listing['heads']:
        return None
    _, remote, merge = listing['heads'][base]
    if not remote or remote == '.':
        return f'refs/heads/{base}'
    if not merge.startswith('refs/heads/'):
        return None
    return f"refs/remotes/{remote}/{merge.removeprefix('refs/heads/')}"


def listed_tip(listing: dict, base: str) -> str | None:
    """``base_tip(refresh=False)``'s commit, read from a ``branches`` listing:
    the upstream's commit for a local branch that tracks a remote, else the
    branch's own; None when the listing cannot tell (``base`` is not a local
    branch); GitError where ``base_tip`` raises it."""
    if base not in listing['heads']:
        return None
    ref = upstream_ref(listing, base)
    if ref is None:
        raise GitError(f'Cannot determine the upstream branch for {base}')
    if ref.startswith('refs/heads/'):
        return listing['heads'][base][0]
    found = listing['remotes'].get(ref)
    if not found:
        raise GitError(f"{ref.removeprefix('refs/remotes/')} is not here")
    return found


# What each remote last said its default branch is, by (folder, remote): a
# Board read, which never reaches the network, uses the remote's answer
# from this process's last asking.
_defaults: dict[tuple[str, str], str | None] = {}


def default_branch(path: str, remote: str, *, network: bool = True, listing: dict | None = None,
                   refresh: bool = False) -> str | None:
    """The branch ``remote``'s HEAD names (its default, often ``main``): from
    the local ``refs/remotes/<remote>/HEAD`` when it is set (read from
    ``listing`` when given, a ``branches`` listing), else asked of the
    remote; None when neither says. Without ``network`` (a Board read) the
    remote is not asked: what it said last in this process stands in."""
    if listing is not None:
        named = listing['symrefs'].get(f'refs/remotes/{remote}/HEAD', '')
        code, out = (0, named[len('refs/remotes/'):]) if named.startswith('refs/remotes/') else (1, '')
    else:
        code, out, _ = result(path, 'symbolic-ref', '--quiet', '--short', f'refs/remotes/{remote}/HEAD')
    if not refresh and code == 0 and out.startswith(f'{remote}/'):
        return out[len(remote) + 1:]
    if not network:
        return _defaults.get((path, remote))
    code, out, _ = result(path, 'ls-remote', '--symref', remote, 'HEAD', timeout=NETWORK_TIMEOUT, network=True)
    found = None
    for line in out.splitlines() if code == 0 else []:
        if line.startswith('ref: refs/heads/') and line.endswith('\tHEAD'):
            found = line[len('ref: refs/heads/'):-len('\tHEAD')]
            break
    if code == 0:
        _defaults[(path, remote)] = found
    return found
