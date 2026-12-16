"""How each client is started for a Dispatched session (ADR 0222).

A client is started only through a one-shot mode that has an OS sandbox or
a check of each action, and never with one of its bypass flags. Each
runner says how to find the client's binary, which flags its ``--help``
must list for it to be used (an older client without them is refused, not
run with less safety), whatever else keeps it from running where it was
found (Cursor CLI's sandbox), what a run needs written before it starts
(Cursor CLI's own settings, ADR 0247), and builds its exact command line;
every command line is checked against the refused flags before it runs.
A client without either, or whose own sandbox leaves ways out, runs inside
Istaryo's (OpenCode, ADR 0455; Grok, ADR 0460).
Adding a client is one entry in ``RUNNERS``.
"""

from __future__ import annotations

import glob
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .. import sandbox
from . import grok, opencode
from .tomltext import string as toml_string

# Flags and values that switch a client's safety off (ADR 0222's table, and
# Cursor CLI's --approve-mcps, ADR 0247). No runner passes them; `check`
# refuses a command line that contains one.
REFUSED = frozenset({
    '--dangerously-skip-permissions', '--allow-dangerously-skip-permissions', 'bypassPermissions',
    '--dangerously-bypass-approvals-and-sandbox', '--dangerously-bypass-hook-trust', 'danger-full-access',
    '--yolo', '--force', '-f', '--allow-all', '--allow-all-tools', '--allow-all-paths', '--allow-all-urls',
    '--auto', '--approve-mcps', '--always-approve',
})
# Options whose value switches the safety off: ``--sandbox disabled`` and ``--sandbox=disabled``, Grok's ``off`` too.
REFUSED_VALUES = {'--sandbox': frozenset({'disabled', 'off'})}
# Variables that do the same.
REFUSED_ENV = frozenset({'COPILOT_ALLOW_ALL'})
# Folders under the home where installers put a command without the login
# shell's PATH reaching it: OpenCode's installer (~/.opencode/bin, added to
# PATH in .bashrc or .zshrc only), bun, npm with a user prefix, nvm and Volta;
# on Windows also npm's and Scoop's.
USER_BINS = ('.opencode/bin', '.grok/bin', '.bun/bin', '.npm-global/bin', '.local/bin', '.volta/bin', '.nvm/versions/node/*/bin')
WINDOWS_BINS = ('AppData/Roaming/npm', 'scoop/shims')


