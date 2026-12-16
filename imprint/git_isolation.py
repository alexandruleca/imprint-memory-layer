"""How Imprint runs its own git (the Dispatcher's, Deploy's and the landing
script's): history as the remote has it, and no hook, fsmonitor program,
merge driver, filter or diff program that the repository's settings name.

A replace ref, a grafts file or a commit-graph file in the repository, which
a session may write, would otherwise change what Imprint checks out, merges,
pushes and counts as an ancestor while every commit id stays the reviewed one.
A hook, or an fsmonitor program, that the repository's settings name may sit
inside the worktree being merged. Hooks the settings define themselves (git
2.54 and later) run whatever ``core.hooksPath`` says, so every one is
switched off by its event and by its name, and no command that could start
one runs under settings that name a hook after an event (ADR 0397).

Where nothing can be made: on Linux, macOS and inside WSL, ``/dev/null`` is a
device, so git finds no file or folder under it. Git for Windows maps only the
exact string ``/dev/null`` to NUL; a path under it is a folder on the current
drive that any local user may create. There, git reads its grafts from
``/dev/null`` itself, which is empty, and looks for hooks under an empty file
in Imprint's data directory, under which nothing can be made either: not by
git-lfs, which installs its hooks where ``core.hooksPath`` points whenever its
filter runs, nor by any other program a command starts (ADR 0396).
"""

from __future__ import annotations

import os
import re
import shlex
import stat
import sys
import urllib.parse
from pathlib import Path

POSIX_NO_GRAFTS = '/dev/null/no-grafts'  # under a device: no such file, and git says nothing
POSIX_NO_HOOKS = '/dev/null'  # git finds no hook under a device
WINDOWS_NO_GRAFTS = '/dev/null'  # NUL to Git for Windows: an empty grafts file
# In Imprint's data directory: a file, so no hook can be put under it. Earlier
# releases used an empty folder named git-no-hooks, which is no longer read.
NO_HOOKS_FILE = 'git-no-hooks-file'

# submodule.recurse: no checkout, reset or merge goes on inside a submodule,
# whose own settings Imprint never reads (ADR 0387). The empty aliases: a
# remote helper for an allowed transport (file::, ssh::, http::, https::)
# that git does not ship falls back to an alias of its name, which the
# repository's settings could define (ADR 0394).
# core.unsetenvvars: Git for Windows removes the variables it names before it
# starts a child git, and a repository naming GIT_CONFIG_PARAMETERS would take
# these settings away from merges' and fetches' children; git's own default.
_ALWAYS = ('git', '--no-replace-objects', '-c', 'core.commitGraph=false', '-c', 'core.fsmonitor=false',
           '-c', 'submodule.recurse=false', '-c', 'alias.remote-file=', '-c', 'alias.remote-ssh=',
           '-c', 'alias.remote-http=', '-c', 'alias.remote-https=', '-c', 'core.unsetenvvars=PERL5LIB')
# Reading an empty grafts file still prints git's notice that grafts are deprecated.
_QUIET_GRAFTS = ('advice.graftFileDeprecated', 'false')

# Every hook event git knows (githooks(5), git 2.56). Since git 2.54 settings
# can define a hook themselves (hook.<name>.command, run on each
# hook.<name>.event), which core.hooksPath does not reach; since git 2.55
# hook.<event>.enabled=false switches off every hook of an event, whoever's
# settings define it, unless the settings also give a hook that event's name,
# which Imprint's git refuses (``hooks_off``). Older git ignores these keys
# (ADR 0397).
HOOK_EVENTS = (
    'applypatch-msg', 'pre-applypatch', 'post-applypatch', 'pre-commit', 'pre-merge-commit',
    'prepare-commit-msg', 'commit-msg', 'post-commit', 'pre-rebase', 'post-checkout', 'post-merge',
    'pre-push', 'pre-receive', 'update', 'proc-receive', 'post-receive', 'post-update',
    'reference-transaction', 'push-to-checkout', 'pre-auto-gc', 'post-rewrite', 'sendemail-validate',
    'fsmonitor-watchman', 'p4-changelist', 'p4-prepare-changelist', 'p4-post-changelist', 'p4-pre-submit',
    'post-index-change')
# Every event's switch, and the name switch of the hook whose name is empty
# ([hook ""]; git 2.54 also reads a bare [hook] section as it), on every
# command and every receive-pack Imprint starts. Older git takes these keys
# without a word (ADR 0397).
_EVENTS_OFF = (*(f'hook.{event}.enabled=false' for event in HOOK_EVENTS), 'hook..enabled=false')
HOOK_EVENTS_OFF = tuple(arg for setting in _EVENTS_OFF for arg in ('-c', setting))
# A hook the settings define, by its name: hook.<name>.<variable>, the name
# kept as written (git compares it case for case), the empty one included.
_HOOK_NAME = re.compile(r'^hook\.(.*)\.([^.]+)$', re.S)
# The variables that make a name a hook's to git 2.55 and later, whatever its
# events; on an event's name, ``hooks_off`` refuses them.
_DEFINES_A_HOOK = ('command', 'parallel')


