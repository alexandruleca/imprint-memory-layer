"""Running git on a folder where the folder lives.

A Windows runtime reaches a WSL project through its ``\\\\wsl.localhost``
share, where git is slow and sees Windows paths. git runs inside the
distribution instead, on the folder's Linux path, as ingest already does
([`cli_index.py`](../cli_index.py), ``_git_tracked_files``; ADR 0222).
"""

from __future__ import annotations

import dataclasses
import logging
import os
import posixpath
import subprocess
import sys
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .. import git_isolation as isolation
from .. import git_private
from ..wsl_paths import linux_to_windows, windows_to_linux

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


# Imprint's own git reads history as the remote has it and runs no hook or
# fsmonitor program the repository's settings name (``git_isolation``).
# git inside a WSL distribution takes the
# Linux settings, git on Windows its own.


def _same_folder(a: str, b: str, distro: str | None) -> bool:
    """Whether two paths git named are one folder (WSL as written; else real paths)."""
    if distro:
        return posixpath.normpath(a) == posixpath.normpath(b)
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _readable(path: str, distro: str | None) -> Path:
    """``path`` as this runtime opens it: a Windows path for a WSL folder."""
    if distro:
        return Path(linux_to_windows(path, distro))
    return Path(path)


def _linked_worktree(path: str, where: str, distro: str | None) -> tuple[str, str] | None:
    """``(git-dir, work-tree)`` for a linked worktree after its link is checked
    to name this folder; None for a main checkout. GitError when the link
    does not name this folder (ADR 0371)."""
    link = Path(path) / '.git'
    try:
        if not link.is_file():
            return None
        text = link.read_text(encoding='utf-8', errors='replace').strip()
    except OSError as error:
        raise GitError(f'cannot read the worktree link of {path}: {error}') from None
    if not text.lower().startswith('gitdir:'):
        raise GitError(f'{path} has a .git file that is not a worktree link')
    raw = text.split(':', 1)[1].strip()
    if not raw:
        raise GitError(f'{path} has an empty worktree link')
    paths = posixpath if distro else os.path
    admin = raw if paths.isabs(raw) else paths.normpath(paths.join(where, raw))
    gitdir_file = _readable(admin, distro) / 'gitdir'
    # Linked worktrees keep a gitdir record; submodules and separate git dirs do not.
    if not gitdir_file.is_file():
        # Agent worktrees must be linked worktrees; never fall through to git -C
        # for a .git file that is not one (ADR 0371).
        from .folders import _agent_worktree
        if _agent_worktree(where):
            raise GitError(f'the worktree link of {path} does not name this folder')
        return None
    try:
        recorded = gitdir_file.read_text(encoding='utf-8', errors='replace').strip()
    except OSError:
        raise GitError(f'the worktree link of {path} does not name this folder') from None
    if not recorded:
        raise GitError(f'the worktree link of {path} does not name this folder')
    named = recorded if paths.isabs(recorded) else paths.normpath(paths.join(admin, recorded))
    # git's private gitdir file names the worktree's .git link (or, rarely, the folder).
    if not (_same_folder(named, paths.join(where, '.git'), distro) or _same_folder(named, where, distro)):
        raise GitError(f'the worktree link of {path} does not name this folder')
    return admin, where


# The largest copy of a repository's settings passed into a WSL distribution,
# in base64: Windows carries an environment variable of up to 32,767 characters.
SETTINGS_LIMIT = 30000


def command(path: str, *args: str, env: dict | None = None,
            private: git_private.Private | None = None) -> tuple[list[str], dict]:
    """The argv and subprocess options that run git where the folder lives,
    with ``env`` added to git's environment. A linked worktree uses an
    explicit ``--git-dir`` and ``--work-tree`` after the link is checked
    (ADR 0371); a main checkout keeps ``git -C <folder>``. ``private``: the
    command runs in that private settings folder (``git_private.run``),
    which inside a WSL distribution the command line itself makes (ADR 0422)."""
    distro, where = location(path)
    try:
        isolated = isolation.prefix(windows=False if distro else None)
    except isolation.NoHooksFileReplaced as error:
        raise GitError(str(error)) from None
    env = {**isolation.own_env(windows=False if distro else None), **(env or {})}
    options: dict = {}
    if sys.platform == 'win32':
        # Output is captured; the windowless desktop service must not open a console (ADR 0026).
        options['creationflags'] = subprocess.CREATE_NO_WINDOW
    if any(arg == '--git-dir' or arg.startswith('--git-dir=') for arg in args):
        git_args = [*isolated, '-C', where, *args]
    elif (bound := _linked_worktree(path, where, distro)):
        git_dir, work_tree = bound
        git_args = [*isolated, f'--git-dir={git_dir}', f'--work-tree={work_tree}', *args]
    else:
        git_args = [*isolated, '-C', where, *args]
    if distro:
        # wsl.exe's own errors in UTF-8 rather than UTF-16; variables reach git inside through env.
        options['env'] = {**os.environ, 'WSL_UTF8': '1'}
        added = [f'{key}={value}' for key, value in isolation.renumbered(env).items()]
        if private is not None:
            # The copy goes through WSLENV, not the command line any local user can list.
            settings = git_private.script_env(private)
            if len(settings['IMPRINT_GIT_SETTINGS']) > SETTINGS_LIMIT:
                raise GitError(f"{path}: the repository's settings are too large for Imprint's git to copy "
                               f'into {distro}')
            carried = [part for part in os.environ.get('WSLENV', '').split(':')
                       if part and part.split('/')[0] not in settings]
            options['env'].update(settings, WSLENV=':'.join([*carried, *settings]))
            git_args = git_private.script_argv(private, git_args)
        return ['wsl.exe', '-d', distro, '--exec', 'env', *added, *git_args], options
    options['env'] = {**os.environ, **env}
    return git_args, options


