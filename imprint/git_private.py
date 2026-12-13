"""Imprint's git reads a repository's own settings only from a private copy (ADR 0424).

git reads a repository's settings again in every process it starts, so a
program those settings gain while a command runs would escape any
replacement made from an earlier read (ADRs 0387, 0394). Each command
Imprint runs in a repository that could start a program instead gets a
folder of Imprint's own as the repository's common git folder
(``GIT_COMMON_DIR``), holding an allow-listed copy of the settings made from
the one read Imprint already does, copies of ``info/attributes`` and
``info/exclude``, an empty ``refs`` folder, and links to the repository's
``worktrees``, ``lfs`` and ``shallow``. ``GIT_OBJECT_DIRECTORY`` names the
repository's object store. git writes refs through the git folder's own
link to its repository, not through ``GIT_COMMON_DIR``, which git does not
document: so before Imprint first uses a git this way it checks, in a
throwaway repository, that refs land in the repository and that a program
the repository's settings gain does not run (``ensure``), and refuses to run
such commands with a git that fails. Where the operating system allows, the
folder is read-only while git runs; after every command it must hold exactly
what Imprint put there, or it is kept where it is and the command fails
(``Kept``).

On this machine Python makes and checks the folder; inside a WSL
distribution a POSIX shell script does, in the same ``wsl.exe`` call that
runs git (``SCRIPT``).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import posixpath
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import git_isolation as isolation

# The settings the copy keeps, by their full name as ``git config --list``
# gives it: the repository's format and how its files are written, its
# identity and whether it signs, and merge, diff, fetch and push choices
# that name no program.
_KEPT = frozenset({
    'core.repositoryformatversion', 'core.bare', 'core.worktree', 'core.filemode', 'core.symlinks',
    'core.ignorecase', 'core.precomposeunicode', 'core.protectntfs', 'core.protecthfs', 'core.autocrlf',
    'core.eol', 'core.safecrlf', 'core.checkroundtripencoding', 'core.longpaths', 'core.logallrefupdates',
    'core.sparsecheckout', 'core.sparsecheckoutcone', 'core.untrackedcache', 'core.checkstat',
    'core.trustctime', 'core.quotepath', 'core.bigfilethreshold', 'core.compression', 'core.loosecompression',
    'core.abbrev', 'core.warnambiguousrefs', 'core.splitindex', 'core.preloadindex', 'core.sharedrepository',
    'core.filesreflocktimeout', 'core.packedrefstimeout', 'core.commentchar', 'core.commentstring',
    'core.whitespace', 'core.multipackindex', 'core.fscache',
    'user.name', 'user.email', 'user.signingkey', 'user.useconfigonly', 'author.name', 'author.email',
    'committer.name', 'committer.email', 'commit.gpgsign', 'tag.gpgsign', 'tag.forcesignannotated',
    'push.gpgsign', 'gpg.format', 'i18n.commitencoding', 'i18n.logoutputencoding',
    'merge.conflictstyle', 'merge.ff', 'merge.renames', 'merge.directoryrenames', 'merge.renamelimit',
    'merge.log', 'merge.branchdesc', 'merge.verbosity', 'merge.stat',
    'diff.renames', 'diff.renamelimit', 'diff.algorithm', 'diff.indentheuristic', 'diff.ignoresubmodules',
    'diff.context', 'diff.interhunkcontext',
    'fetch.prune', 'fetch.prunetags', 'fetch.negotiationalgorithm', 'fetch.fsckobjects', 'fetch.unpacklimit',
    'fetch.showforcedupdates', 'fetch.output', 'push.default', 'push.followtags', 'push.autosetupremote',
    'pull.rebase', 'pull.ff', 'transfer.fsckobjects', 'transfer.hiderefs', 'transfer.unpacklimit',
    'transfer.credentialsinurl', 'receive.denycurrentbranch', 'receive.denydeletes',
    'receive.denynonfastforwards', 'receive.denydeletecurrent', 'receive.fsckobjects', 'receive.hiderefs',
    'receive.shallowupdate', 'receive.unpacklimit', 'receive.maxinputsize',
    'uploadpack.allowanysha1inwant', 'uploadpack.allowtipsha1inwant', 'uploadpack.allowreachablesha1inwant',
    'uploadpack.allowfilter', 'uploadpack.allowrefinwant', 'uploadpack.hiderefs',
    'protocol.version', 'attr.tree', 'checkout.defaultremote', 'feature.manyfiles', 'feature.experimental',
    'tag.sort', 'versionsort.suffix', 'versionsort.prereleasesuffix',
})
# Sections whose two-part settings all describe the repository's data.
# extensions.worktreeConfig is left out: the copy holds the worktree's own
# settings already, as they were read.
_KEPT_SECTIONS = ('extensions.', 'index.', 'reftable.')
# A remote's settings that name no program: not its upload or receive
# program, nor its remote helper (``vcs``). A branch's settings are left out:
# Imprint's commands name what they fetch, merge and push, and its reads of
# a branch's upstream read the repository itself.
_REMOTE = frozenset({'url', 'pushurl', 'fetch', 'push', 'tagopt', 'mirror', 'prune', 'prunetags', 'promisor',
                     'partialclonefilter', 'proxy', 'proxyauthmethod', 'lfsurl', 'lfspushurl',
                     'skipdefaultupdate', 'skipfetchall', 'followremotehead', 'serveroption'})
# http settings carry no program; these two read and write a file of cookies.
_HTTP_LEFT_OUT = frozenset({'cookiefile', 'savecookies'})
# git's own fetch of a missing object asks for no blobs, and first records
# that filter in the repository's settings for a promisor remote that has
# none: a settings write, which the private folder refuses. The copy records
# it for such a remote, as that fetch would.
LAZY_FILTER = 'blob:none'
# Imprint's own: nothing runs after a command (gc, maintenance), no
# recorded resolution replays into a merge, and no branch a command makes
# gains an upstream, which would be a settings write into the folder, and
# no worktree is added with relative paths, which writes the repository's
# format into the folder's settings (git 2.48 on).
OWN = (('gc', None, 'auto', '0'), ('maintenance', None, 'auto', 'false'), ('rerere', None, 'enabled', 'false'),
       ('branch', None, 'autosetupmerge', 'false'), ('worktree', None, 'userelativepaths', 'false'))

# The marker the shell script's own last line of standard error starts with.
MARK = 'imprint-git-settings:'
# Its exit codes: git there is not the git Imprint checked, the folder was
# kept, the folder could not be made.
OTHER_GIT, KEPT, NOT_MADE = 197, 198, 199
# A failed check is tried again after this many seconds.
RECHECK_SECONDS = 300.0
CHECK_TIMEOUT = 60.0
LINKS = ('worktrees', 'reftable', 'lfs', 'shallow')


class Refused(RuntimeError):
    """Imprint's git does not run this command; the message says why."""