@dataclass(frozen=True)
class Runner:
    client: str     # as the Board names it: "claude-code"
    label: str      # as people read it: "Claude Code"
    binary: str     # the command's name on PATH
    setting: str    # the setting that names the binary when it is not on PATH
    help_args: tuple[str, ...] = ('--help',)
    required: tuple[str, ...] = ()   # what that help must list
    # The VS Code extension that bundles the client, and its binary's path inside it
    # ({exe} and {platform} filled in for the system it is looked for on).
    extension: str = ''
    inside: str = ''
    # What a session of this client needs to know about its own sandbox, added to the prompt.
    note: str = ''
    # Other names of the same command on PATH, looked for after ``binary``.
    also: tuple[str, ...] = ()
    # For a client whose names another program may take on PATH (ADR 0440): the folder under the home where
    # its own installer keeps a folder per version, the binary in each, and the line its --version prints, as
    # an expression grep -E and ``re`` read alike. Empty: whatever holds a name is the client.
    versions: str = ''
    version_line: str = ''
    # The command that shows whether the client is signed in, how to sign in, and the words with which the
    # client says it is not, in that command's output or at the end of a session's log (ADR 0255).
    auth: tuple[str, ...] = ()
    login: str = ''
    signed_out_marks: tuple[str, ...] = ()
    # An assignment before that sign-in command which keeps the client's binary from handing a terminal to the
    # program that took its name (ADR 0440).
    own_terminal: str = ''
    # Folders under the home to look in when PATH has no such command (``USER_BINS``).
    folders: tuple[str, ...] = ()

    def signed_out(self, text: str) -> bool:
        """Whether ``text`` says the client is not signed in."""
        return bool(text) and any(mark in text for mark in self.signed_out_marks)

    def login_with(self, binary: str | None) -> str:
        """The command that signs the client in, for a POSIX shell; by its
        binary's path where another program may hold its name (ADR 0440)."""
        if not (self.versions and binary):
            return self.login
        command = self.login.replace(self.binary, shlex.quote(binary), 1)
        return f'{self.own_terminal} {command}' if self.own_terminal else command

    @property
    def names(self) -> tuple[str, ...]:
        return (self.binary, *self.also)

    @property
    def names_text(self) -> str:
        return ' or '.join(self.names)

    @property
    def install_mark(self) -> str:
        """What the path of a binary its installer keeps contains: ``/cursor-agent/versions/``."""
        return f"/{'/'.join(PurePosixPath(self.versions).parts[-2:])}/" if self.versions else ''

    def is_own(self, path: str, said: str = '') -> bool:
        """Whether the file ``path`` (links followed) is this client, by its
        folder, or by ``said``, the line its ``--version`` printed (ADR 0440)."""
        if not self.versions:
            return True
        return self.install_mark in path.replace('\\', '/') or bool(re.search(self.version_line, said))

    def installed(self) -> str | None:
        """The binary of the newest version its installer keeps here: the last
        version folder by name, in byte order, as Cursor names them by date
        (``2026.12.14-b001b4d``)."""
        if not self.versions:
            return None
        root = Path.home() / self.versions
        try:
            names = sorted((entry.name for entry in root.iterdir() if not entry.name.startswith('.')), reverse=True)
        except OSError:
            return None
        paths = (str(root / name / self.binary) for name in names)
        return next((path for path in paths if os.path.isfile(path) and os.access(path, os.X_OK)), None)

    def argv(self, binary: str, context: dict) -> list[str]:
        """The command line; ``context`` holds ``session_id``, ``cwd``,
        ``git_dir`` (the repository's git folder, which commits write to and
        no runner's sandbox may write, ADR 0347),
        ``last_message`` (a file for the client's final message),
        ``client_dir`` (a folder of this run's own, as the client sees it) and
        ``tmp_dir`` (the run's temp folder, its ``TMPDIR``, ADR 0324)."""
        raise NotImplementedError

    def prepare(self, folder: Path, context: dict, where: str | None = None) -> dict[str, str]:
        """Write what the run needs before its client starts into ``folder``
        (``context['client_dir']`` as this runtime writes it), and return the
        variables the client gets beside the Dispatcher's. ``where`` is the
        WSL distribution the client runs in, or None. Nothing by default."""
        return {}

    def unsupported(self, where: str | None = None) -> str | None:
        """Why this client never runs Dispatched sessions on this system, or
        in the WSL distribution ``where``, whether or not it is installed
        there; None when it may. Checked before the client is looked for."""
        return None

    def problem(self, binary: str, call, where: str | None = None) -> str | None:
        """Why this client cannot run Dispatched sessions where it was found,
        although it is new enough (its sandbox cannot run there, for one), or
        None. ``call(argv)`` runs a command there: (exit code, output)."""
        return None

    def refused(self, argv: list[str]) -> str | None:
        """Why this client never runs with ``argv``, whatever flags it holds
        (outside the sandbox it depends on), or None (``check``)."""
        return None

    def heading(self, context: dict) -> str:
        """A line for the start of a session's log with what the client does not say there itself."""
        return ''

    def offers(self, binary: str, call, where: str | None = None) -> dict:
        """What this client can do safely where it was found beyond what every
        run gets, as entries for its runs' ``context`` (Codex: loopback inside
        its sandbox, ADR 0260); checked with the client, as ``problem``. Nothing by default."""
        return {}

    def bundle(self, system: str | None = None) -> tuple[str, str] | None:
        """(extension folder glob, binary inside it) on ``system`` (VS Code's
        name, ``linux-x64``; default: this one), or None without an extension."""
        if not self.extension:
            return None
        system = system or _vscode_suffix()
        os_name, arch = system.split('-', 1)
        exe = '.exe' if os_name == 'win32' else ''
        platform_name = {'win32': 'windows', 'darwin': 'macos'}.get(os_name, 'linux') + \
            ('-aarch64' if arch == 'arm64' else '-x86_64')
        return f'{self.extension}-*-{system}', self.inside.format(exe=exe, platform=platform_name)

    @property
    def bundles(self) -> tuple[tuple[str, str], ...]:
        found = self.bundle()
        return (found,) if found else ()

    def bundled(self) -> list[str]:
        """The binaries VS Code extensions installed for this client here, newest first."""
        found = []
        for root in (Path.home() / '.vscode' / 'extensions', Path.home() / '.vscode-server' / 'extensions'):
            for pattern, inside in self.bundles:
                found += [os.path.normpath(os.path.join(folder, inside)) for folder in glob.glob(str(root / pattern))]
        return sorted((path for path in found if os.path.isfile(path)), key=_version_key, reverse=True)


def _version_key(path: str) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r'(\d+)', path)]


def _arm() -> bool:
    return platform.machine().lower() in ('arm64', 'aarch64')


def _vscode_suffix() -> str:
    """VS Code's name for this system in an extension folder: ``linux-x64``, ``win32-x64``, ``darwin-arm64``."""
    system = {'win32': 'win32', 'darwin': 'darwin'}.get(sys.platform, 'linux')
    return f"{system}-{'arm64' if _arm() else 'x64'}"


class ClaudeCode(Runner):
    def argv(self, binary: str, context: dict) -> list[str]:
        # The prompt goes in on stdin. "auto" has a classifier check each
        # action; stream-json with --verbose keeps every event in the log.
        # The run's temp folder is one of its working folders, as its worktree
        # is: files it writes there need no extra check (ADR 0324).
        extra = ['--add-dir', context['tmp_dir']] if context.get('tmp_dir') else []
        return [binary, '-p', '--permission-mode', 'auto', '--session-id', context['session_id'], *extra,
                '--output-format', 'stream-json', '--verbose']