def result(path: str, *args: str, timeout: float = TIMEOUT, network: bool = False,
           stdin: str | None = None, upload_pack: str | None = None) -> tuple[int, str, str]:
    """git's exit code, standard output and standard error, both stripped,
    for a caller that tells failures apart; GitError only when git is
    missing or slow. ``network``: a fetch or push, which never prompts for
    credentials."""
    env = _NO_PROMPTS if network else None
    deadline = _local_deadline.get()
    if deadline is not None:
        timeout = min(timeout, deadline - time.monotonic())
        if timeout <= 0:
            raise GitError('Local Git time budget expired')
        # A partial clone may otherwise fetch missing objects during a read.
        env = isolation.lazy_fetch_env(None)
    if (foreign := isolation.foreign_pack_option(args)) is not None:
        raise GitError(f'{path}: refusing {foreign!r}: only Imprint names the program at the other end '
                       'of a fetch or push')
    args = isolation.out_of_submodules(args)
    if upload_pack is not None:  # Imprint's own, for its merge repository's fetch (ADR 0395)
        at = isolation._subcommand_at(args)
        args = (*args[:at + 1], f'--upload-pack={upload_pack}', *args[at + 1:])
    private = None
    if isolation.needs_drivers_off(args):
        settings, listing, private = _drivers_off(path, args, timeout)
        args, route = _push_route(path, isolation.pack_programs(args, listing), timeout)
        env = {**(env or {}), **settings, **route}
        if private is None:  # no repository: a clone or init, whose settings are the person's alone
            env.update(isolation.lazy_fetch_env(listing))
        if deadline is not None:
            timeout = min(timeout, deadline - time.monotonic())
            if timeout <= 0:
                raise GitError('Local Git time budget expired')
    else:
        env = {**(env or {}), **isolation.lazy_fetch_env(None)}
    proc = execute(path, args, env=env, timeout=timeout,
                   stdin=stdin.encode('utf-8') if stdin is not None else None, private=private)
    return (proc.returncode, proc.stdout.decode('utf-8', 'replace').strip(),
            proc.stderr.decode('utf-8', 'replace').strip())


def execute(path: str, args, *, env: dict | None, timeout: float, stdin: bytes | None = None,
            private: git_private.Private | None = None) -> subprocess.CompletedProcess:
    """Run Imprint's git with ``args`` where ``path`` lives, in ``private``'s
    folder when given. GitError when git is missing or slow, when the folder
    cannot be made or was kept (``git_private.Kept``), and when git inside a
    WSL distribution changed and the new one fails Imprint's check."""
    for attempt in (1, 2):
        argv, options = command(path, *args, env=env, private=private)
        try:
            return git_private.run(argv, options, private, timeout=timeout, input=stdin)
        except FileNotFoundError:
            raise GitError(f'{argv[0]} is not installed') from None
        except subprocess.TimeoutExpired:
            raise GitError(f'git did not answer within {timeout:g} seconds on {path}') from None
        except git_private.OtherGit as other:  # git there changed: check the new one, then run once more
            if attempt == 2 or private is None or not private.distro:
                raise GitError(str(other)) from None
            private = dataclasses.replace(private, key=_checked(private.distro))
        except git_private.Refused as error:
            raise GitError(str(error)) from None
    raise AssertionError('unreachable')


def _wsl_git_key(distro: str) -> str:
    """The git ``distro`` runs for Imprint (``git_private.wsl_keys``)."""
    if (known := git_private.wsl_keys.get(distro)) is not None:
        return known
    from . import wsl
    try:
        code, out, err = wsl.call(distro, ['sh', '-c', git_private.KEY_SCRIPT], timeout=TIMEOUT)
    except RuntimeError as error:
        raise GitError(str(error)) from None
    if code or not out.strip():
        raise GitError(f'git is not installed in {distro}' + (f': {err.strip()}' if err.strip() else ''))
    git_private.wsl_keys[distro] = out.strip()
    return out.strip()


def settings_root(distro: str | None) -> str:
    """Where private settings folders are made, as git there names it:
    Imprint's data folder, or ``~/.imprint/git-settings`` in a distribution."""
    if distro:
        from . import wsl
        return posixpath.join(wsl.home(distro), '.imprint', 'git-settings')
    return git_private.native_root()