class Unavailable(Refused):
    """The git that would run failed Imprint's check: Imprint runs no command
    that reads a repository's settings with it."""


class Kept(Refused):
    """After a command the private folder held something Imprint did not put
    there: it is kept, and the command failed."""

    def __init__(self, message: str, folder: str):
        super().__init__(message)
        self.folder = folder


class OtherGit(Refused):
    """Inside a WSL distribution the git found is not the one Imprint checked."""

    def __init__(self, key: str):
        super().__init__(f'git in this distribution is now {key}')
        self.key = key


def kept(key: str) -> bool:
    """Whether the copy keeps the repository's setting ``key`` (``git config
    --list``'s spelling: section and variable lower case)."""
    section, _, rest = key.partition('.')
    subsection, _, variable = rest.rpartition('.')
    if not subsection:
        if key.startswith(_KEPT_SECTIONS):
            return key != 'extensions.worktreeconfig'
        if section == 'lfs':
            return not isolation.lfs_upload_runs_program(key)
        return key in _KEPT or (section == 'http' and variable not in _HTTP_LEFT_OUT)
    if section == 'remote':
        return variable in _REMOTE
    if section == 'http':
        return variable not in _HTTP_LEFT_OUT
    if section == 'url':
        return variable in ('insteadof', 'pushinsteadof')
    if section == 'lfs':
        return not (subsection.startswith('extension.') or subsection == 'extension'
                    or isolation.lfs_upload_runs_program(key))
    return False


def _parsed(listing: bytes) -> list[tuple[str, str, str | None]]:
    """``(scope, key, value)`` of ``DRIVERS_QUERY``'s output, value None for
    a setting written without one (true)."""
    fields = listing.split(b'\0')
    found = []
    for scope, entry in zip(fields[::2], fields[1::2]):
        text = entry.decode('utf-8', 'surrogateescape')
        key, newline, value = text.partition('\n')
        found.append((scope.decode('utf-8', 'replace'), key, value if newline else None))
    return found


def _quoted(text: str) -> str:
    return '"' + (text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')
                  .replace('\t', '\\t').replace('\b', '\\b')) + '"'


def _line(section: str, subsection: str | None, variable: str, value: str | None) -> str:
    head = f'[{section} {_quoted(subsection)}]' if subsection is not None else f'[{section}]'
    return f'{head}\n\t{variable}\n' if value is None else f'{head}\n\t{variable} = {_quoted(value)}\n'


def settings_copy(listing: bytes) -> bytes:
    """The private folder's ``config``: the repository's own (local and
    worktree) settings in ``listing`` (``DRIVERS_QUERY``'s output, includes
    already resolved) that ``kept`` keeps, in the order git read them, then
    Imprint's own (``OWN``)."""
    entries = _parsed(listing)
    lines = []
    for scope, key, value in entries:
        if scope not in ('local', 'worktree') or not kept(key):
            continue
        section, _, rest = key.partition('.')
        subsection, _, variable = rest.rpartition('.')
        lines.append(_line(section, subsection if '.' in rest else None, variable, value))
    lines.extend(_line('remote', name, 'partialclonefilter', LAZY_FILTER) for name in _filterless_promisors(entries))
    lines.extend(_line(section, subsection, variable, value) for section, subsection, variable, value in OWN)
    return ''.join(lines).encode('utf-8', 'surrogateescape')


def _filterless_promisors(entries) -> list[str]:
    """Promisor remotes, in any scope, with no filter in any: the one
    ``extensions.partialClone`` names and those whose ``promisor`` is true."""
    promisors, filtered = [], set()
    for _, key, value in entries:
        if key == 'extensions.partialclone' and value:
            promisors.append(value)
        elif key.startswith('remote.') and key.endswith('.promisor') and _true(value):
            promisors.append(key[len('remote.'):-len('.promisor')])
        elif key.startswith('remote.') and key.endswith('.partialclonefilter'):
            filtered.add(key[len('remote.'):-len('.partialclonefilter')])
    return [name for name in dict.fromkeys(promisors) if name not in filtered]