class NoHooksFileReplaced(OSError):
    """What Imprint points git's hooks at on Windows is no longer a file:
    Imprint runs no git there until the person looks at what took its place."""


def windows_host() -> bool:
    return sys.platform == 'win32'


def no_hooks_file() -> Path:
    """The file git looks for hooks under on Windows, made empty when missing;
    NoHooksFileReplaced when something else (a folder, a link) took its place."""
    from . import config
    path = config.get_data_dir() / NO_HOOKS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, 'x', encoding='utf-8'):
            pass
    except OSError:  # FileExistsError; on Windows, PermissionError when a folder is there
        if not os.path.lexists(path):
            raise
    if not stat.S_ISREG(os.lstat(path).st_mode):
        raise NoHooksFileReplaced(f'{path} must be a plain file, which git can find no hook under, and is not: '
                                  'Istaryo runs no git until it is removed or a plain file again')
    return path


def prefix(windows: bool | None = None) -> tuple[str, ...]:
    """git's arguments before ``-C`` for Imprint's own git. ``windows``: run
    by Git for Windows (default: this process's platform); False for git
    inside a WSL distribution."""
    if windows_host() if windows is None else windows:
        return (*_ALWAYS, '-c', '='.join(_QUIET_GRAFTS), '-c', f'core.hooksPath={no_hooks_file()}',
                *HOOK_EVENTS_OFF)
    return (*_ALWAYS, '-c', f'core.hooksPath={POSIX_NO_HOOKS}', *HOOK_EVENTS_OFF)


def env(windows: bool | None = None) -> dict[str, str]:
    """The environment Imprint's own git adds to its process's."""
    windows = windows_host() if windows is None else windows
    return {'GIT_GRAFT_FILE': WINDOWS_NO_GRAFTS if windows else POSIX_NO_GRAFTS}


# The transports Imprint's own git may use, whatever a repository's settings
# allow: never ext:: or fd::, which run a command, nor git://, whose proxy
# command a repository's settings can name (ADR 0394).
ALLOWED_PROTOCOLS = 'https:http:ssh:file'
# For a push to no path on this machine: git refuses any URL it resolves to a
# path by itself, whatever Imprint's reading of the URLs (ADR 0394).
NETWORK_PROTOCOLS = 'https:http:ssh'


def own_env(windows: bool | None = None) -> dict[str, str]:
    """The environment Imprint's own git commands add: ``env`` and the
    transports they may use."""
    return {**env(windows), 'GIT_ALLOW_PROTOCOL': ALLOWED_PROTOCOLS}


def session_env(environ: dict[str, str], windows: bool) -> dict[str, str]:
    """What a Dispatched session's environment gains so its git reads the
    history Imprint merges: no replace refs and no grafts file. On Windows the
    notice about the empty grafts file is turned off through git's own
    environment settings, after any the session already has."""
    added = {'GIT_NO_REPLACE_OBJECTS': '1', **env(windows)}
    if windows:
        try:
            count = int(environ.get('GIT_CONFIG_COUNT') or 0)
        except ValueError:
            count = 0
        key, value = _QUIET_GRAFTS
        added.update({'GIT_CONFIG_COUNT': str(count + 1), f'GIT_CONFIG_KEY_{count}': key,
                      f'GIT_CONFIG_VALUE_{count}': value})
    return added


def native_command(path: str, *args: str, extra: dict | None = None) -> tuple[list[str], dict]:
    """argv and subprocess options for Imprint's own git in a folder of this
    machine's own file system."""
    return [*prefix(), '-C', path, *args], {'env': {**os.environ, **own_env(), **(extra or {})}}