# Codex's permission profile for a Dispatched session that may use loopback
# (ADR 0260): the workspace-write sandbox, with network "enabled" only behind
# Codex's managed proxy. On Linux the proxy puts commands in a network
# namespace of their own: they bind and connect on its loopback, the device's
# own loopback services and every outside address stay unreachable, and the
# proxy, which allows no domain, refuses them all. allow_local_binding keeps
# local addresses off the proxy (NO_PROXY), so clients that honour the proxy
# variables reach the servers a test started. Without the proxy feature,
# network.enabled opens all network: ``check`` refuses it alone.
CODEX_PROFILE = 'imprint-dispatch'
CODEX_PROXY = 'network_proxy'
CODEX_LOOPBACK = ('--enable', CODEX_PROXY, '-c', f'default_permissions="{CODEX_PROFILE}"',
                  '-c', f'permissions.{CODEX_PROFILE}.extends=":workspace"',
                  '-c', f'permissions.{CODEX_PROFILE}.network.enabled=true',
                  '-c', f'permissions.{CODEX_PROFILE}.network.allow_local_binding=true')


def live_feature(listing: str, name: str) -> bool:
    """Whether ``codex features list`` lists ``name`` at a stage other than
    removed: Codex accepts a removed feature's name silently, but drops what it did."""
    for line in listing.splitlines():
        words = line.split()
        if words and words[0] == name:
            return len(words) >= 3 and 'removed' not in words[1:-1]
    return False


# What a binary is, asked where it runs and in the folder it starts in (ADR
# 0260): the file it names with its links followed, and that file's first four
# bytes in hex; for a "#!" script, also the one program its first line names
# (through env, on PATH), that program's file and its first four bytes. Nothing
# found from the folder counts: the kernel looks a relative interpreter up from
# it, and env a program on a PATH whose entry is empty or relative, so such a
# script gets no answer beyond its head. Its own errors stay silent, and the
# answer comes between @probe and @end, so a warning wsl.exe adds is left
# out; any other answer is no.
LINUX_PROBE = ('exec 2>/dev/null; trap \'echo @end\' EXIT; echo @probe; '
               'magic() { od -An -N4 -tx1 "$1" | tr -dc 0-9a-f; }; '
               'real=$(readlink -f -- "$1") && [ -f "$real" ] || exit 3; '
               'head=$(magic "$real"); printf \'%s\\n\' "$real" "$head"; '
               'case $head in 2321*) ;; *) exit 0;; esac; '
               'IFS= read -r line < "$real"; set -f; set -- ${line#??}; set +f; '
               'case $1 in /*) ;; *) exit 0;; esac; [ "${1##*/}" = env ] && shift; [ $# -eq 1 ] || exit 0; '
               'case $1 in /*) found=$1;; *) case :$PATH: in *:[!/]*) exit 0;; esac; '
               'found=$(command -v "$1") || exit 0;; esac; '
               'inner=$(readlink -f -- "$found") && [ -f "$inner" ] || exit 0; '
               'printf \'%s\\n\' "$1" "$inner" "$(magic "$inner")"')
ELF = '7f454c46'
# Codex's npm launcher starts the build for the platform its node runs on:
# under a Linux node, the Linux one. It is the package's own bin/codex.js
# (codex-cli/package.json); any other node script is a wrapper, which may
# start a Windows Codex the same way (a Codex review's finding, ADR 0260).
CODEX_LAUNCHERS = ('node', 'nodejs')
CODEX_NPM_LAUNCHER = '/node_modules/@openai/codex/bin/codex.js'


def linux_program(binary: str, call) -> bool:
    """Whether ``binary`` starts a Linux program where ``call`` runs commands,
    in the folder the client starts in (ADR 0260): its file, links followed,
    is an ELF executable, or Codex's npm launcher (``@openai/codex``'s
    ``bin/codex.js``, links followed) whose ``#!`` line names node alone and
    that node's file is one. A Windows executable, which WSL runs through
    interop, any other script (a wrapper may start anything, a Node one
    included), a file the probe cannot read and an answer that is not the
    probe's are no; so are a relative ``binary``, a relative interpreter and
    a node found through an empty or relative PATH entry, which each name
    another file from another folder."""
    if not binary.startswith('/'):
        return False
    try:
        code, output = call(['sh', '-c', LINUX_PROBE, 'sh', binary])
    except (OSError, RuntimeError, ValueError):
        return False
    lines = str(output).splitlines()
    try:
        lines = lines[lines.index('@probe') + 1:lines.index('@end')]
    except ValueError:
        return False
    if code != 0 or not lines or not lines[0].startswith('/'):
        return False
    if lines[1:] == [ELF]:
        return True
    return (len(lines) == 5 and lines[0].endswith(CODEX_NPM_LAUNCHER) and lines[1].startswith('2321')
            and lines[2].rpartition('/')[2] in CODEX_LAUNCHERS and lines[3].startswith('/') and lines[4] == ELF)