def _true(value: str | None) -> bool:
    return value is None or value.strip().lower() in ('true', 'yes', 'on', '1')


def uses_lfs(listing: bytes) -> bool:
    """Whether any settings define a git-lfs filter, whose objects git-lfs
    keeps in the common git folder's ``lfs`` folder."""
    return any(key.startswith('filter.lfs.') for _, key, _ in _parsed(listing))


@dataclass(frozen=True)
class Private:
    """A private settings folder for one command. Paths are as git names
    them where it runs: Linux paths inside a WSL distribution (``distro``).
    ``key`` is the git Imprint checked there; ``throwaway`` folders belong to
    a check and are never recorded when kept."""
    common: str
    copy: bytes
    root: str
    lfs: bool = False
    distro: str | None = None
    key: str = ''
    throwaway: bool = False

    @property
    def objects(self) -> str:
        return (posixpath if self.distro else os.path).join(self.common, 'objects')


# ---------------------------------------------------------------- this machine

def _is_link(path: str) -> bool:
    return os.path.islink(path) or bool(getattr(os.path, 'isjunction', lambda _: False)(path))


def _link(target: str, link: str, *, folder: bool) -> None:
    if sys.platform == 'win32' and folder:
        import _winapi
        _winapi.CreateJunction(target, link)  # no privilege needed, unlike a symbolic link
    else:
        os.symlink(target, link, target_is_directory=folder)


def _make(private: Private) -> str:
    """The folder, filled; Refused when it cannot be made."""
    try:
        os.makedirs(private.root, exist_ok=True)
        folder = tempfile.mkdtemp(dir=private.root)
    except OSError as error:
        raise Refused(f"Imprint could not make a private settings folder in {private.root}: {error}") from None
    try:
        os.mkdir(os.path.join(folder, 'refs'))
        os.mkdir(os.path.join(folder, 'info'))
        with open(os.path.join(folder, 'config'), 'xb') as handle:
            handle.write(private.copy)
        for name in ('info/attributes', 'info/exclude', 'HEAD'):
            try:
                with open(os.path.join(private.common, name), 'rb') as handle:
                    data = handle.read()
            except FileNotFoundError:
                continue
            with open(os.path.join(folder, name), 'xb') as handle:
                handle.write(data)
        with open(os.path.join(folder, 'commondir'), 'xb') as handle:
            handle.write(os.fsencode(private.common) + b'\n')
        # git fails on a link to nothing, so the folders are made first.
        # A reftable repository's main checkout keeps its HEAD in the stack,
        # which git looks for in the folder, as a linked worktree's own.
        targets = ['worktrees']
        if os.path.isdir(os.path.join(private.common, 'reftable')):
            targets.append('reftable')
        if private.lfs or os.path.isdir(os.path.join(private.common, 'lfs')):
            targets.append('lfs')
        for name in targets:
            os.makedirs(os.path.join(private.common, name), exist_ok=True)
            _link(os.path.join(private.common, name), os.path.join(folder, name), folder=True)
        if os.path.lexists(os.path.join(private.common, 'shallow')):
            try:
                _link(os.path.join(private.common, 'shallow'), os.path.join(folder, 'shallow'), folder=False)
            except OSError as error:
                raise Refused(f"Imprint's git cannot work in the shallow clone at {private.common}: "
                              f'a link to its shallow file was refused ({error})') from None
    except Refused:
        _remove(folder)
        raise
    except OSError as error:
        _remove(folder)
        raise Refused(f"Imprint could not fill a private settings folder in {private.root}: {error}") from None
    return folder


def _relink_worktrees(private: Private, folder: str) -> None:
    """Before 2.48, ``git worktree add`` names the new worktree's admin
    folder through the private folder's ``worktrees`` link, which is gone once
    the command ends: each ``.git`` file that names the folder is pointed at
    the repository's own admin folder."""
    admin = os.path.join(private.common, 'worktrees')
    try:
        names = os.listdir(admin)
    except OSError:
        return
    def same(path: str) -> str:
        return os.path.normcase(os.path.normpath(path))
    through = {same(os.path.join(at, 'worktrees')) for at in (folder, os.path.realpath(folder))}
    for name in names:
        try:
            with open(os.path.join(admin, name, 'gitdir'), encoding='utf-8') as handle:
                dotgit = handle.read().strip()
            with open(dotgit, encoding='utf-8') as handle:
                line = handle.read().strip()
        except (OSError, UnicodeDecodeError):
            continue
        if line.startswith('gitdir: ') and same(os.path.dirname(line[len('gitdir: '):])) in through:
            target = os.path.join(admin, name).replace(os.sep, '/')
            with open(dotgit, 'w', encoding='utf-8', newline='\n') as handle:
                handle.write(f'gitdir: {target}\n')


def _manifest(folder: str) -> dict[str, tuple]:
    """Every entry under ``folder``, links not followed: a link's target, a
    file's hash."""
    found: dict[str, tuple] = {}

    def walk(at: str, prefix: str) -> None:
        for entry in sorted(os.scandir(at), key=lambda item: item.name):
            name = prefix + entry.name
            if _is_link(entry.path):
                found[name] = ('link', os.readlink(entry.path))
            elif entry.is_dir(follow_symlinks=False):
                found[name] = ('folder',)
                walk(entry.path, name + '/')
            else:
                with open(entry.path, 'rb') as handle:
                    found[name] = ('file', hashlib.sha256(handle.read()).hexdigest())

    try:
        walk(folder, '')
    except OSError as error:
        found['?'] = ('unreadable', str(error))
    return found