# Programs a repository's settings can name for its content: a merge driver,
# a clean/smudge filter, a diff program. A Task branch's .gitattributes picks
# them, so Imprint's own git replaces those the repository's own settings
# define (ADR 0387); the person's global and system settings stay.
DRIVER_KEYS = r'^(merge\..+\.driver|filter\..+\.(clean|smudge|process)|diff\..+\.(textconv|command))$'
# Every setting, filtered here: git's own --get-regexp skips names that are
# not valid text in its locale.
DRIVERS_QUERY = ('config', '-z', '--show-scope', '--list')
_DRIVER = re.compile(DRIVER_KEYS, re.S)
# What git-lfs itself writes, kept wherever it is set, unless the repository's
# own settings name a program git-lfs would run for it: an extension or a
# custom transfer.
_LFS = re.compile(r'^git-lfs (clean|smudge|filter-process)( -- %f)?$')
_LFS_PROGRAM = re.compile(r'^lfs\.(extension\..+\.(clean|smudge)|customtransfer\..+\.path)$', re.S)
_REPOSITORYS_OWN = ('local', 'worktree')
# A replaced merge driver merges as git itself does, with its conflict
# markers; a file merge-file refuses (a binary one) is an ordinary conflict
# keeping ours, as git's own merge leaves it.
GITS_OWN_MERGE = 'git merge-file --marker-size=%L %A %O %B || exit 1'
# git's -X choices merge-file takes too; git passes none to a merge driver.
_FAVOR = ('ours', 'theirs')
# Commands that read refs, commits or settings and never check out, merge or
# diff file content, nor reach a remote, so no program the settings name runs.
# They also never fetch a missing object from a promisor remote, whose
# upload program the repository's settings could name (ADR 0394). None
# writes a ref, which runs the reference-transaction hook (ADR 0397):
# ``remote`` and ``symbolic-ref`` only in the forms that read (``_writes_ref``).
_SAFE = frozenset({
    'check-ref-format', 'config', 'count-objects', 'for-each-ref',
    'merge-base', 'name-rev', 'remote', 'rev-list', 'rev-parse',
    'show-ref', 'symbolic-ref', 'var', 'version'})
# cat-file asking only whether an object is there, its type or size.
_PRESENCE = ('-e', '-t', '-s')
# Programs whose effective choice comes from the person's global or system
# settings, with safe defaults when the person sets none.
# Aliases share a slot.
_PERSONS_OWN = (
    (re.compile(r'^gpg\.(openpgp\.)?program$'), 'gpg.openpgp.program', 'gpg'),
    (re.compile(r'^gpg\.x509\.program$'), 'gpg.x509.program', 'gpgsm'),
    (re.compile(r'^gpg\.ssh\.program$'), 'gpg.ssh.program', 'ssh-keygen'),
    (re.compile(r'^gpg\.ssh\.defaultkeycommand$'), 'gpg.ssh.defaultkeycommand', ''),
    # Run for an alternate object store's refs in a fetch; ``true`` lists none.
    (re.compile(r'^core\.alternaterefscommand$'), 'core.alternaterefscommand', 'true'),
)
# The program at the other end of a fetch or push, which runs here over a local
# path: git takes the first remote.<name>.uploadpack or .receivepack it reads,
# so only the command line's option outranks the repository's (ADR 0394).
_PACK_PROGRAMS = {
    'fetch': ('uploadpack', '--upload-pack', 'git-upload-pack'),
    'pull': ('uploadpack', '--upload-pack', 'git-upload-pack'),
    'ls-remote': ('uploadpack', '--upload-pack', 'git-upload-pack'),
    'push': ('receivepack', '--receive-pack', 'git-receive-pack'),
}


def _subcommand_at(args) -> int | None:
    items = list(args)
    index = 0
    while index < len(items):
        if items[index] in ('-c', '-C', '--git-dir', '--work-tree', '--namespace', '--attr-source'):
            index += 2
        elif not items[index].startswith('-'):
            return index
        else:
            index += 1
    return None


def subcommand(args) -> str | None:
    """The git subcommand in ``args``, past leading options such as ``-c``."""
    at = _subcommand_at(args)
    return None if at is None else list(args)[at]


# What keeps each command out of submodules, whose own settings Imprint never
# reads, and the option that would already say so.
_OUT_OF_SUBMODULES = {
    'status': ('--ignore-submodules=dirty', '--ignore-submodules'),
    'diff': ('--ignore-submodules=dirty', '--ignore-submodules'),
    'fetch': ('--no-recurse-submodules', '--recurse-submodules'),
    'pull': ('--no-recurse-submodules', '--recurse-submodules'),
    'push': ('--recurse-submodules=no', '--recurse-submodules'),
}


def out_of_submodules(args) -> tuple:
    """``args`` keeping git out of every submodule or nested repository of
    the worktree, whose own settings Imprint never reads: a status or diff
    judges each by its commit alone (``--ignore-submodules=dirty``; ADR 0387),
    and a fetch or push goes on in none (ADR 0394). The command line's choice
    outranks ``.gitmodules`` and the repository's settings."""
    args = tuple(args)
    at = _subcommand_at(args)
    if at is None or args[at] not in _OUT_OF_SUBMODULES:
        return args
    option, already = _OUT_OF_SUBMODULES[args[at]]
    if any(arg.startswith(already) or arg == '--no-recurse-submodules' for arg in args[at + 1:]):
        return args
    return (*args[:at + 1], option, *args[at + 1:])


def needs_drivers_off(args) -> bool:
    """Whether ``args`` may check out, merge or diff file content, or reach a
    remote, and so run a program the repository's settings name."""
    command = subcommand(args)
    if command == 'hash-object' and '--no-filters' in args:
        return False
    if command in ('remote', 'symbolic-ref') and _writes_ref(args):
        return True
    if command == 'cat-file':
        return not any(arg in _PRESENCE for arg in args) or any(arg in ('--filters', '--textconv') for arg in args)
    if command == 'worktree':
        return not _lists_worktrees(args)
    return command not in _SAFE