class Codex(Runner):
    def argv(self, binary: str, context: dict) -> list[str]:
        # The prompt goes in on stdin. --approve-for-me runs commands in the
        # workspace-write sandbox and has approval requests reviewed for it
        # (Codex refuses --sandbox beside it). The sandbox writes in the
        # worktree only; where ``offers`` found it safe, its commands may use
        # loopback (ADR 0260). Its sandbox writes in $TMPDIR, the run's own
        # temp folder, unless the person's settings exclude it: named here too
        # (ADR 0324). Never the repository's git folder: it holds the settings
        # and hooks git runs outside the sandbox, and commits already go
        # through the reviewed escalation (ADR 0347).
        roots = [context['tmp_dir']] if context.get('tmp_dir') else []
        writable = f"sandbox_workspace_write.writable_roots=[{', '.join(toml_string(root) for root in roots)}]"
        loopback = list(CODEX_LOOPBACK) if context.get('loopback') else []
        return [binary, 'exec', '--approve-for-me', '-C', context['cwd'], '-c', writable, *loopback, '--json',
                '--output-last-message', context['last_message']]

    def offers(self, binary: str, call, where: str | None = None) -> dict:
        # A Linux program on Linux only (WSL included): on Windows its sandbox
        # already reaches loopback, the device's services too, and the profile
        # there opens all network; WSL runs a Windows Codex through interop, so
        # neither the place nor the path proves a Linux one, only the file that
        # starts does, as found from the folder it starts in (``call`` runs
        # there); on macOS it was never tried (ADR 0260).
        if not (where or _linux()) or not linux_program(binary, call):
            return {}
        try:
            code, listing = call([binary, 'features', 'list'])
        except (OSError, RuntimeError, ValueError):
            return {}
        return {'loopback': True} if code == 0 and live_feature(str(listing), CODEX_PROXY) else {}


# Cursor CLI's own check of its sandbox, run where the client runs: its helper
# sits beside the real binary (the names on PATH are links to it), and
# --preflight-only exits 0 where it can confine a command, 2 where it cannot
# (on Linux, a kernel without Landlock). 3: no helper there.
# Cursor's own sandbox helper, beside its binary, tried on a harmless command:
# 0 it runs; 2 it cannot (no Landlock, Seatbelt refused); 3 no helper; with
# "macos" as its second argument, 4 no helper but Seatbelt is there, which
# Cursor uses itself and refuses to start without (ADR 0269). The caller says
# which system it is, so the probe and its reading of the answer agree.
CURSOR_PROBE = ('helper="$(dirname "$(readlink -f "$0")")/cursorsandbox"; '
                'command=/usr/bin/true; [ -x "$command" ] || command=/bin/true; '
                'if [ ! -x "$helper" ]; then '
                '[ "$2" = macos ] && [ -x /usr/bin/sandbox-exec ] && exit 4; exit 3; fi; '
                'printf %s "$1" | "$helper" --policy /dev/stdin --preflight-only -- "$command"')
CURSOR_POLICY = '{"sandbox":{"type":"workspace_readwrite","cwd":"/tmp"}}'
# Imprint's tools, which print mode refuses unless the allow-list names them (ADR 0247).
CURSOR_IMPRINT_TOOLS = 'Mcp(imprint:*)'


def cursor_config(person: dict | None) -> dict:
    """A Dispatched Cursor session's ``cli-config.json``: the person's own
    settings (their model, allow and deny lists) with the allow-list mode
    whatever theirs, the sandbox on, Imprint's tools allowed, and commits and
    pull requests not attributed to the agent (ADR 0247)."""
    config = json.loads(json.dumps(person)) if isinstance(person, dict) else {}
    config.setdefault('version', 1)
    config['approvalMode'] = 'allowlist'  # never "unrestricted", Cursor's Run Everything
    sandbox = config.get('sandbox') if isinstance(config.get('sandbox'), dict) else {}
    config['sandbox'] = {**sandbox, 'mode': 'enabled'}
    config['attribution'] = {'attributeCommitsToAgent': False, 'attributePRsToAgent': False}
    permissions = config.get('permissions') if isinstance(config.get('permissions'), dict) else {}
    allow = [rule for rule in permissions.get('allow') or [] if isinstance(rule, str)]
    deny = [rule for rule in permissions.get('deny') or [] if isinstance(rule, str)]
    config['permissions'] = {'allow': allow + [CURSOR_IMPRINT_TOOLS] * (CURSOR_IMPRINT_TOOLS not in allow), 'deny': deny}
    return config


def _cursor_settings(where: str | None) -> dict | None:
    """The person's own ``cli-config.json``, where Cursor CLI reads it, or None."""
    if where:
        from . import wsl
        text = wsl.read(where, wsl.home(where) + '/.cursor/cli-config.json')
    else:
        folder = os.environ.get('CURSOR_CONFIG_DIR', '').strip() or (
            os.path.join(os.environ['XDG_CONFIG_HOME'], 'cursor') if os.environ.get('XDG_CONFIG_HOME', '').strip()
            else str(Path.home() / '.cursor'))
        try:
            text = Path(folder, 'cli-config.json').read_text(encoding='utf-8')
        except OSError:
            text = None
    try:
        found = json.loads(text) if text else None
    except ValueError:
        return None
    return found if isinstance(found, dict) else None