_SEALED = ('', 'refs', 'info')


def _seal(folder: str) -> None:
    """Read-only, so a write git would make there fails rather than lands
    there (POSIX; Windows has no folder permission to say so)."""
    if sys.platform == 'win32':
        return
    for root, _, files in os.walk(folder):
        for name in files:
            if not _is_link(os.path.join(root, name)):
                os.chmod(os.path.join(root, name), 0o400)
    for name in _SEALED:
        os.chmod(os.path.join(folder, name), 0o500)


def _unseal(folder: str) -> None:
    if sys.platform == 'win32':
        return
    for root, folders, _ in os.walk(folder):
        os.chmod(root, 0o700)
        for name in folders:
            path = os.path.join(root, name)
            if not _is_link(path):
                os.chmod(path, 0o700)


def _remove(folder: str) -> None:
    for name in LINKS:
        path = os.path.join(folder, name)
        if getattr(os.path, 'isjunction', lambda _: False)(path):
            os.rmdir(path)  # the junction alone
        elif os.path.islink(path):
            os.unlink(path)
    shutil.rmtree(folder, ignore_errors=True)


def _changes(before: dict, after: dict) -> str:
    added = sorted(set(after) - set(before))
    gone = sorted(set(before) - set(after))
    changed = sorted(name for name in set(before) & set(after) if before[name] != after[name])
    parts = []
    for label, names in (('added', added), ('removed', gone), ('changed', changed)):
        if names:
            parts.append(f"{label} {', '.join(names[:5])}{' …' if len(names) > 5 else ''}")
    return '; '.join(parts)


def _as_left(before: dict, after: dict) -> bool:
    """Whether the folder is as Imprint left it: unchanged, or without only
    the link to the worktrees folder. git removes that folder when a
    worktree command may have emptied it; on Windows its rmdir removes the
    link (a junction) whatever the folder holds, and git elsewhere cannot
    remove a link that way. The folder it points to is untouched."""
    if after == before:
        return True
    return (before.get('worktrees', ('',))[0] == 'link' and 'worktrees' not in after
            and after == {name: entry for name, entry in before.items() if name != 'worktrees'})


def _kept_error(folder: str, what: str, private: Private, argv) -> Kept:
    command = isolation.subcommand(argv[1:]) or 'git'
    message = (f"Imprint's git kept {folder}: after git {command} in the repository at {private.common}, that "
               f"private settings folder held {what}. The command failed and nothing in the folder was "
               'removed: look at it, then delete it.')
    if not private.throwaway:
        record_kept(folder, private.distro, command)
    return Kept(message, folder)


def run(argv: list[str], options: dict, private: Private | None, *, timeout: float,
        input: bytes | None = None) -> subprocess.CompletedProcess:
    """Run git's ``argv`` with ``options`` (as a command builder gave them);
    with ``private``, in a private settings folder. Refused when the folder
    cannot be made, Kept when it held anything else after the command.
    ``subprocess.TimeoutExpired`` and ``FileNotFoundError`` pass through."""
    if private is None:
        return subprocess.run(argv, input=input, capture_output=True, timeout=timeout, check=False, **options)
    if private.distro:
        proc = subprocess.run(argv, input=input, capture_output=True, timeout=timeout, check=False, **options)
        return _script_outcome(proc, private, argv)
    folder = _make(private)
    before = _manifest(folder)
    try:
        _seal(folder)
    except OSError as failure:
        try:
            _unseal(folder)
        except OSError:
            pass
        _remove(folder)
        raise Refused(f'Imprint could not make {folder} read-only: {failure}') from None
    error: BaseException | None = None
    try:
        env = {**options.get('env', os.environ), 'GIT_COMMON_DIR': folder, 'GIT_OBJECT_DIRECTORY': private.objects}
        proc = subprocess.run(argv, input=input, capture_output=True, timeout=timeout, check=False,
                              **{**options, 'env': env})
    except BaseException as failure:  # a timeout too: the folder is checked first
        error = failure
    if 'worktree' in argv:
        _relink_worktrees(private, folder)
    after = _manifest(folder)
    try:
        _unseal(folder)
    except OSError:
        pass
    if not _as_left(before, after):
        raise _kept_error(folder, f'what Imprint had not put there ({_changes(before, after)})',
                          private, argv) from error
    _remove(folder)
    if error is not None:
        raise error
    return proc


# ------------------------------------------------------- inside a distribution