def _checked(distro: str | None) -> str:
    """The key of the git that runs Imprint's commands there, once it passed
    Imprint's check (``git_private.ensure``); GitError naming that git when
    it failed."""
    try:
        if distro is None:
            return git_private.native_self_check(command=command)
        key = _wsl_git_key(distro)

        def remove(folder: str) -> None:
            from . import wsl
            wsl.call(distro, ['rm', '-rf', '--', folder], timeout=TIMEOUT)

        git_private.ensure(key, distro, lambda: git_private.self_check(
            root=settings_root(distro), distro=distro, key=key, command=command,
            runtime=lambda found: _readable(found, distro), remove=remove))
        return key
    except git_private.Refused as error:
        raise GitError(str(error)) from None
    except RuntimeError as error:  # wsl.home
        raise GitError(str(error)) from None


def _explicit_git_dir(args) -> str | None:
    items = list(args)
    for index, arg in enumerate(items[:isolation._subcommand_at(items) or len(items)]):
        if arg.startswith('--git-dir='):
            return arg.split('=', 1)[1]
        if arg == '--git-dir' and index + 1 < len(items):
            return items[index + 1]
    return None


def private_for(path: str, args, listing: bytes) -> git_private.Private | None:
    """The private settings folder ``args`` run in where ``path`` lives,
    from ``listing`` (``DRIVERS_QUERY``'s output there); None for a clone or
    init, and where no repository is. GitError when git there failed
    Imprint's check (ADR 0422)."""
    if isolation.subcommand(args) in ('clone', 'init'):
        return None
    distro, where = location(path)
    common = git_private.common_dir(where, distro=distro, runtime=lambda found: _readable(found, distro),
                                    git_dir=_explicit_git_dir(args))
    if common is None:
        proc = _read(path, TIMEOUT, 'rev-parse', '--path-format=absolute', '--git-common-dir')
        found = proc.stdout.decode('utf-8', 'surrogateescape').strip()
        if proc.returncode or not found:
            return None
        common = posixpath.normpath(found) if distro else os.path.normpath(found)
    key = _checked(distro)
    return git_private.Private(common=common, copy=git_private.settings_copy(listing), root=settings_root(distro),
                               lfs=git_private.uses_lfs(listing), distro=distro, key=key)


# The network program variables each WSL distribution's ``wsl.exe --exec``
# environment holds, read once per distribution for this process's lifetime,
# as ``wsl.home`` is (ADR 0423). That environment is WSL's own defaults plus
# the variables WSLENV carries from this process's environment; it reads no
# profile or /etc/environment, and nothing in this process changes WSLENV or
# those variables. A change to them on Windows reaches git after this
# process restarts (the dashboard server, or an agent client's MCP server
# or the CLI for landing's background fetches), as it reaches the process
# itself. A failed read is not kept.
_wsl_programs: dict[str, dict[str, str]] = {}


def _wsl_network_programs(distro: str, timeout: float) -> dict[str, str]:
    """Read only the program variables inherited inside the distribution,
    once per distribution (``_wsl_programs``)."""
    if (known := _wsl_programs.get(distro)) is not None:
        return dict(known)
    from . import wsl
    if timeout <= 0:
        raise GitError(f'git did not answer in time in {distro}')
    script = '\n'.join(
        f'if [ "${{{name}+x}}" ]; then printf "{name}=%s\\000" "${name}"; fi'
        for name in isolation.NETWORK_PROGRAM_VARS
    )
    try:
        code, out, _ = wsl.call(distro, ['sh', '-c', script], timeout=timeout)
    except RuntimeError as error:
        raise GitError(str(error)) from None
    if code:
        raise GitError(f'Could not read the Git program environment in {distro}')
    names = set(isolation.NETWORK_PROGRAM_VARS)
    found = {key: value for item in out.split('\0')
             for key, _, value in [item.partition('=')] if key in names}
    _wsl_programs[distro] = found
    return dict(found)


def inherited_network(path: str) -> dict[str, str] | None:
    """The SSH and askpass variables git inherits where it runs on ``path``:
    the WSL distribution's for a folder there (``_wsl_network_programs``),
    else None, which means this process's own. For landing's git, which
    Deploy runs through ``command`` (``adr_landing.configure``)."""
    distro, _ = location(path)
    return _wsl_network_programs(distro, TIMEOUT) if distro else None