def _lists_worktrees(args) -> bool:
    """Whether a ``worktree`` command is ``worktree list``, which reads each
    worktree's HEAD and starts nothing; a private settings folder would
    stand in its listing for the main worktree's path (ADR 0424)."""
    args = tuple(args)
    at = _subcommand_at(args) or 0
    return next((arg for arg in args[at + 1:] if not arg.startswith('-')), None) == 'list'


def _writes_ref(args) -> bool:
    """Whether a ``remote`` or ``symbolic-ref`` command may write a ref: any
    ``remote`` but its listing and ``get-url``, a ``symbolic-ref`` that
    deletes or is given a target."""
    args = tuple(args)
    at = _subcommand_at(args) or 0
    rest = args[at + 1:]
    positional = [arg for arg in rest if not arg.startswith('-')]
    if args[at] == 'remote':
        return bool(positional) and positional[0] != 'get-url'
    return len(positional) > 1 or any(arg in ('-d', '--delete') for arg in rest)


def lazy_fetch_env(listing: bytes | None) -> dict[str, str]:
    """``GIT_NO_LAZY_FETCH`` for a command: always for one that reads no
    settings first (``listing`` None), and whenever the repository's own
    settings name the program at the other end of a fetch, which git's own
    fetch of a missing object would run with no option to replace it.

    A command that reads no settings first reaches no remote, so it also
    gets no transport (``GIT_ALLOW_PROTOCOL`` empty): a git that ignores
    ``GIT_NO_LAZY_FETCH`` would fetch a missing object with the
    repository's own ssh, askpass and credential programs. Every git before
    2.45.0 ignores it except the May 2024 security releases (2.39.4,
    2.40.2, 2.41.1, 2.42.2, 2.43.4, 2.44.1; Ubuntu's 2.43.0-1ubuntu7.1 and
    later), so keep this guard while such a git can run."""
    if listing is None:
        return {'GIT_NO_LAZY_FETCH': '1', 'GIT_ALLOW_PROTOCOL': ''}
    if any(scope in _REPOSITORYS_OWN and key.startswith('remote.') and key.endswith('.uploadpack')
           for scope, key, _ in _entries(listing)):
        return {'GIT_NO_LAZY_FETCH': '1'}
    return {}


def is_local_url(url: str, windows: bool = False) -> bool:
    """Whether git reaches ``url`` as a repository on this machine's file
    system, as git itself decides: ``file://``, a drive letter when Git for
    Windows runs it (``windows``; with or without a slash after it), or a
    path with no ``:`` before its first ``/`` (``host:path`` is ssh, ``g:x``
    too elsewhere). ``<scheme>::`` names a remote helper and ``<scheme>://``
    a transport, whatever follows."""
    if url.startswith('file://'):
        return True
    if re.match(r'^[A-Za-z][A-Za-z0-9+.-]*::', url) or re.match(r'^[A-Za-z][A-Za-z0-9+.-]*://', url):
        return False
    if windows and re.match(r'^[A-Za-z]:', url):
        return True
    colon, slash = url.find(':'), url.find('/')
    return colon < 0 or 0 <= slash < colon


def local_receive_pack(hooks_path: str, repository: str, hooks=()) -> str:
    """The receive-pack a push to ``repository``, the git folder of a
    repository on this machine, runs. That repository's settings may be
    anyone's, so none of the programs they can name for a receive runs: no
    hooks (none by event, nor by any name in ``hooks``, the switches
    ``receive_hooks_off`` gives for its settings; ADR 0397), no alternate refs
    command, no fetch of an object it lacks, no gc after the push, and no
    update of a branch it has checked out, which would run its filters (ADR
    0394).

    It receives into ``repository`` itself, the folder whose settings Imprint
    read, not into one git derives from the URL: git appends the path it
    derived to this command, which a shell runs, and the function takes it as
    an argument it never uses."""
    switches = ' '.join(f'-c {setting}' for setting in _EVENTS_OFF)
    names = ''.join(f' -c {shlex.quote(f"{key}={value}")}' for key, value in dict.fromkeys(hooks))
    receive = (f'GIT_NO_LAZY_FETCH=1 git -c core.hooksPath={shlex.quote(hooks_path)} {switches}{names} '
               '-c core.alternateRefsCommand=true -c receive.autogc=false -c core.fsmonitor=false '
               '-c core.unsetenvvars=PERL5LIB -c receive.denyCurrentBranch=refuse '
               f'receive-pack {shlex.quote(repository)}')
    return f'imprint_receive_pack() {{ {receive}; }}; imprint_receive_pack'