# Runs as ``sh -c SCRIPT imprint-git <root> <common> <lfs> <expected git> git …``
# with the copy in IMPRINT_GIT_SETTINGS (base64), which git never sees.
SCRIPT = r'''
root=$1 common=$2 lfs=$3 expect=$4
shift 4
mark=imprint-git-settings:
fail() { printf '%s %s\n' "$mark" "$1" >&2; exit 199; }
found=$(path=$(command -v git) && readlink -f "$path" && git --version) || found=
found=$(printf '%s' "$found" | tr '\n' '|')
if [ "$found" != "$expect" ]; then printf '%s git is %s\n' "$mark" "$found" >&2; exit 197; fi
mkdir -p "$root" || fail "could not make $root"
d=$(mktemp -d "$root/XXXXXXXXXX") || fail "could not make a folder in $root"
mkdir "$d/refs" "$d/info" || fail "could not fill $d"
printf '%s' "${IMPRINT_GIT_SETTINGS:-}" | base64 -d > "$d/config" || fail "could not write $d/config"
unset IMPRINT_GIT_SETTINGS
for name in info/attributes info/exclude HEAD; do
  if [ -f "$common/$name" ]; then cp "$common/$name" "$d/$name" || fail "could not copy $name"; fi
done
printf '%s\n' "$common" > "$d/commondir" || fail "could not write $d/commondir"
mkdir -p "$common/worktrees" && ln -s "$common/worktrees" "$d/worktrees" || fail "could not link worktrees"
if [ -d "$common/reftable" ]; then ln -s "$common/reftable" "$d/reftable" || fail "could not link reftable"; fi
if [ "$lfs" = 1 ] || [ -d "$common/lfs" ]; then
  mkdir -p "$common/lfs" && ln -s "$common/lfs" "$d/lfs" || fail "could not link lfs"
fi
if [ -e "$common/shallow" ] || [ -L "$common/shallow" ]; then
  ln -s "$common/shallow" "$d/shallow" || fail "could not link shallow"
fi
state() {
  (cd "$d" && find . ! -name . -print | LC_ALL=C sort && find . -type f -exec cksum {} + | LC_ALL=C sort &&
   for name in worktrees reftable lfs shallow; do if [ -L "$name" ]; then printf '%s -> %s\n' "$name" "$(readlink "$name")"; fi; done) 2>&1
}
before=$(state)
chmod a-w "$d/config" "$d/commondir" "$d/HEAD" "$d/info/attributes" "$d/info/exclude" 2>/dev/null
chmod a-w "$d/refs" "$d/info" "$d" || fail "could not make $d read-only"
GIT_COMMON_DIR=$d GIT_OBJECT_DIRECTORY=$common/objects "$@"
code=$?
case " $* " in *" worktree "*)
  real=$(cd "$d" && pwd -P)
  for g in "$common"/worktrees/*/gitdir; do
    [ -f "$g" ] || continue
    w=$(cat "$g") n=${g%/gitdir}
    n=${n##*/}
    case $(cat "$w" 2>/dev/null) in
      "gitdir: $d/worktrees/$n"|"gitdir: $real/worktrees/$n") printf 'gitdir: %s\n' "$common/worktrees/$n" > "$w" ;;
    esac
  done ;;
esac
after=$(state)
chmod u+w "$d" "$d/refs" "$d/info" 2>/dev/null
if [ "$before" != "$after" ]; then printf '%s kept %s\n' "$mark" "$d" >&2; exit 198; fi
rm -rf "$d"
exit $code
'''

# The git each WSL distribution runs for Imprint, as KEY_SCRIPT spells it:
# read once per distribution, and replaced when SCRIPT finds another there.
wsl_keys: dict[str, str] = {}

# The git a distribution's ``wsl.exe --exec`` runs, as SCRIPT names it.
KEY_SCRIPT = ("found=$(path=$(command -v git) && readlink -f \"$path\" && git --version) || exit 1; "
              "printf '%s' \"$found\" | tr '\\n' '|'")


def script_argv(private: Private, git_argv: list[str]) -> list[str]:
    """``git_argv`` run inside SCRIPT, for ``private``; the copy goes in
    ``script_env``."""
    return ['sh', '-c', SCRIPT, 'imprint-git', private.root, private.common, '1' if private.lfs else '0',
            private.key, *git_argv]


def script_env(private: Private) -> dict[str, str]:
    return {'IMPRINT_GIT_SETTINGS': base64.b64encode(private.copy).decode('ascii')}


def _script_outcome(proc: subprocess.CompletedProcess, private: Private, argv) -> subprocess.CompletedProcess:
    if proc.returncode not in (OTHER_GIT, KEPT, NOT_MADE):
        return proc
    lines = proc.stderr.decode('utf-8', 'replace').rstrip('\n').split('\n')
    if not lines or not lines[-1].startswith(MARK + ' '):
        return proc
    said = lines[-1][len(MARK) + 1:]
    if proc.returncode == OTHER_GIT and said.startswith('git is '):
        wsl_keys[private.distro] = said[len('git is '):]  # checked before its next command
        raise OtherGit(said[len('git is '):])
    if proc.returncode == KEPT and said.startswith('kept '):
        folder = said[len('kept '):]
        git_at = next((index for index, arg in enumerate(argv) if arg == 'imprint-git'), 0)
        raise _kept_error(folder, 'what Imprint had not put there', private, argv[git_at + 5:])
    raise Refused(f"Imprint could not make a private settings folder in {private.distro}: {said}")


# ------------------------------------------------------------------ the check

_checks: dict[str, tuple[bool, float, str]] = {}
_check_locks: dict[str, threading.Lock] = {}
_lock = threading.Lock()
_versions: dict[tuple, str] = {}