def _drivers_off(path: str, args: tuple, timeout: float) -> tuple[dict[str, str], bytes,
                                                                git_private.Private | None]:
    """The private settings folder ``args`` run in (``private_for``; ADR
    0422), and git's environment settings that also replace the merge
    drivers, filters and diff programs the repository's own settings define,
    and keep a status it starts out of submodules (ADR 0387). GitError when
    they cannot be read, or cannot be passed to git exactly, or git failed
    Imprint's check: then no command that could run one does. Also returns
    the settings read."""
    end = time.monotonic() + timeout

    lazy: dict[str, str] = {}
    private: git_private.Private | None = None

    def run_query(*query: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
        left = end - time.monotonic()
        if left <= 0:
            raise GitError(f'git did not answer within {timeout:g} seconds on {path}')
        return execute(path, query, env=lazy, timeout=left, stdin=stdin, private=private)

    def read(*query: str, stdin: bytes | None = None) -> tuple[int, bytes]:
        proc = run_query(*query, stdin=stdin)
        return proc.returncode, proc.stdout

    proc = run_query(*isolation.DRIVERS_QUERY)
    if proc.returncode not in (0, 1):  # 1: nothing matched
        err = proc.stderr.decode('utf-8', 'replace').strip()
        raise GitError(diagnostic('', err, f'git config exited with {proc.returncode}'))
    listing = proc.stdout
    try:
        distro, _ = location(path)
        inherited = _wsl_network_programs(distro, end - time.monotonic()) if distro else None
        # The reads below can themselves fetch an object in a partial clone:
        # in the private folder, with git's own upload program.
        lazy.update(isolation.drivers_env(listing, args, os.environ, inherited_network=inherited))
        private = private_for(path, args, listing)
        if private is None:
            lazy.update(isolation.lazy_fetch_env(listing))
        submodules = isolation.submodules_by_commit_settings(args, listing, read)
        # Inside a WSL distribution command() numbers them from 0 again.
        return isolation.drivers_env(listing, args, os.environ, submodules,
                                     inherited_network=inherited), listing, private
    except isolation.SettingsRefused as error:
        raise GitError(f'{path}: {error}') from None


def _push_route(path: str, args: tuple, timeout: float) -> tuple[tuple, dict[str, str]]:
    """``args`` and environment for a push, by where git will send it (ADR
    0394): every URL of the remote as git rewrites it (``remote get-url
    --push --all``). To paths on this machine alone, the target's
    receive-pack runs with none of its programs (``local_receive_pack``);
    to none, git may reach no path at all (``NETWORK_PROTOCOLS``), which
    also covers a push to a URL that is not a configured remote. A remote
    whose push URLs mix the two is refused. The receive-pack goes into the
    one repository those paths name, its hooks switched off by every name its
    settings define (git 2.54 and later) and by every event (git 2.55 and
    later), and nothing is pushed there when they name a hook after an event
    (``_receiving_repository``, ADR 0397)."""
    if isolation.subcommand(args) != 'push':
        return args, {}
    at, remote = isolation.first_positional(args)
    network = {'GIT_ALLOW_PROTOCOL': isolation.NETWORK_PROTOCOLS}
    if remote is None:
        return args, network
    argv, options = command(path, 'remote', 'get-url', '--push', '--all', '--', remote)
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=timeout, check=False, **options)
    except FileNotFoundError:
        raise GitError(f'{argv[0]} is not installed') from None
    except subprocess.TimeoutExpired:
        raise GitError(f'git did not answer within {timeout:g} seconds on {path}') from None
    urls = [url for url in proc.stdout.decode('utf-8', 'surrogateescape').splitlines() if url] \
        if proc.returncode == 0 else []
    distro, _ = location(path)
    windows = isolation.windows_host() and not distro  # Git for Windows reads a drive letter
    local = [isolation.is_local_url(url, windows) for url in urls]
    if not any(local):
        return args, network
    if not all(local):
        raise GitError(f'{path}: the push URLs of {remote} mix paths on this machine and remote servers; '
                       "Imprint pushes to one or the other")
    try:
        hooks = (isolation.POSIX_NO_HOOKS if distro or not isolation.windows_host()
                 else str(isolation.no_hooks_file()))
    except isolation.NoHooksFileReplaced as error:
        raise GitError(str(error)) from None
    repository, switches = _receiving_repository(path, remote, urls, windows, timeout)
    receive = isolation.local_receive_pack(hooks, repository, switches)
    sub = isolation._subcommand_at(args)
    kept = tuple(arg for arg in args[sub + 1:] if not arg.startswith('--receive-pack'))
    return (*args[:sub + 1], f'--receive-pack={receive}', *kept), {}


# Where git's receive-pack looks for a repository at a path, in its order.
_REPOSITORY_AT = ('/.git', '', '.git/.git', '.git')