def _linux() -> bool:
    return sys.platform.startswith('linux')


class Cursor(Runner):
    def argv(self, binary: str, context: dict) -> list[str]:
        # The prompt goes in on stdin. Print mode refuses a folder it has not
        # trusted, and every worktree is a new one: --trust. --sandbox enabled
        # confines its shell to the worktree, whatever the person's own
        # setting; the run's own settings (``prepare``) keep the allow-list,
        # allow Imprint's tools and attribute nothing to the agent (ADR 0247).
        # The run's temp folder is a workspace root of its own, which its
        # sandbox lets the shell write, as it does the worktree (ADR 0324).
        extra = ['--add-dir', context['tmp_dir']] if context.get('tmp_dir') else []
        return [binary, '-p', '--output-format', 'stream-json', '--sandbox', 'enabled', '--trust', *extra]

    def prepare(self, folder: Path, context: dict, where: str | None = None) -> dict[str, str]:
        # The person's cli-config.json is never written: the run reads its own
        # copy from CURSOR_CONFIG_DIR. Their MCP servers (~/.cursor/mcp.json)
        # and sign-in (~/.config/cursor) stay where Cursor reads them.
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'cli-config.json').write_text(json.dumps(cursor_config(_cursor_settings(where)), indent=2) + '\n',
                                                encoding='utf-8')
        return {'CURSOR_CONFIG_DIR': context['client_dir']}

    def unsupported(self, where: str | None = None) -> str | None:
        # Its sandbox runs on Linux (Landlock) and macOS (Seatbelt); native
        # Windows has none, and a WSL distribution is Linux (ADRs 0247, 0269).
        if not where and not _linux() and sys.platform != 'darwin':
            return 'its sandbox does not run on native Windows: for projects inside WSL the Dispatcher starts it there'
        return None

    def problem(self, binary: str, call, where: str | None = None) -> str | None:
        mac = not where and not _linux() and sys.platform == 'darwin'
        unsupported = self.unsupported(where)
        if unsupported:
            return unsupported
        try:
            code, output = call(['sh', '-c', CURSOR_PROBE, binary, CURSOR_POLICY, 'macos' if mac else 'linux'])
        except (OSError, RuntimeError, ValueError) as error:
            return f'its sandbox could not be checked: {error}'
        detail = ' '.join(str(output).split())[:200]
        if code == 0 or (code == 4 and mac):
            return None
        if code == 2:
            needs = 'macOS refused its Seatbelt profile' if mac else 'on Linux it needs Landlock in the kernel'
            return f'its sandbox cannot run here ({needs})' + (f': {detail}' if detail else '')
        if code == 3:
            return f'its sandbox helper, cursorsandbox, is not beside {binary}' + (
                ', and macOS has no sandbox-exec' if mac else '')
        return f'its sandbox check failed (exit {code})' + (f': {detail}' if detail else '')


class OpenCode(Runner):
    def argv(self, binary: str, context: dict) -> list[str]:
        return opencode.command(binary, context)

    def offers(self, binary: str, call, where: str | None = None) -> dict:
        return {'opencode': opencode.read(binary, where)}

    def prepare(self, folder: Path, context: dict, where: str | None = None) -> dict[str, str]:
        # Nothing goes into ``folder``: for a distribution it lies on the Windows side, which the sandbox hides.
        from .clients import _call
        opencode.prepare(context, lambda argv: _call(argv, where), where)
        return {}

    def heading(self, context: dict) -> str:
        return json.dumps({'type': 'istaryo_session', 'client': self.client, 'model': context['opencode'].model}) + '\n'

    def refused(self, argv: list[str]) -> str | None:
        return opencode.refused(argv)

    def unsupported(self, where: str | None = None) -> str | None:
        return sandbox.unsupported(where)

    def problem(self, binary: str, call, where: str | None = None) -> str | None:
        return opencode.problem(binary, call, where)


class Grok(Runner):
    def argv(self, binary: str, context: dict) -> list[str]:
        return grok.command(binary, context)

    def offers(self, binary: str, call, where: str | None = None) -> dict:
        return {'grok': grok.read(binary, where)}

    def prepare(self, folder: Path, context: dict, where: str | None = None) -> dict[str, str]:
        from .clients import _call  # nothing goes into ``folder``, as for OpenCode
        grok.prepare(context, lambda argv: _call(argv, where), where)
        return {}

    def refused(self, argv: list[str]) -> str | None:
        return grok.refused(argv)

    def unsupported(self, where: str | None = None) -> str | None:
        return sandbox.unsupported(where)

    def problem(self, binary: str, call, where: str | None = None) -> str | None:
        return grok.problem(binary, call, where)


def program(path: str, said: str) -> str:
    """How a reason names a program: the line its ``--version`` printed, else its file."""
    return ' '.join(said.split())[:80] or path