def native_key(env: dict | None = None) -> str:
    """The git this machine runs for Imprint: its resolved path and version,
    ``path|git version …``, as SCRIPT spells a distribution's. Refused when
    there is none."""
    found = shutil.which('git', path=(env or os.environ).get('PATH'))
    if not found:
        raise Refused('git is not installed')
    path = os.path.realpath(found)
    try:
        info = os.stat(path)
    except OSError as error:
        raise Refused(f'git at {path} cannot be read: {error}') from None
    marker = (path, info.st_mtime_ns, info.st_size, info.st_ino)
    if (version := _versions.get(marker)) is None:
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
        try:
            done = subprocess.run([path, '--version'], capture_output=True, timeout=CHECK_TIMEOUT, check=False,
                                  **options)
        except (OSError, subprocess.SubprocessError) as error:
            raise Refused(f'git at {path} did not run: {error}') from None
        version = done.stdout.decode('utf-8', 'replace').strip()
        if done.returncode or not version:
            raise Refused(f'git at {path} did not say its version')
        _versions[marker] = version
    return f'{path}|{version}'


def describe(key: str, distro: str | None = None) -> str:
    path, _, rest = key.partition('|')
    version = rest.strip('|') or 'of an unknown version'
    return f"{version} at {path}{f' in {distro}' if distro else ''}"


class CheckFailed(Exception):
    """A step of the check showed git writing or reading where it must not."""


def ensure(key: str, distro: str | None, check: Callable[[], None]) -> None:
    """Run ``check`` once for the git ``key`` names (in ``distro``) while
    this process runs; Unavailable, naming that git, when it failed, now or
    within ``RECHECK_SECONDS``. Only a pass is kept for good."""
    place = f'{distro}:{key}' if distro else key
    with _lock:
        known = _checks.get(place)
        guard = _check_locks.setdefault(place, threading.Lock())
    if known and known[0]:
        return
    with guard:
        known = _checks.get(place)
        if known and known[0]:
            return
        if known and time.time() - known[1] < RECHECK_SECONDS:
            raise Unavailable(known[2])
        try:
            check()
        except (CheckFailed, Refused, OSError, subprocess.SubprocessError) as failure:
            message = (f"Imprint's git stopped: {describe(key, distro)} failed Imprint's check that it can keep "
                       f"a repository's own settings out of Imprint's git commands ({failure}). Imprint runs none "
                       "of them with it until it is updated or replaced (ADR 0424).")
            _checks[place] = (False, time.time(), message)
            record_failure(distro, key, message)
            raise Unavailable(message) from None
        _checks[place] = (True, time.time(), '')
        clear_failure(distro)


def forget() -> None:
    """Forget every check (tests)."""
    with _lock:
        _checks.clear()
        _check_locks.clear()
        _versions.clear()
        wsl_keys.clear()