def _receiving_repository(path: str, remote: str, urls: list[str], windows: bool,
                          timeout: float) -> tuple[str, list[tuple[str, str]]]:
    """The git folder of the one repository on this machine the push URLs
    of ``remote`` name, found as receive-pack finds one at a path, and the
    switches for every hook name its settings define (ADR 0397), which
    Imprint's own git reads, running no program. GitError for a URL that is
    no absolute path or names no repository, for URLs naming more than one,
    for a folder receive-pack would not take as that repository itself, and
    when its settings name a hook after an event or a hook ``-c`` cannot
    switch off. ``windows``: Git for Windows runs the push."""
    found = set()
    for url in urls:
        named = isolation.local_repository_path(url, windows)
        if named is None:
            raise GitError(f'{path}: {remote} names {url!r}; Imprint pushes to a repository on this machine '
                           'only by its absolute path')
        while len(named) > 1 and named.endswith('/'):
            named = named[:-1]
        repository = next((folder for suffix in _REPOSITORY_AT
                           if (folder := _git_dir(path, named + suffix, timeout))), None)
        if repository is None:
            raise GitError(f'{path}: {url!r}, a push URL of {remote}, names no repository')
        found.add(repository)
    if len(found) != 1:
        raise GitError(f'{path}: the push URLs of {remote} name {len(found)} repositories on this machine; '
                       'Imprint pushes to one')
    repository = found.pop()
    # receive-pack given the folder takes a repository inside it first; a
    # path a shell on Windows could rewrite would reach another folder.
    if isolation.local_repository_path(repository, windows) != repository \
            or _git_dir(path, repository + '/.git', timeout):
        raise GitError(f'{path}: {repository}, where {remote} pushes, is not a folder Imprint can name to '
                       'receive-pack as that repository alone')
    # Read from inside that folder, as receive-pack opens it (``.``): an
    # include conditional on the git folder's path, or relative to the
    # current folder, then adds to this read what it adds to receive-pack's.
    proc = _read(path, timeout, '-C', repository, '--git-dir=.', *isolation.DRIVERS_QUERY)
    if proc.returncode not in (0, 1):  # 1: nothing matched
        err = proc.stderr.decode('utf-8', 'replace').strip()
        raise GitError(diagnostic('', err, f'git config exited with {proc.returncode}'))
    try:
        return repository, isolation.receive_hooks_off(proc.stdout, windows)
    except isolation.SettingsRefused as error:
        raise GitError(f'{path}: {repository}, where {remote} pushes: {error}') from None


def _git_dir(path: str, folder: str, timeout: float) -> str | None:
    """The absolute git folder git opens as the repository at ``folder``
    (a git folder, or a file naming one); None when it opens none."""
    proc = _read(path, timeout, f'--git-dir={folder}', 'rev-parse', '--absolute-git-dir')
    found = proc.stdout.decode('utf-8', 'surrogateescape').strip()
    return found if proc.returncode == 0 and found else None


def _read(path: str, timeout: float, *args: str) -> subprocess.CompletedProcess:
    """Imprint's git running ``args``, a read that starts no program, where
    ``path`` lives."""
    argv, options = command(path, *args, env=isolation.lazy_fetch_env(None))
    try:
        return subprocess.run(argv, capture_output=True, timeout=timeout, check=False, **options)
    except FileNotFoundError:
        raise GitError(f'{argv[0]} is not installed') from None
    except subprocess.TimeoutExpired:
        raise GitError(f'git did not answer within {timeout:g} seconds on {path}') from None


def diagnostic(out: str, err: str, fallback: str) -> str:
    lines = (err or out or fallback).splitlines()
    return next((line for line in lines if line.startswith(('fatal:', 'error:'))),
                next((line for line in out.splitlines() if line.startswith('CONFLICT')), lines[0]))


def run(path: str, *args: str, timeout: float = TIMEOUT, network: bool = False,
        upload_pack: str | None = None) -> str:
    """git's standard output, stripped; GitError when git is missing, slow or
    fails. ``network``: a fetch or push, which never prompts for credentials.
    ``upload_pack``: the program a fetch from a repository on this machine
    runs there, given by Imprint itself."""
    code, out, err = result(path, *args, timeout=timeout, network=network, upload_pack=upload_pack)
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
    return remote if remote and remote != '.' and isolation.remote_name_ok(remote) else None


def _settings(path: str) -> bytes:
    """Every setting git reads in the folder's repository, with its scope
    (``DRIVERS_QUERY``'s output); GitError when they cannot be read."""
    argv, options = command(path, *isolation.DRIVERS_QUERY, env=isolation.lazy_fetch_env(None))
    try:
        proc = subprocess.run(argv, capture_output=True, timeout=TIMEOUT, check=False, **options)
    except FileNotFoundError:
        raise GitError(f'{argv[0]} is not installed') from None
    except subprocess.TimeoutExpired:
        raise GitError(f'git did not answer within {TIMEOUT:g} seconds on {path}') from None
    if proc.returncode not in (0, 1):  # 1: nothing matched
        err = proc.stderr.decode('utf-8', 'replace').strip()
        raise GitError(diagnostic('', err, f'git config exited with {proc.returncode}'))
    return proc.stdout