def local_repository_path(url: str, windows: bool = False) -> str | None:
    """The absolute path a URL ``is_local_url`` accepts names, from which
    Imprint finds the repository a push to it reaches; None for one Imprint
    pushes to no repository by: a relative or ``~`` path, a ``file://`` URL
    naming a host, and, where Git for Windows runs (``windows``), any path but
    one that starts with a drive letter and holds no ``:``, ``;`` or ``=``
    after it, as the shell that starts receive-pack there may rewrite others."""
    path = url
    if url.startswith('file://'):
        path = urllib.parse.unquote_to_bytes(url[len('file://'):]).decode('utf-8', 'surrogateescape')
        if windows and re.match(r'^/[A-Za-z]:/', path):
            path = path[1:]  # file:///C:/x
    if '\0' in path:
        return None
    if windows:
        return path if re.fullmatch(r'[A-Za-z]:[\\/][^:;=]*', path) else None
    return path if path.startswith('/') else None


def first_positional(args) -> tuple[int, str] | tuple[None, None]:
    """The first argument after the subcommand that is not an option, and
    its index: the remote of a fetch or push. After ``--`` every argument is
    one."""
    args = tuple(args)
    at = _subcommand_at(args)
    if at is None:
        return None, None
    for index in range(at + 1, len(args)):
        if args[index] == '--':
            return (index + 1, args[index + 1]) if index + 1 < len(args) else (None, None)
        if not args[index].startswith('-'):
            return index, args[index]
    return None, None


# The options that name the program at the other end of a fetch or push, which
# git also takes abbreviated; only Imprint itself sets them (ADR 0394).
_PACK_OPTIONS = ('upload-pack', 'receive-pack', 'exec')
_REACHES_REMOTE = frozenset({'fetch', 'pull', 'ls-remote', 'push', 'clone', 'archive'})


def foreign_pack_option(args) -> str | None:
    """The argument of a command that reaches a remote that would name the
    program at its other end, as an option or an abbreviation of one, as a
    value read from the repository's settings could (a remote called
    ``--exec=…``); None when there is none. Arguments after ``--`` are not
    options."""
    args = tuple(args)
    at = _subcommand_at(args)
    if at is None or args[at] not in _REACHES_REMOTE:
        return None
    for arg in args[at + 1:]:
        if arg == '--':
            return None
        name = arg[2:].split('=', 1)[0] if arg.startswith('--') else ''
        # git takes even one letter, and a negation (--no-u) undoes the program Imprint names.
        base = name[3:] if name.startswith('no-') else name
        if base and any(option.startswith(base) for option in _PACK_OPTIONS):
            return arg
    return None


def remote_name_ok(name: str) -> bool:
    """Whether a remote's name read from the repository's settings can be
    passed to git as a remote: not an option, and no whitespace."""
    return bool(name) and not name.startswith('-') and not any(c.isspace() or ord(c) < 32 for c in name)


def favor(args) -> str | None:
    """The side ``-Xours`` or ``-Xtheirs`` in ``args`` keeps in a conflicting
    hunk, for the merge that replaces a repository's merge driver."""
    items = list(args)
    for index, arg in enumerate(items):
        following = items[index + 1] if index + 1 < len(items) else None
        if arg in ('-X', '--strategy-option'):
            choice = following
        elif arg.startswith('--strategy-option='):
            choice = arg.partition('=')[2]
        elif arg.startswith('-X'):
            choice = arg[2:]
        else:
            continue
        if choice in _FAVOR:
            return choice
    return None


def lfs_upload_runs_program(key: str) -> bool:
    """Whether an LFS setting can select executable code during upload."""
    return bool(_LFS_PROGRAM.match(key) or re.search(r'lfs\.customtransfer\.[^.]+\.path', key)
                or (key.startswith('lfs.') and key.endswith('.standalonetransferagent')))


def _entries(listing: bytes) -> list[tuple[str, str, str]]:
    """``(scope, key, value)`` of ``DRIVERS_QUERY``'s output."""
    fields = listing.split(b'\0')
    return [(scope.decode('utf-8', 'replace'), *entry.decode('utf-8', 'surrogateescape').partition('\n')[::2])
            for scope, entry in zip(fields[::2], fields[1::2])]


def pack_programs(args, listing: bytes) -> tuple:
    """``args`` with ``--upload-pack`` or ``--receive-pack`` when the
    repository's own settings name the program at the other end of the
    fetch or push: the person's own setting for that remote, else git's."""
    args = tuple(args)
    at = _subcommand_at(args)
    if at is None or args[at] not in _PACK_PROGRAMS:
        return args
    variable, option, default = _PACK_PROGRAMS[args[at]]
    rest = args[at + 1:]
    if any(arg.startswith(option) or arg.startswith('--exec') for arg in rest):
        return args
    entries = _entries(listing)
    if not any(scope in _REPOSITORYS_OWN and key.startswith('remote.') and key.endswith('.' + variable)
               for scope, key, _ in entries):
        return args
    remote = next((arg for arg in rest if not arg.startswith('-')), '')
    persons = [value for scope, key, value in entries
               if scope in ('system', 'global') and key == f'remote.{remote}.{variable}']
    return (*args[:at + 1], f'{option}={persons[0] if persons else default}', *rest)


