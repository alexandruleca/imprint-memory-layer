"""Seatbelt for Dispatched clients on Apple Silicon.

Launched with isolated Python and no site imports. Only this process and
the MCP server run outside the profile. Paths reach Seatbelt as parameters.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

EXEC = '/usr/bin/sandbox-exec'
PREFIX = [sys.executable, '-I', '-S', str(Path(__file__).resolve())]


def unsupported() -> str | None:
    if platform.machine().lower() not in ('arm64', 'aarch64'):
        return 'The macOS Seatbelt sandbox requires Apple Silicon'
    if not os.access(EXEC, os.X_OK):
        return 'The macOS Seatbelt sandbox needs /usr/bin/sandbox-exec'
    return None


# AROUND in sandbox.py first establishes that the home canary could be
# created outside. The same wrapper runs this probe and the client.
INSIDE = r'''
try_write() (
  set -C
  [ ! -e "$1" ] && [ ! -L "$1" ] && echo x >"$1" && rm -f "$1"
)
try_write "$0" 2>/dev/null && echo 'open: the home folder can be written'
probe=${0##*/}
if [ -n "$1" ]; then
  for folder in "$1" "$1/refs/heads" "$1/refs/tags"; do
    try_write "$folder/$probe" 2>/dev/null && echo 'open: other Git files can be written'
  done
fi
[ ! -e /var/run/docker.sock ] || echo 'open: the Docker socket is visible'
[ -z "$2" ] || [ -z "$(ls -A "$2" 2>/dev/null)" ] || echo "open: Istaryo's data can be read"
(try_write "$TMPDIR/$probe" && try_write "./$probe") 2>/dev/null || echo 'closed: its own folders cannot be written'
echo held
'''


class Profile:
    def __init__(self):
        # What macOS opens for a program, or another application does at its
        # request, runs outside this profile.
        self.rules = ['(version 1)', '(allow default)', '(deny file-write*)',
                      '(deny network-outbound (remote unix-socket))', '(deny lsopen)', '(deny appleevent-send)']
        self.params = []

    def rule(self, action, path, *, tree=False, git_write=False):
        name = f'PATH{len(self.params)}'
        self.params.extend(('-D', f'{name}={path}'))
        match = 'subpath' if tree else 'literal'
        target = f'({match} (param "{name}"))'
        self.rules.append(f'({action} {target})')
        if git_write:
            # Git outside the sandbox must never follow a link created inside.
            self.rules.append(f'(deny file-write-create (require-all (vnode-type SYMLINK) {target}))')

    def readable(self, path, home):
        """Git resolves a path by looking at each folder on the way to it, so
        what is shown under the hidden home needs those folders' metadata.
        Their contents stay hidden."""
        self.rule('allow file-read*', path, tree=True)
        for folder in path.parents:
            if folder.is_relative_to(home):
                self.rule('allow file-read-metadata', folder)

    def git_writes(self, folder):
        if folder.is_symlink() or folder.resolve() != folder:
            raise ValueError('a writable Git folder is a symbolic link')
        self.rule('allow file-write*', folder, tree=True, git_write=True)

    def command(self):
        return [EXEC, *self.params, '-p', '\n'.join(self.rules)]


def _git(*args, optional=False):
    result = subprocess.run(['/usr/bin/git', '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null', *args],
                            stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', errors='replace', timeout=15)
    if result.returncode:
        if optional and result.returncode == 1:
            return ''
        raise ValueError('Git could not identify the linked worktree')
    return result.stdout.strip()


def _repository(profile, cwd, env, home):
    top = next((p for p in (cwd, *cwd.parents) if os.path.lexists(p / '.git')), None)
    if top is None:
        return  # the client availability probe has no repository
    link = top / '.git'
    if not link.is_file() or link.is_symlink():
        raise ValueError('macOS dispatch requires a linked Git worktree')
    own, common = (Path(s).resolve(strict=True) for s in
                   _git('rev-parse', '--path-format=absolute', '--git-dir', '--git-common-dir').splitlines())
    back = own / 'gitdir'
    if (own.parent != common / 'worktrees' or not (own / 'commondir').is_file()
            or back.is_symlink() or (own / back.read_text(encoding='utf-8').strip()).resolve() != link
            or common.is_relative_to(top) or (common / 'reftable').exists()):
        raise ValueError('macOS dispatch needs an intact linked worktree with file-based refs')
    profile.readable(common, home)
    profile.rule('deny file-write*', link)
    profile.git_writes(own)
    profile.git_writes(common / 'objects')
    for name in ('gitdir', 'commondir', 'config.worktree'):
        profile.rule('deny file-write*', own / name)
    profile.rule('allow file-write*', common / 'packed-refs.lock', git_write=True)
    branch = _git('symbolic-ref', '-q', 'HEAD', optional=True)
    if branch:
        if (not re.fullmatch(r'refs/heads/task/[A-Za-z0-9][A-Za-z0-9._-]*', branch)
                or (top.name.startswith('T-') and not branch.startswith('refs/heads/task/' + top.name[2:].lower() + '-'))):
            raise ValueError('the linked checkout is not on its Task branch')
        for part in (branch, 'logs/' + branch):
            ref = common / part
            if ref.resolve() != ref or ref.is_symlink():
                raise ValueError('the Task ref or its log is a symbolic link')
            for path in (ref, ref.with_name(ref.name + '.lock')):
                profile.rule('allow file-write*', path, git_write=True)
    # The temporary HOME has no personal Git configuration or credential helper.
    for field in ('name', 'email'):
        value = _git('config', '--get', 'user.' + field, optional=True)
        if value:
            for role in ('AUTHOR', 'COMMITTER'):
                env.setdefault(f'GIT_{role}_{field.upper()}', value)
    if _git('config', '--bool', '--get', 'commit.gpgsign', optional=True) == 'true':
        env['GIT_CONFIG_PARAMETERS'] += " 'commit.gpgsign=true'"


def _client_env(tmp):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('DYLD_', 'VSCODE_', 'OPENCODE_', 'XDG_', 'GIT_CONFIG_', 'BASH_FUNC_'))
           and not any(word in k.upper() for word in ('TOKEN', 'SECRET', 'CREDENTIAL', 'PASSWORD'))
           and k not in ('SSH_AUTH_SOCK', 'GIT_ASKPASS', 'SSH_ASKPASS', 'DOCKER_HOST', 'BASH_ENV', 'ENV',
                         'GIT_DIR', 'GIT_COMMON_DIR', 'GIT_WORK_TREE', 'PYTHONPATH', 'NODE_OPTIONS')}
    home = tmp / '.home'
    home.mkdir(mode=0o700, exist_ok=True)
    if home.is_symlink():
        raise ValueError('the run home is a symbolic link')
    env.update(HOME=str(home), CFFIXED_USER_HOME=str(home), TMPDIR=str(tmp), TMP=str(tmp), TEMP=str(tmp),
               GIT_CONFIG_PARAMETERS="'maintenance.auto=false' 'gc.auto=0'")
    return env


def _profile(cwd, tmp, options, shown, env):
    home = Path.home().resolve()
    if any(home.is_relative_to(path) for path in (cwd, tmp)) or cwd.is_relative_to(tmp) or tmp.is_relative_to(cwd):
        raise ValueError('the worktree and temporary folder must be separate, private folders')
    profile = Profile()
    profile.rule('deny file-read*', home, tree=True)
    for path in (cwd, tmp):
        profile.readable(path, home)
        profile.rule('allow file-write*', path, tree=True)
        profile.rule('deny file-write-unlink', path)
    profile.rule('allow file-write*', '/dev/null')
    _repository(profile, cwd, env, home)
    for name in shown:
        path = home / name
        if path.resolve() == path:
            profile.readable(path, home)
    if binary := options.get('binary'):
        profile.readable(Path(binary).resolve(), home)
    if options.get('client') == 'grok':
        own = tmp / '.grok'
        if own.is_symlink():
            raise ValueError('the Grok home is a symbolic link')
        if auth := options.get('auth'):
            source = Path(auth).resolve(strict=True)
            profile.readable(source, home)
        for name in ('auth.json', 'config.toml', 'requirements.toml', 'sandbox.toml', 'managed_config.toml'):
            profile.rule('deny file-write*', own / name)
        profile.rule('deny file-write-unlink', own)
    if options.get('client') == 'opencode':
        profile.rule('deny file-write*', tmp / '.opencode/settings.json')
        profile.rule('deny file-write-unlink', tmp / '.opencode')
    data = Path(options['data']).resolve()
    profile.rule('deny file-read*', data, tree=True)
    profile.rule('deny file-write*', data, tree=True)
    for path in ('/private/var/run/docker.sock', '/var/run/docker.sock'):
        profile.rule('deny file-read*', path)
    return profile


# The server runs outside Seatbelt and answers a ping before the client
# starts. Keep both pipes and the connector immutable to that client.
BROKER = r'''
tools=$1 server=$2
shift 2
(
  while [ ! -e "$tools/over" ]; do
    {
      printf '%s\n' '{"jsonrpc":"2.0","id":"istaryo-ready","method":"ping"}'
      [ -e "$tools/over" ] || exec cat <"$tools/in"
    } | /bin/sh -c "$server" 2>>"$tools/server.log" | {
      read -r first
      [ ! -e "$tools/over" ] || exit 0
      case $first in
        *istaryo-ready*) true >"$tools/up" && exec cat >"$tools/out" ;;
        *) true >"$tools/down" && true >"$tools/out" ;;
      esac
    }
    sleep 1
  done
) &
keeper=$!
finish() {
  true >"$tools/over"
  kill "$keeper" 2>/dev/null
  for pause in .1 0; do
    true <>"$tools/in" 3<>"$tools/out"
    sleep "$pause"
  done
}
trap finish EXIT
trap 'exit 143' TERM INT HUP
waited=0
until [ -e "$tools/up" ]; do
  if [ -e "$tools/down" ] || [ "$waited" -ge 600 ]; then
    echo "istaryo-sandbox: Istaryo's tools did not start" >&2
    exit 78
  fi
  sleep .1
  waited=$((waited + 1))
done
"$@"
'''
CONNECT = 'dir=${0%/*}; exec 3<&0; cat <&3 >"$dir/in" & exec 3<&-; exec cat <"$dir/out"\n'


def _start(words):
    if why := unsupported():
        raise ValueError(why)
    work, scratch, extra, shown, raw, _, server, *client = words
    if extra or not client:
        raise ValueError('Seatbelt needs a command and cannot grant extra writable folders')
    cwd, tmp = Path(work).resolve(strict=True), Path(scratch).resolve(strict=True)
    if Path(scratch).is_symlink() or not tmp.is_dir():
        raise ValueError('the temporary folder is not a private directory')
    os.chdir(cwd)
    env = _client_env(tmp)
    profile = _profile(cwd, tmp, json.loads(raw), shown.splitlines(), env)
    if not server:
        os.execve(EXEC, [*profile.command(), *client], env)
    tools = tmp / '.tools'
    tools.mkdir(mode=0o700)
    for name in ('in', 'out'):
        os.mkfifo(tools / name, mode=0o600)
    (tools / 'connect').write_text(CONNECT, encoding='utf-8')
    profile.rule('deny file-write*', tools, tree=True)
    profile.rule('allow file-write-data', tools / 'in')
    profile.rule('deny file-read*', tools / 'server.log')
    # The broker needs the real home for Istaryo. Restore the private
    # client home inside Seatbelt before starting the program.
    child = [*profile.command(), '/usr/bin/env', 'HOME=' + env['HOME'],
             'CFFIXED_USER_HOME=' + env.pop('CFFIXED_USER_HOME'), *client]
    env['HOME'] = str(Path.home())
    os.execve('/bin/sh', ['/bin/sh', '-c', BROKER, 'istaryo-sandbox', str(tools), server, *child], env)


if __name__ == '__main__':
    try:
        _start(sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f'istaryo-sandbox: macOS Seatbelt could not start: {error}', file=sys.stderr)
        sys.exit(78)