def _lfs_upload(path: str, remote: str, commit: str) -> None:
    """Upload LFS objects for a configured LFS checkout before publishing its ref."""
    code, out, err = result(path, 'config', '--null', '--name-only', '--get-regexp', r'^(filter\.lfs\.|lfs\.)')
    if code == 1:  # no matching configuration
        return
    if code:
        raise GitError(diagnostic(out, err, f'git config exited with {code}'))
    names = out.lower().split('\0')
    if not any(name.startswith('filter.lfs.') for name in names):
        return
    if any(isolation.lfs_upload_runs_program(name) for name in names):
        raise GitError('Imprint cannot upload Git LFS objects with custom transfers or extensions configured')
    # git-lfs asks the remote for its branches with a git of its own, which
    # takes the program at the other end from the repository's settings, so
    # none may be named there (ADR 0394). The route is decided first, so a
    # push Imprint refuses sends no objects either.
    if isolation.lazy_fetch_env(_settings(path)):
        raise GitError('Imprint cannot upload Git LFS objects while the repository\'s own settings '
                       'name the program at the other end of a fetch')
    _push_route(path, ('push', '--', remote), TIMEOUT)
    run(path, '-c', 'alias.lfs=', '-c', 'lfs.basictransfersonly=true',
        '-c', 'lfs.allowincompletepush=false', 'lfs', 'push', '--', remote, commit,
        timeout=NETWORK_TIMEOUT, network=True)


def push_ref(path: str, remote: str, source: str, destination: str, *,
             expected: str | None = None) -> tuple[int, str, str]:
    """Publish one commit, optionally with a lease, after its LFS upload succeeds."""
    commit = run(path, 'rev-parse', '--verify', f'{source}^{{commit}}')
    _lfs_upload(path, remote, commit)
    lease = (f'--force-with-lease={destination}:{expected}',) if expected is not None else ()
    return result(path, 'push', '--quiet', *lease, '--', remote, f'{commit}:{destination}',
                  timeout=NETWORK_TIMEOUT, network=True)


def push_branch(path: str, remote: str, branch: str) -> None:
    """Push ``branch`` to the same name on ``remote``, never with force (ADR 0238)."""
    ref = f'refs/heads/{branch}'
    code, out, err = push_ref(path, remote, ref, ref)
    if code:
        raise GitError(diagnostic(out, err, f'git push exited with {code}'))


def remote_tip(path: str, remote: str, branch: str) -> str | None:
    """The commit ``branch`` names on ``remote``: '' when the remote has no
    such branch, None when the remote could not be asked."""
    code, out, _ = result(path, 'ls-remote', remote, f'refs/heads/{branch}', timeout=NETWORK_TIMEOUT, network=True)
    if code != 0:
        return None
    return out.split()[0] if out.strip() else ''


def fetch_branch(path: str, remote: str, branch: str) -> str | None:
    """Fetch ``branch`` from ``remote`` into its remote-tracking ref, so its
    commits are here (ADR 0238). Returns the commit the fetch itself wrote to
    that ref, as git reports it, rather than the ref read afterwards, which
    anything writing the repository's refs could move meanwhile; None from a
    git older than 2.41, which has no report to read."""
    tracking = f'refs/remotes/{remote}/{branch}'
    refspec = f'+refs/heads/{branch}:{tracking}'
    code, out, err = result(path, 'fetch', '--porcelain', '--verbose', '--no-tags', remote, refspec,
                            timeout=NETWORK_TIMEOUT, network=True)
    if code == 129 and 'porcelain' in err:  # git before 2.41
        run(path, 'fetch', '--quiet', '--no-tags', remote, refspec, timeout=NETWORK_TIMEOUT, network=True)
        return None
    if code:
        raise GitError(diagnostic(out, err, f'git exited with {code}'))
    # "<flag> <old> <new> <ref>", the flag a space for a fast-forward.
    reported = [line.split() for line in out.splitlines() if line.endswith(f' {tracking}')]
    return next((fields[-2] for fields in reported if len(fields) >= 3 and fields[0] != '!'), None)


def is_ancestor(path: str, older: str, newer: str) -> bool:
    """Whether ``older`` is in ``newer``'s history (or is it)."""
    code, _, err = result(path, 'merge-base', '--is-ancestor', older, newer)
    if code not in (0, 1):
        raise GitError((err or f'git exited with {code}').splitlines()[-1])
    return code == 0


def landing_merge(path: str, work: str, target: str) -> str | None:
    """The merge on ``target``'s first-parent line that brought ``work`` in
    (T-z4vek): the oldest commit of that line holding ``work``, when its
    first parent does not. None when ``work`` is on the line itself (a
    fast-forward, or a commit made on the base), or is not in ``target``."""
    line = run(path, 'rev-list', '--first-parent', f'{work}..{target}').split()
    after = set(run(path, 'rev-list', '--ancestry-path', f'{work}..{target}').split())
    oldest = next((commit for commit in reversed(line) if commit in after), None)
    if oldest is None:
        return None
    parents = run(path, 'rev-list', '--parents', '-n', '1', oldest).split()[1:]
    return oldest if len(parents) > 1 and not is_ancestor(path, work, parents[0]) else None


def tree_id(path: str, commit: str) -> str:
    """The tree object ``commit`` points at."""
    return run(path, 'rev-parse', f'{commit}^{{tree}}')


def _object_id(line: str) -> bool:
    return len(line) in (40, 64) and all(c in '0123456789abcdef' for c in line)