def _credential_helpers(entries: list[tuple[str, str, str]]) -> list[tuple[str, str]]:
    """Clear even helpers added after the read, then restore the person's entries."""
    helpers = [
        (key, value)
        for scope, key, value in entries
        if scope in ('system', 'global')
        and (key == 'credential.helper' or (key.startswith('credential.') and key.endswith('.helper')))
    ]
    return [('credential.helper', ''), *helpers]


NETWORK_PROGRAM_VARS = ('GIT_SSH_COMMAND', 'GIT_SSH', 'GIT_ASKPASS', 'SSH_ASKPASS')


def _network_programs(entries: list[tuple[str, str, str]], inherited: dict[str, str]) -> dict[str, str]:
    """The SSH command and askpass program, in git's own order (``connect.c``
    and ``prompt.c``; ADR 0423): an ``inherited`` GIT_SSH_COMMAND, else the
    person's ``core.sshCommand``, else ``inherited`` GIT_SSH, else ``ssh``;
    GIT_ASKPASS, else ``core.askPass``, else SSH_ASKPASS, else none. Only
    system and global settings are the person's (ADR 0398). Passed as
    variables, the choice outranks settings git reads after this snapshot."""
    own = {key: value for scope, key, value in entries if scope in ('system', 'global')
           and key in ('core.sshcommand', 'core.askpass')}
    ssh = inherited.get('GIT_SSH_COMMAND', own.get('core.sshcommand'))
    if ssh is None:
        executable = inherited.get('GIT_SSH')
        ssh = shlex.quote(executable) if executable else 'ssh'
    askpass = inherited.get('GIT_ASKPASS', own.get('core.askpass', inherited.get('SSH_ASKPASS', '')))
    return {'GIT_SSH_COMMAND': ssh, 'GIT_ASKPASS': askpass}


def drivers_off(listing: bytes, favor: str | None = None) -> list[tuple[str, str]]:
    """The settings that replace every merge driver, filter and diff program
    the repository's own settings define, from ``DRIVERS_QUERY``'s output
    (``scope NUL key LF value NUL``), keys kept byte for byte: a merge driver
    merges as git does (keeping ``favor``'s side of a conflicting hunk, as
    ``-Xours``/``-Xtheirs`` do), a filter and a diff program are emptied.
    The person's global and system settings, and Imprint's own (``command``
    scope), stay; a filter git-lfs wrote stays wherever it is set, unless the
    repository's own settings name an extension or custom transfer program
    for git-lfs."""
    merge = GITS_OWN_MERGE.replace('merge-file ', f'merge-file --{favor} ', 1) if favor in _FAVOR else GITS_OWN_MERGE
    entries = _entries(listing)
    # git-lfs reads the repository's settings too: when they name a program
    # for it, its filter is replaced wherever it is set, and git-lfs does not run.
    lfs_kept = not any(scope in _REPOSITORYS_OWN and _LFS_PROGRAM.match(key) for scope, key, _ in entries)
    off: dict[str, str] = {}
    for scope, key, value in entries:
        if not _DRIVER.match(key) or scope == 'command':
            continue
        runs_lfs = value.strip().startswith(('git lfs ', 'git-lfs '))
        if key.startswith('filter.lfs.'):
            if lfs_kept and (scope not in _REPOSITORYS_OWN or _LFS.match(value.strip())):
                continue
        elif scope not in _REPOSITORYS_OWN and (lfs_kept or not runs_lfs):
            continue
        if key.startswith('merge.'):
            off[key] = merge
        else:
            off[key] = ''
            if key.startswith('filter.'):
                off[key.rsplit('.', 1)[0] + '.required'] = 'false'
    persons: dict[str, str] = {}
    for scope, key, value in entries:
        for pattern, slot, _ in _PERSONS_OWN:
            if scope in ('system', 'global') and pattern.match(key):
                persons[slot or key] = value
    for scope, key, _ in entries:
        for pattern, slot, default in _PERSONS_OWN:
            if scope in _REPOSITORYS_OWN and pattern.match(key):
                off[key] = persons.get(slot or key, default)
    return list(off.items())


# Commands that may start a status of their own: a merge saves the worktree's
# state with ``git stash create``, whose diff honours a submodule's ``ignore``
# setting and so may run a status inside it.
_STATUS_OF_ITS_OWN = frozenset({'merge', 'pull', 'rebase', 'stash', 'checkout', 'switch', 'cherry-pick',
                                'revert', 'am'})