@dataclass(frozen=True)
class Foreign:
    """Another program that holds one of a client's names on PATH (ADR 0440)."""
    name: str    # the name it holds: "cursor-agent"
    path: str    # its file, links followed
    said: str    # the line its --version printed, or ''

    def reason(self, runner: Runner) -> str:
        return (f'{self.name} on PATH is {program(self.path, self.said)}, not {runner.label}: '
                f'install {runner.label} or set {runner.setting}')


@dataclass(frozen=True)
class Found:
    """What looking for a client's binary found: the binary, or None and the
    other program that holds its name, if one does."""
    binary: str | None
    foreign: Foreign | None = None


# The same lookup where a client runs inside a WSL distribution, for a login
# shell there: prints "@own <binary>", or "@other", the name, the program's
# file and its --version line, between tabs. The WSL profile probe in
# cmd/wsl.go carries the same text (tests compare the two).
LOOKUP = r'''LC_ALL=C; export LC_ALL
said=; other=; seen=:
t=; command -v timeout >/dev/null 2>&1 && t='timeout 10'
own() {
  said=
  case $2 in *@INSTALL@*) return 0;; esac
  said=$($t "$1" --version </dev/null 2>/dev/null | head -n 1)
  printf '%s\n' "$said" | grep -Eq '@LINE@'
}
for name in @NAMES@; do
  found=$(command -v "$name") || continue
  case $found in /*) ;; *) continue;; esac
  real=$(readlink -f -- "$found") || real=$found
  case $seen in *":$real:"*) continue;; esac
  seen=$seen$real:
  if own "$found" "$real"; then printf '@own %s\n' "$found"; exit 0; fi
  [ -n "$other" ] || other=$(printf '%s\t%s\t%s' "$name" "$real" "$said")
done
newest=
for kept in "$HOME"/@VERSIONS@/*/@BINARY@; do
  if [ -f "$kept" ] && [ -x "$kept" ]; then newest=$kept; fi
done
if [ -n "$newest" ]; then printf '@own %s\n' "$newest"; exit 0; fi
if [ -n "$other" ]; then printf '@other\t%s\n' "$other"; fi
'''


def lookup_script(runner: Runner) -> str:
    """``LOOKUP`` for ``runner``'s names, version folder and version line."""
    parts = {'@INSTALL@': runner.install_mark, '@LINE@': runner.version_line, '@NAMES@': ' '.join(runner.names),
             '@VERSIONS@': runner.versions, '@BINARY@': runner.binary}
    script = LOOKUP
    for name, value in parts.items():
        script = script.replace(name, value)
    return script


def read_lookup(output: str) -> Found:
    """What ``lookup_script`` printed, whatever the login shell printed before it."""
    for line in reversed(output.splitlines()):
        if line.startswith('@own /'):
            return Found(line[len('@own '):])
        if line.startswith('@other\t') and len(parts := line.split('\t', 3)) == 4:
            return Found(None, Foreign(*parts[1:]))
    return Found(None)


CLAUDE_CODE = ClaudeCode('claude-code', 'Claude Code', 'claude', 'dispatch.claude_code.command',
                         required=('--permission-mode', 'auto', '--session-id', '--output-format'),
                         extension='anthropic.claude-code', inside='resources/native-binary/claude{exe}',
                         auth=('auth', 'status'), login='claude auth login',
                         signed_out_marks=('"loggedIn": false', 'Not logged in', 'Please run /login', 'Invalid API key'))
CODEX = Codex('codex', 'Codex', 'codex', 'dispatch.codex.command', help_args=('exec', '--help'),
              required=('--sandbox', 'workspace-write', '--approve-for-me', '--json', '--output-last-message'),
              extension='openai.chatgpt', inside='bin/{platform}/codex{exe}',
              auth=('login', 'status'), login='codex login', signed_out_marks=('Not logged in', '401 Unauthorized'),
              note=('Your sandbox keeps git\'s own folders read-only, so `git add` and `git commit` fail with '
                    '"Permission denied" on an index.lock. Run each git command that writes (add, commit) with '
                    'escalated permissions: the reviewer approves commits on your task branch in your worktree. '
                    'Never escalate a push, a merge, or a command outside your worktree.'))
# Cursor's installer puts both names on PATH, as links into a folder per
# version; cursor-agent first, since another tool may be called agent. Cursor
# CLI itself may switch both names to the Grok CLI, so each is checked. Once it
# has, its own binary started in a terminal hands over to Grok, unless the
# variable it sets for that handover is there already (ADR 0440).
CURSOR = Cursor('cursor', 'Cursor CLI', 'cursor-agent', 'dispatch.cursor.command', also=('agent',),
                versions='.local/share/cursor-agent/versions',
                version_line=r'^[0-9]{4}\.[0-9]{2}\.[0-9]{2}-[0-9a-f]+$',
                auth=('status',), login='cursor-agent login',
                signed_out_marks=('Not logged in', 'Authentication required', 'not authenticated'),
                own_terminal='CURSOR_AGENT_GROK_HANDOFF=1',
                required=('--print', '--output-format', 'stream-json', '--sandbox', '--trust', '--add-dir'),
                note=('Your shell runs in Cursor\'s sandbox: it writes in your worktree, the repository\'s git folder, '
                      '$TMPDIR and /tmp, and nowhere else; build throwaway copies under $TMPDIR. '
                      'Commit with the person\'s git identity alone: add no '
                      'Co-authored-by trailer and no other mention of Cursor to commits.'))