def self_check(*, root: str, distro: str | None, key: str, command, runtime: Callable[[str], Path],
               remove: Callable[[str], None]) -> None:
    """Check, in a throwaway repository under ``root``, that git run in a
    private settings folder writes and deletes a loose ref, packs refs,
    adds a linked worktree and commits in it, refuses there to move the
    branch the main checkout has checked out, and fetches from a path remote,
    every change showing in the repository and none in the folder, and that
    a filter the repository's settings define after the copy was made does
    not run on a checkout. Where git makes reftable repositories, it checks
    in one too that a linked worktree is added and that the main checkout's
    branch stays guarded. CheckFailed names the step that showed otherwise.

    ``command(path, *args, env=None, private=None) -> (argv, options)``
    builds Imprint's git for a folder as this runtime opens it
    (``runtime(path)`` of a path as git names it); ``remove`` deletes the
    throwaway folder."""
    join = posixpath.join if distro else os.path.join
    base = join(root, f'check-{secrets.token_hex(6)}')
    project, source, worktree = join(base, 'project'), join(base, 'source'), join(base, 'worktree')
    who = {'GIT_AUTHOR_NAME': 'Imprint', 'GIT_AUTHOR_EMAIL': 'imprint@localhost',
           'GIT_COMMITTER_NAME': 'Imprint', 'GIT_COMMITTER_EMAIL': 'imprint@localhost',
           # The person's own attributes pick no filter of theirs in the check.
           **isolation.config_env([('core.attributesFile', join(base, 'no-attributes'))])}

    def git(at: str, *args: str, private: Private | None = None) -> tuple[int, str, str]:
        argv, options = command(str(runtime(at)), *args, env=who, private=private)
        proc = run(argv, options, private, timeout=CHECK_TIMEOUT)
        return (proc.returncode, proc.stdout.decode('utf-8', 'replace').strip(),
                proc.stderr.decode('utf-8', 'replace').strip())

    def plain(at: str, *args: str) -> str:
        code, out, err = git(at, *args)
        if code:
            raise CheckFailed(f'preparing it: git {args[0]} said {err or out or code}')
        return out

    def step(name: str, at: str, *args: str, using: Private | None = None) -> None:
        try:
            code, out, err = git(at, *args, private=using or private)
        except Kept as found:
            raise CheckFailed(f'{name}: the private folder changed ({found})') from None
        if code:
            raise CheckFailed(f'{name}: git {args[0]} said {(err or out).splitlines()[-1] if err or out else code}')

    def ref(at: str, name: str) -> str | None:
        code, out, _ = git(at, 'rev-parse', '--verify', '-q', name)
        return out if code == 0 else None

    def packed() -> str:
        try:
            return runtime(join(project, '.git', 'packed-refs')).read_text(encoding='utf-8', errors='replace')
        except FileNotFoundError:
            return ''

    def configure(at: str) -> None:
        for setting in (('core.autocrlf', 'false'), ('commit.gpgsign', 'false'), ('user.name', 'Imprint'),
                        ('user.email', 'imprint@localhost')):
            plain(at, 'config', *setting)

    def private_for(at: str) -> Private:
        argv, options = command(str(runtime(at)), *isolation.DRIVERS_QUERY, env=who)
        done = subprocess.run(argv, capture_output=True, timeout=CHECK_TIMEOUT, check=False, **options)
        if done.returncode not in (0, 1):
            raise CheckFailed('preparing it: its settings could not be read')
        return Private(common=join(at, '.git'), copy=settings_copy(done.stdout), root=join(base, 'folders'),
                       distro=distro, key=key, throwaway=True)

    def guarded(name: str, at: str, *args: str, private: Private) -> None:
        try:
            code, _, _ = git(at, *args, private=private)
        except Kept as found:
            raise CheckFailed(f'{name}: the private folder changed ({found})') from None
        if code == 0:
            raise CheckFailed(f"{name}: git did not see the main checkout's branch checked out there")

    runtime(base).mkdir(parents=True)
    try:
        # The files format whatever the person's default: packed refs are a step.
        plain(base, '-c', 'init.defaultRefFormat=files', 'init', '-q', project)
        plain(base, '-c', 'init.defaultRefFormat=files', 'init', '-q', source)
        configure(project)
        configure(source)
        runtime(join(project, 'data.txt')).write_bytes(b'imprint\n')
        runtime(join(project, '.gitattributes')).write_bytes(b'data.txt filter=imprintcheck\n')
        plain(project, 'add', '-A')
        plain(project, 'commit', '-q', '-m', 'check')
        plain(source, 'commit', '-q', '--allow-empty', '-m', 'source')
        first, fetched = plain(project, 'rev-parse', 'HEAD'), plain(source, 'rev-parse', 'HEAD')
        branch = plain(source, 'symbolic-ref', '--short', 'HEAD')
        private = private_for(project)
        # Gained after the copy was made, as a session could write it while a command runs.
        plain(project, 'config', 'filter.imprintcheck.smudge', 'echo FILTERED')

        step('writing a loose ref', project, 'update-ref', 'refs/heads/imprint-check', first)
        if ref(project, 'refs/heads/imprint-check') != first:
            raise CheckFailed('writing a loose ref: the ref is not in the repository')
        step('packing refs', project, 'pack-refs', '--all')
        if ' refs/heads/imprint-check' not in packed():
            raise CheckFailed('packing refs: the packed ref is not in the repository')
        step('deleting a packed ref', project, 'update-ref', '-d', 'refs/heads/imprint-check')
        if ref(project, 'refs/heads/imprint-check') is not None or ' refs/heads/imprint-check' in packed():
            raise CheckFailed('deleting a packed ref: the ref is still in the repository')
        runtime(join(project, 'data.txt')).unlink()
        step('a checkout', project, 'checkout', '-f', 'HEAD', '--', 'data.txt')
        if runtime(join(project, 'data.txt')).read_bytes().strip() != b'imprint':
            raise CheckFailed("a checkout: a filter the repository's settings gained during the command ran")
        step('adding a linked worktree', project, 'worktree', 'add', '-q', '-b', 'imprint-check', worktree, first)
        if ref(worktree, 'HEAD') != first or ref(project, 'refs/heads/imprint-check') != first:
            raise CheckFailed('adding a linked worktree: the worktree or its branch is not in the repository')
        if runtime(join(worktree, 'data.txt')).read_bytes().strip() != b'imprint':
            raise CheckFailed("adding a linked worktree: a filter the repository's settings gained ran")
        runtime(join(worktree, 'new.txt')).write_bytes(b'new\n')
        step('a commit in a linked worktree', worktree, 'add', 'new.txt')
        step('a commit in a linked worktree', worktree, 'commit', '-q', '-m', 'in the worktree')
        made = ref(worktree, 'HEAD')
        if made in (None, first) or ref(project, 'refs/heads/imprint-check') != made:
            raise CheckFailed('a commit in a linked worktree: the branch did not move in the repository')
        own = plain(project, 'symbolic-ref', '--short', 'HEAD')
        guarded("moving the main checkout's branch from a linked worktree", worktree, 'branch', '-f', own, made,
                private=private)
        if ref(project, f'refs/heads/{own}') != first:
            raise CheckFailed("moving the main checkout's branch from a linked worktree: the branch moved")
        step('a fetch from a path remote', project, 'fetch', '-q', '--no-tags', source,
             f'+refs/heads/{branch}:refs/remotes/imprint-check/{branch}')
        if ref(project, f'refs/remotes/imprint-check/{branch}') != fetched:
            raise CheckFailed('a fetch from a path remote: the fetched ref is not in the repository')

        stacked, stacked_tree = join(base, 'reftable'), join(base, 'reftable-worktree')
        code, _, _ = git(base, 'init', '-q', '--ref-format=reftable', stacked)
        if code == 0:
            configure(stacked)
            plain(stacked, 'commit', '-q', '--allow-empty', '-m', 'check')
            top, mine = plain(stacked, 'rev-parse', 'HEAD'), plain(stacked, 'symbolic-ref', '--short', 'HEAD')
            stacked_private = private_for(stacked)
            step('adding a linked worktree to a reftable repository', stacked, 'worktree', 'add', '-q', '-b',
                 'imprint-check', stacked_tree, top, using=stacked_private)
            if ref(stacked_tree, 'HEAD') != top or ref(stacked, 'refs/heads/imprint-check') != top:
                raise CheckFailed('adding a linked worktree to a reftable repository: the worktree or its branch '
                                  'is not in the repository')
            guarded("a second worktree on a reftable repository's checked-out branch", stacked, 'worktree', 'add',
                    '--no-checkout', join(base, 'reftable-second'), mine, private=stacked_private)
            guarded("moving a reftable repository's checked-out branch from a linked worktree", stacked_tree,
                    'branch', '-f', mine, top, private=stacked_private)
    finally:
        remove(base)