def _submodule_names(listing: bytes, scoped: bool = False) -> set[str]:
    """The submodule names ``git config -z --list`` output mentions
    (``submodule.<name>.<variable>``), with ``--show-scope``'s fields when
    ``scoped``."""
    fields = listing.split(b'\0')
    entries = fields[1::2] if scoped else fields
    names = set()
    for entry in entries:
        key = entry.decode('utf-8', 'surrogateescape').partition('\n')[0]
        if key.startswith('submodule.') and key.count('.') >= 2:
            names.add(key[len('submodule.'):key.rindex('.')])
    return names


def submodules_by_commit_settings(args, listing: bytes, read) -> list[tuple[str, str]]:
    """For a command that may start a status of its own (a merge's ``git
    stash create``), ``submodule.<name>.ignore=dirty`` for every submodule
    name git could look up: those ``listing`` (``DRIVERS_QUERY``'s output)
    names and those of .gitmodules in the worktree, the index and HEAD. The
    command's own settings outrank .gitmodules and the repository's, so no
    status starts inside a submodule, whose settings Imprint never reads
    (ADR 0387). A .gitmodules git cannot parse gives the names before the
    line it stops at, as git's own lookup does. ``read(*args, stdin=None) ->
    (code, stdout)`` runs Imprint's git where the command will run.

    A repository committed inside the worktree without a .gitmodules entry
    has no name to set: on a worktree with changes to tracked files, git's
    status of them goes inside it whatever the settings say. Imprint's
    merges run on clean worktrees (``worktrees.prepare`` checks first;
    Deploy and landing sessions merge in worktrees they have just made)."""
    if subcommand(args) not in _STATUS_OF_ITS_OWN:
        return []
    names = _submodule_names(listing, scoped=True)
    _, found = read('cat-file', '--batch-check', stdin=b':.gitmodules\nHEAD:.gitmodules\n')
    for blob in sorted({line.split()[0] for line in found.decode('utf-8', 'replace').splitlines()
                        if line.split()[1:2] == ['blob']}):
        names |= _submodule_names(read('config', '-z', '--blob', blob, '--list')[1])
    code, top = read('rev-parse', '--show-toplevel')
    if code == 0:
        on_disk = top.decode('utf-8', 'surrogateescape').strip() + '/.gitmodules'
        names |= _submodule_names(read('config', '-z', '--file', on_disk, '--list')[1])
    return [(f'submodule.{name}.ignore', 'dirty') for name in sorted(names)]


class SettingsRefused(ValueError):
    """Settings under which Imprint's git does not run; the message says
    which and why."""


class UnpassableSetting(SettingsRefused):
    """A setting Imprint must replace or switch off has a name it cannot pass
    to git exactly: one that is not valid UTF-8, which Windows cannot carry,
    or, on a receive-pack's command line, one holding ``=`` (or, with Git for
    Windows, ``/``)."""


class HookNamedAfterEvent(SettingsRefused):
    """The settings define a hook named after a git event, under which git
    2.55 and later no longer switch off that event's hooks by the event's
    name (ADR 0397)."""


def hooks_off(listing: bytes) -> list[tuple[str, str]]:
    """``hook.<name>.enabled=false`` for every hook name the settings in
    ``DRIVERS_QUERY``'s output define, in any scope: the person's own too,
    as no hook folder of theirs runs for Imprint's git either. git 2.54
    has only this switch; later versions also have ``prefix``'s switch by
    event, which reaches names a command's settings gain while it runs, such
    as through an ``includeIf "onbranch:…"`` (ADR 0397).
    HookNamedAfterEvent when a name with a ``command`` or ``parallel`` setting
    is one of ``HOOK_EVENTS``: no command that could start a hook runs then."""
    found = [(match[1], match[2]) for _, key, _ in _entries(listing) if (match := _HOOK_NAME.match(key))]
    if named := sorted({f'hook.{name}.{variable}' for name, variable in found
                        if name in HOOK_EVENTS and variable in _DEFINES_A_HOOK}):
        raise HookNamedAfterEvent(f'the settings define a hook named after a git event ({", ".join(named)}): '
                                  "Istaryo's git runs nothing that could start a hook under them until it is removed")
    # A name with nothing but a switch defines no hook: prefix's own switches by event.
    names = sorted({name for name, variable in found if variable != 'enabled'})
    return [(f'hook.{name}.enabled', 'false') for name in names]