OPENCODE = OpenCode('opencode', 'OpenCode', 'opencode', 'dispatch.opencode.command', folders=USER_BINS,
                    help_args=('run', '--help'), login='opencode auth login',
                    required=('--standalone', '--format', '--session', '--agent', '--model', '--title'),
                    note=('You run in Istaryo\'s sandbox: you can write in your worktree and $TMPDIR and nowhere else, and '
                          'commit on your task branch alone. The person\'s keys and sign-ins, Docker and Windows programs '
                          'are out of reach. Build throwaway copies under $TMPDIR. An action that is refused because it '
                          'would need the person\'s permission stays refused: do without it. '
                          'Commit with the person\'s git identity alone: add no Co-authored-by trailer and no mention '
                          'of OpenCode to commits. Nobody sees a question you ask in this conversation: ask a Question '
                          'on the Task instead.'))
GROK = Grok('grok', 'Grok', 'grok', 'dispatch.grok.command', folders=USER_BINS, login='grok login',
            signed_out_marks=grok.SIGNED_OUT,
            required=('--prompt-file', '--output-format', 'stream-json', '--permission-mode', '--sandbox', '--session-id',
                      '--resume', '--no-memory', '--no-plan', '--allow'),
            note=('You run in two sandboxes: you can write in your worktree and $TMPDIR and nowhere else, and commit on your '
                  'task branch alone. The person\'s keys and sign-ins, Docker and Windows programs are out of reach. '
                  'Build throwaway copies under $TMPDIR. A reviewer checks each action, and sends what it cannot judge to a '
                  'person who is not there, so write commands it can: one command per call, paths written out in full, no '
                  '`cd`, and no redirect to a path that holds a variable. An action that was not run for want of an approval '
                  'stays that way: go another way. Commit with the person\'s git identity alone: add no Co-authored-by '
                  'trailer and no mention of Grok to commits. Nobody sees a question you ask in this conversation: ask a '
                  'Question on the Task instead.'))
# In the default order: the first allowed one is the default client (ADR 0222).
RUNNERS = {runner.client: runner for runner in (CLAUDE_CODE, CODEX, CURSOR, OPENCODE, GROK)}


def get(client: str) -> Runner:
    try:
        return RUNNERS[client]
    except KeyError:
        raise LookupError(f'No Dispatcher runner for {client}: available are {", ".join(sorted(RUNNERS))}') from None


def configured(runner: Runner, where: str | None = None) -> str:
    """The binary the runner's setting names for this system, or for the WSL
    distribution ``where``; empty when it names none for that place. In a
    distribution only a Linux path counts; on Windows a Linux path names the
    binary in WSL, not here."""
    from ..config_schema import resolve
    value = str(resolve(runner.setting)[0] or '').strip()
    if where:
        return value if value.startswith('/') else ''
    return '' if sys.platform == 'win32' and value.startswith('/') else value


def version_said(binary: str) -> str:
    """The first line ``binary --version`` prints, or '' when it does not run."""
    options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        done = subprocess.run([binary, '--version'], capture_output=True, timeout=10, check=False,
                              stdin=subprocess.DEVNULL, **options)
    except (OSError, subprocess.SubprocessError):
        return ''
    return (done.stdout.decode('utf-8', 'replace').splitlines() or [''])[0]


def lookup(runner: Runner) -> Found:
    """The client's binary on this system: the runner's setting when it names
    one for this system, else PATH, passing over another program that holds
    its name (its folder is looked at first, its ``--version`` asked only when
    that does not tell; ADR 0440), else the newest version its own installer
    keeps, else the binary a VS Code extension bundles."""
    named = configured(runner)
    if named:
        return Found(named if os.path.isfile(named) else shutil.which(named))
    foreign, seen = None, set()
    for name in runner.names:
        path = shutil.which(name)
        if not path or (real := os.path.realpath(path)) in seen:
            continue
        seen.add(real)
        if runner.is_own(real) or runner.is_own(real, said := version_said(path)):
            return Found(path)
        foreign = foreign or Foreign(name, real, said)
    kept = runner.installed() or in_folders(runner.binary, runner.folders)
    if kept:
        return Found(kept)
    bundled = runner.bundled()
    return Found(bundled[0] if bundled else None, foreign)


def in_folders(name: str, folders: tuple[str, ...]) -> str | None:
    """A command in the first of ``folders`` under the home (a folder may hold a ``*``) that has it."""
    if sys.platform == 'win32' and folders:
        folders = (*folders, *WINDOWS_BINS)
    paths = [match for folder in folders for match in sorted(glob.glob(str(Path.home() / folder)), reverse=True)]
    return shutil.which(name, path=os.pathsep.join(paths)) if paths else None