def merged_tree(path: str, ours: str, theirs: str, *, merge_base: str | None = None,
                ours_wins: bool = False) -> str | None:
    """The tree of merging ``theirs`` into ``ours``, or None when the merge
    conflicts or git cannot produce one. ``merge_base``: the commit the
    merge takes as their common start instead of git's own merge base, so
    only the changes ``theirs`` made since it are brought in (ADR 0306).
    ``ours_wins`` (``-Xours``): a conflicting hunk keeps ``ours``."""
    code, out, _ = result(path, 'merge-tree', '--write-tree', *(['-Xours'] if ours_wins else []),
                          *([f'--merge-base={merge_base}'] if merge_base else []), ours, theirs)
    line = (out.splitlines() or [''])[0].strip()
    return line if code == 0 and _object_id(line) else None


def merge_tree_ours(path: str, base: str, work: str) -> str | None:
    """The tree of merging ``work`` into ``base`` with ``-Xours`` (conflicting
    hunks keep ``base``), or None when git cannot produce one. Used to tell
    whether bringing ``work`` in would change ``base``'s tree (ADR 0286)."""
    return merged_tree(path, base, work, ours_wins=True)


def content_noop(path: str, base: str, work: str) -> bool:
    """Whether merging ``work`` into ``base`` with ``-Xours`` leaves ``base``'s
    tree unchanged: every change in ``work`` is already in ``base`` or
    conflicts with a later change there (ADR 0286)."""
    tree = merge_tree_ours(path, base, work)
    return tree is not None and tree == tree_id(path, base)


EMPTY_BLOB = 'e69de29bb2d1d6434b8b29ae775ad8c2e48c5391'


def holds_changes(path: str, at: str, work: str, *, since: str, ours_wins: bool = False) -> bool:
    """Whether ``at`` already holds the changes ``work`` made since the
    commit ``since``: bringing only those in leaves ``at``'s tree as it is
    (ADR 0306). ``ours_wins``, for work a commit in ``at`` names: a hunk that
    a later change there conflicts with keeps ``at``'s side, and a file the
    work adds that ``at`` holds, byte for byte, under another path counts as
    there, as a migration renumbered when it landed is."""
    tree = merged_tree(path, at, work, merge_base=since, ours_wins=ours_wins)
    if tree is None:
        return False
    target = tree_id(path, at)
    if tree == target:
        return True
    if not ours_wins:
        return False
    code, out, _ = result(path, 'diff-tree', '-r', '--no-renames', target, tree)
    if code != 0:
        return False
    added = []
    for line in out.splitlines():
        fields = line.partition('\t')[0].split()
        if len(fields) < 5 or fields[4] != 'A' or fields[3] == EMPTY_BLOB:
            return False  # changed or removed there, or an empty file that says nothing
        added.append(fields[3])
    if not added:
        return False
    code, out, _ = result(path, 'ls-tree', '-r', target)
    held = {fields[2] for line in out.splitlines() if len(fields := line.partition('\t')[0].split()) >= 3}
    return code == 0 and all(blob in held for blob in added)


def _reverted_since(path: str, tip: str, landed: str, subject: str, needles: list[str]) -> bool:
    """Recognize Git's revert message and subject-only reverts of the match."""
    for _, message in naming_log(path, f'{landed}..{tip}', [landed, subject, *needles]):
        title = message.split('\n', 1)[0].strip().lower()
        body = message.lower()
        if f'this reverts commit {landed}' in body or (
                title.startswith('revert') and (
                    (subject and subject.lower() in title) or any(needle.lower() in body for needle in needles))):
            return True
    return False


def rebased_into(path: str, tip: str, work: str, *, start: str, needles: list[str],
                 since: float | None = None) -> str | None:
    """A base commit representing a rebase of all the Task's own commits.

    Patch equivalence covers clean picks. Changed patches need a matching
    subject and a clean, unchanged merge of that one patch into the match,
    where later edits cannot interfere (ADRs 0306, 0319).
    """
    code, out, _ = result(path, 'cherry', tip, work, start)
    if code != 0 or not out:
        return None
    own = [line.split() for line in out.splitlines()]
    matches = []
    if any(mark == '-' for mark, _ in own):
        code, out, _ = result(path, 'log', '--format=%m%H%x09%s', '--left-only',
                              '--cherry-mark', '--no-merges', f'{tip}...{work}')
        if code != 0:
            return None
        for line in out.splitlines():
            marked, _, subject = line.partition('\t')
            if marked.startswith('=') and _object_id(landed := marked[1:]):
                if _reverted_since(path, tip, landed, subject, needles):
                    return None
                matches.append(landed)
        if not matches:
            return None

    for mark, commit in own:
        if mark == '-':
            continue
        code, subject, _ = result(path, 'show', '-s', '--format=%s', commit)
        if code != 0 or not subject:
            return None
        for landed, message in naming_log(path, f'{work}..{tip}', [subject], since=since):
            if (message.split('\n', 1)[0].strip() == subject
                    and holds_changes(path, landed, commit, since=f'{commit}^')
                    and not _reverted_since(path, tip, landed, subject, needles)):
                matches.append(landed)
                break
        else:
            return None
    return matches[0] if matches else None