def receive_hooks_off(listing: bytes, windows: bool = False) -> list[tuple[str, str]]:
    """``hooks_off`` for the settings of a repository on this machine Imprint
    pushes to, whose receive-pack carries them as ``-c`` settings
    (``local_receive_pack``): with git 2.54, which has no switch by event,
    they are all that keeps its hooks from running. UnpassableSetting for a
    name the command line may not carry exactly: one holding ``=``, where git
    splits a ``-c`` setting; one holding ``/`` where Git for Windows runs the
    push (``windows``), as the shell that starts receive-pack there rewrites
    arguments that look like paths; or one that is not UTF-8 on Windows."""
    switches = hooks_off(listing)
    for key, _ in switches:
        name = key[len('hook.'):-len('.enabled')]
        shown = name.encode('utf-8', 'surrogateescape').decode('utf-8', 'backslashreplace')
        if '=' in name or (windows and '/' in name):
            raise UnpassableSetting(f'the settings define a hook named {shown!r}, which Istaryo cannot switch '
                                    "off exactly on the receive-pack's command line")
        if windows_host():
            try:
                name.encode('utf-8')
            except UnicodeEncodeError:
                raise UnpassableSetting(f'the settings define a hook named {shown!r}, which is not UTF-8 and '
                                        'which Istaryo cannot switch off on Windows') from None
    return switches


def drivers_env(listing: bytes, args, environ: dict | None = None,
                extra: list[tuple[str, str]] = (), *, inherited_network: dict[str, str] | None = None) -> dict[str, str]:
    """git's environment settings that replace the drivers ``listing``
    (``DRIVERS_QUERY``'s output) names and switch off the hooks it defines
    (``hooks_off``), plus ``extra`` and the unconditional network program
    choices, for running git with ``args``, after the settings ``environ``
    already passes. ``inherited_network`` is the environment of the WSL
    distribution when Git runs there, separate from config numbering.
    UnpassableSetting on Windows when one has a name that is not valid UTF-8:
    Windows carries a process's environment and command line as UTF-16, so
    git there could not be given that name byte for byte, and nothing that
    could run the driver runs. HookNamedAfterEvent from ``hooks_off``."""
    entries = _entries(listing)
    settings = [*drivers_off(listing, favor(args)), *hooks_off(listing), *extra, *_credential_helpers(entries)]
    inherited = (environ or {}) if inherited_network is None else inherited_network
    if windows_host():
        for key, _ in settings:
            try:
                key.encode('utf-8')
            except UnicodeEncodeError:
                shown = key.encode('utf-8', 'surrogateescape').decode('utf-8', 'backslashreplace')
                raise UnpassableSetting(f'the repository setting {shown} has a name that is not UTF-8, which '
                                        "Istaryo's git cannot replace on Windows: remove it to let Istaryo's "
                                        'git run there') from None
    return {**config_env(settings, environ), **_network_programs(entries, inherited)}


def renumbered(env: dict[str, str]) -> dict[str, str]:
    """``env`` with the environment settings it holds itself numbered from
    0: for a git that sees ``env`` alone, such as one inside a WSL
    distribution, where GIT_CONFIG_COUNT counting settings this process's own
    environment holds would name settings it never receives."""
    if 'GIT_CONFIG_COUNT' not in env:
        return env
    kept = {key: value for key, value in env.items()
            if key != 'GIT_CONFIG_COUNT' and not key.startswith(('GIT_CONFIG_KEY_', 'GIT_CONFIG_VALUE_'))}
    try:
        count = int(env['GIT_CONFIG_COUNT'])
    except ValueError:
        count = 0
    pairs = [(env[f'GIT_CONFIG_KEY_{index}'], env.get(f'GIT_CONFIG_VALUE_{index}', ''))
             for index in range(count) if f'GIT_CONFIG_KEY_{index}' in env]
    return {**kept, **(config_env(pairs) or {})}


def config_env(settings: list[tuple[str, str]], environ: dict | None = None) -> dict[str, str]:
    """``settings`` as git's own environment settings (GIT_CONFIG_COUNT,
    GIT_CONFIG_KEY_n, GIT_CONFIG_VALUE_n), after any ``environ`` already has:
    they carry any key exactly, which ``-c key=value`` cannot."""
    if not settings:
        return {}
    try:
        count = int((environ or {}).get('GIT_CONFIG_COUNT') or 0)
    except ValueError:
        count = 0
    added = {'GIT_CONFIG_COUNT': str(count + len(settings))}
    for index, (key, value) in enumerate(settings, start=count):
        added[f'GIT_CONFIG_KEY_{index}'] = key
        added[f'GIT_CONFIG_VALUE_{index}'] = value
    return added


def local_upload_pack() -> str:
    """The upload-pack the project's repository runs when Imprint's merge
    repository fetches from it by object id (ADR 0395). The repository's
    settings may be anyone's, so none of the programs they could name for a
    fetch runs: no lazy fetch of an object it lacks, no alternate refs
    command, and its variables reach the programs it starts."""
    return ('GIT_NO_LAZY_FETCH=1 git -c core.alternateRefsCommand=true -c core.unsetenvvars=PERL5LIB '
            '-c core.fsmonitor=false -c uploadpack.allowAnySHA1InWant=true upload-pack')