def find(runner: Runner) -> str | None:
    """The client's binary on this system (``lookup``), or None."""
    return lookup(runner).binary


def _bare(value: str) -> str:
    """A setting's value as a word: TOML's quotes and a built-in profile's colon
    taken off (``":danger-full-access"`` is ``danger-full-access``)."""
    return value.strip().strip('"\'').lstrip(':')


def _leaves(setting: str) -> list[tuple[tuple[str, ...], object]]:
    """A ``-c key=value`` setting as Codex reads it, as (path, value) pairs:
    the value parsed as TOML, else taken as a string, and inline tables
    opened (``network={enabled=true}`` is ``network.enabled``)."""
    key, _, value = setting.partition('=')
    key, value = key.strip(), value.strip()
    try:
        document = tomllib.loads(f'{key} = {value}')
    except tomllib.TOMLDecodeError:
        try:
            document = tomllib.loads(f'{key} = {toml_string(value)}')
        except tomllib.TOMLDecodeError:
            return [(tuple(key.split('.')), value)]
    found = []

    def walk(path, node):
        if isinstance(node, dict) and node:
            for name, inner in node.items():
                walk((*path, name), inner)
        else:
            found.append((path, node))
    walk((), document)
    return found


def _options(argv: list[str]):
    """Each argument of ``argv`` after the binary as (option, value,
    attached), the way Codex's parser reads a value: ``--name=value`` or
    ``--name value``, and a short option's ``-c value``, ``-c=value`` or
    ``-cvalue`` (ADR 0260). ``attached`` is true when the value was part of
    the same argument."""
    for at, arg in enumerate(argv[1:], start=1):
        following = argv[at + 1] if at + 1 < len(argv) else ''
        if arg.startswith('-') and not arg.startswith('--') and len(arg) > 2:
            yield arg[:2], arg[3:] if arg[2] == '=' else arg[2:], True
            continue
        option, joined, value = arg.partition('=')
        yield option, value if joined else following, bool(joined)


def _opened(argv: list[str]) -> list[str]:
    """The Codex settings and feature switches in ``argv`` that would let a
    session reach beyond loopback (ADR 0260): network access in the sandbox,
    the managed proxy switched off or network enabled without it, a domain
    allowed through it, one of its ``dangerously_`` settings, or a refused
    value inside a setting (``x={sandbox_mode="danger-full-access"}``)."""
    settings, enabled, disabled = [], set(), set()
    for option, value, _ in _options(argv):
        if option in ('-c', '--config'):
            settings.append(value)
        elif option in ('--enable', '--disable'):
            (enabled if option == '--enable' else disabled).add(value)
    opened = [f'--disable {CODEX_PROXY}'] if CODEX_PROXY in disabled else []
    leaves = [(setting, path, value) for setting in settings for path, value in _leaves(setting)]
    proxy = CODEX_PROXY in enabled or any(path in (('features', CODEX_PROXY), ('features', CODEX_PROXY, 'enabled'))
                                          and value is True for _, path, value in leaves)
    for setting, path, value in leaves:
        after_network = path[path.index('network') + 1:] if 'network' in path else ()
        if ((path == ('sandbox_workspace_write', 'network_access') and value is not False)
                or (path[:2] == ('features', CODEX_PROXY) and value is False)
                or (path[-2:] == ('network', 'enabled') and value is not False and not proxy)
                or (any(part.startswith('dangerously_') for part in path) and value is not False)
                or any(part in ('domains', 'allowed_domains') for part in after_network)
                or (isinstance(value, str) and _bare(value) in REFUSED)):
            opened.append(setting)
    return list(dict.fromkeys(opened))


def check(argv: list[str], env: dict | None = None, runner: Runner | None = None) -> list[str]:
    """``argv`` when it holds none of the refused flags, and is one ``runner``
    starts its client with; ValueError otherwise."""
    whole = argv
    argv = sandbox.inner(argv) if sandbox.confined(argv) else argv
    refused = [arg for arg in argv[1:] if arg in REFUSED or arg.split('=', 1)[0] in REFUSED
               or _bare(arg.split('=', 1)[-1]) in REFUSED]
    for option, value, attached in _options(argv):
        if value in REFUSED_VALUES.get(option, ()) or (attached and not option.startswith('--') and _bare(value) in REFUSED):
            refused.append(f'{option} {value}')
    refused += _opened(argv)
    refused += sorted(name for name in REFUSED_ENV if (env or {}).get(name))
    if refused:
        raise ValueError(f'A Dispatched session never runs with {", ".join(refused)} (ADRs 0222, 0260)')
    why = runner.refused(whole) if runner else None
    if why:
        raise ValueError(f'A Dispatched {runner.label} session never runs {why} (ADRs 0455, 0460)')
    return whole


def command(runner: Runner, context: dict) -> list[str]:
    """The checked command line that starts ``runner``'s client; LookupError
    when its binary is not found."""
    binary = find(runner)
    if not binary:
        raise LookupError(f'{runner.label} was not found: put {runner.names_text} on PATH or set {runner.setting}')
    return check(runner.argv(binary, context), runner=runner)