# ---------------------------------------------------- what the person is told

_STATE_LOCK = threading.Lock()


def _state_path() -> Path:
    from . import config
    return config.get_data_dir() / 'git-isolation.json'


def _load() -> dict:
    try:
        found = json.loads(_state_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'failures': {}, 'kept': []}
    if not isinstance(found, dict):
        return {'failures': {}, 'kept': []}
    return {'failures': found.get('failures') if isinstance(found.get('failures'), dict) else {},
            'kept': found.get('kept') if isinstance(found.get('kept'), list) else []}


def _save(state: dict) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    temp.write_text(json.dumps(state, indent=1), encoding='utf-8')
    os.replace(temp, path)


def record_failure(distro: str | None, key: str, message: str) -> None:
    with _STATE_LOCK:
        state = _load()
        state['failures'][distro or ''] = {'key': key, 'distro': distro, 'message': message, 'at': time.time()}
        _save(state)


def clear_failure(distro: str | None) -> None:
    with _STATE_LOCK:
        state = _load()
        if (distro or '') in state['failures']:
            del state['failures'][distro or '']
            _save(state)


def record_kept(folder: str, distro: str | None, command: str) -> None:
    with _STATE_LOCK:
        state = _load()
        state['kept'].append({'folder': folder, 'distro': distro, 'command': command, 'at': time.time()})
        _save(state)


def _exists(folder: str, distro: str | None) -> bool:
    if distro:
        from .wsl_paths import linux_to_windows
        try:
            return Path(linux_to_windows(folder, distro)).exists()
        except (OSError, ValueError):
            return True
    return os.path.lexists(folder)


def problems() -> dict:
    """What stops or stopped Imprint's git, for the Dispatcher's status and
    Needs you: ``failures`` (a git that failed the check, by place) and
    ``kept`` (folders kept after a command, while they are still there)."""
    with _STATE_LOCK:
        state = _load()
        still = [entry for entry in state['kept'] if isinstance(entry, dict) and entry.get('folder')
                 and _exists(entry['folder'], entry.get('distro'))]
        if len(still) != len(state['kept']):
            state['kept'] = still
            _save(state)
    return state


def native_command(path: str, *args: str, env: dict | None = None,
                   private: Private | None = None) -> tuple[list[str], dict]:
    """Imprint's own git in a folder of this machine (``git_isolation``),
    run by ``run`` with ``private``."""
    argv, options = isolation.native_command(path, *args, extra=env)
    if sys.platform == 'win32':
        options['creationflags'] = subprocess.CREATE_NO_WINDOW
    return argv, options


def remove_native(folder: str) -> None:
    """Delete a throwaway folder of this machine, read-only parts included."""
    def writable(function, path, _):
        os.chmod(path, stat.S_IRWXU)
        function(path)
    if os.path.isdir(folder):
        shutil.rmtree(folder, onerror=writable)


def native_root() -> str:
    """Where private settings folders are made on this machine: Imprint's data folder."""
    from . import config
    return str(config.get_data_dir() / 'git-settings')


def native_self_check(env: dict | None = None, command=native_command) -> str:
    """``ensure`` for the git this machine runs; its key."""
    key = native_key(env)
    root = native_root()
    ensure(key, None, lambda: self_check(root=root, distro=None, key=key, command=command, runtime=Path,
                                         remove=remove_native))
    return key


def common_dir(where: str, *, distro: str | None, runtime: Callable[[str], Path],
               git_dir: str | None = None) -> str | None:
    """The common git folder of the repository at ``where`` (as git names
    it; a checkout, a linked worktree or a bare repository), or of the git
    folder ``git_dir`` names, found by reading its files as git does; None
    when ``where`` holds none of them, for the caller to ask git."""
    paths = posixpath if distro else os.path

    def absolute(path: str, base: str) -> str:
        return paths.normpath(path if paths.isabs(path) else paths.join(base, path))

    if git_dir:
        found = absolute(git_dir, where)
    else:
        dot = paths.join(where, '.git')
        try:
            if runtime(dot).is_dir():
                found = dot
            elif runtime(dot).is_file():
                line = runtime(dot).read_text(encoding='utf-8', errors='surrogateescape').strip()
                if not line.lower().startswith('gitdir:'):
                    return None
                found = absolute(line.split(':', 1)[1].strip(), where)
            elif runtime(paths.join(where, 'HEAD')).is_file() and runtime(paths.join(where, 'objects')).is_dir():
                found = paths.normpath(where)
            else:
                return None
        except OSError:
            return None
    try:
        link = runtime(paths.join(found, 'commondir')).read_text(encoding='utf-8', errors='surrogateescape')
    except FileNotFoundError:
        return found
    except OSError:
        return None
    return absolute(link.strip(), found) if link.strip() else found