def commits_naming(path: str, base: str, needles: list[str], *, since: float | None = None) -> list[str]:
    """Commits reachable from ``base`` whose subject or body names one of
    ``needles`` (Task id, branch, …), newest first; optionally only those
    after ``since`` (unix time). Empty when there are none or git refuses."""
    return [sha for sha, _ in naming_log(path, base, needles, since=since)]


def naming_log(path: str, base: str, needles: list[str], *, since: float | None = None) -> list[tuple[str, str]]:
    """``commits_naming``'s commits, newest first, each with its message."""
    if not needles:
        return []
    import datetime
    args = ['log', '--format=%H%x1f%B%x1e', '--fixed-strings', '-i', *([f'--since={datetime.datetime.fromtimestamp(since, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}'] if since else [])]
    for needle in dict.fromkeys(n for n in needles if n):
        args.append(f'--grep={needle}')
    args.append(base)
    code, out, _ = result(path, *args)
    if code != 0:
        return []
    found = []
    for record in out.split('\x1e'):
        sha, _, message = record.strip('\n').partition('\x1f')
        if _object_id(sha.strip()):
            found.append((sha.strip(), message))
    return found


def tip_of(path: str, ref: str) -> str | None:
    """The commit ``ref`` names, or None when it is not here."""
    code, out, _ = result(path, 'rev-parse', '--verify', f'{ref}^{{commit}}')
    return out if code == 0 and out else None


def base_tip(path: str, base: str, *, refresh: bool) -> tuple[str, str | None]:
    """Return the base commit and any refresh error. When the fetch fails, the
    commit is the remote's tip as Imprint itself last fetched it here, never
    the remote-tracking ref, which anything that writes the repository's refs
    can move; NeverFetched when Imprint has fetched none, raised again
    without a fetch for ``NEVER_FETCHED_RETRY`` after it."""
    remote = upstream_remote(path, base)
    if remote:
        code, ref, _ = result(path, 'config', '--get', f'branch.{base}.merge')
        if code != 0 or not ref.startswith('refs/heads/'):
            raise GitError(f'Cannot determine the upstream branch for {base}')
        branch = ref.removeprefix('refs/heads/')
        ref = f'refs/remotes/{remote}/{branch}'
        if refresh:
            _still_unfetched(path, remote, branch)
            try:
                fetched = fetch_branch(path, remote, branch)
            except GitError as error:
                logging.getLogger(__name__).warning("Could not refresh %s/%s in %s: %s",
                                                    remote, branch, path, error)
                return _fetched_before(path, remote, branch, error), str(error)
            tip = run(path, 'rev-parse', '--verify', f'{fetched or ref}^{{commit}}')
            from . import store
            repository = _repository(path)
            store.remember_fetched(repository, remote, branch, tip)
            _never_fetched.pop((repository, remote, branch), None)
            return tip, None
    else:
        # A Task first dispatched from a detached HEAD records that commit as its base.
        ref = base if len(base) in (40, 64) and all(c in '0123456789abcdef' for c in base) else f'refs/heads/{base}'
    return run(path, 'rev-parse', '--verify', f'{ref}^{{commit}}'), None


def _repository(path: str) -> str:
    """The repository's git folder, which its main checkout and worktrees share."""
    return run(path, 'rev-parse', '--path-format=absolute', '--git-common-dir')


class NeverFetched(GitError):
    """A fetch failed, and Imprint has no earlier fetch of the branch here to
    start from; ``fetch_error`` is the fetch's own error."""

    def __init__(self, message: str, fetch_error: str):
        super().__init__(message)
        self.fetch_error = fetch_error


# A branch Imprint has never fetched here, whose fetch failed, is not fetched
# again for this long: every Task of its project is passed over meanwhile
# with the same error, without a fetch each.
NEVER_FETCHED_RETRY = 300.0
_never_fetched: dict[tuple[str, str, str], tuple[float, NeverFetched]] = {}


def _fetched_before(path: str, remote: str, branch: str, error: GitError) -> str:
    from . import store
    repository = _repository(path)
    tip = store.fetched_tip(repository, remote, branch)
    if tip and has_commit(path, tip):
        return tip
    never = NeverFetched(f'could not fetch {branch} from {remote} ({error}), '
                         'and Imprint has not fetched it here before to start from', str(error))
    _never_fetched[repository, remote, branch] = time.monotonic(), never
    raise never


def _still_unfetched(path: str, remote: str, branch: str) -> None:
    """Raise the last NeverFetched of this branch again while it is recent."""
    if not _never_fetched:
        return
    held = _never_fetched.get((_repository(path), remote, branch))
    if held is not None and time.monotonic() - held[0] < NEVER_FETCHED_RETRY:
        raise NeverFetched(str(held[1]), held[1].fetch_error)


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
    return remote if remote and remote != '.' and isolation.remote_name_ok(remote) else None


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
