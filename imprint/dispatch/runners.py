"""How each client is started for a Dispatched session (ADR 0222).

A client is started only through a one-shot mode that has an OS sandbox or
a check of each action, and never with one of its bypass flags. Each
runner says how to find the client's binary, which flags its ``--help``
must list for it to be used (an older client without them is refused, not
run with less safety), whatever else keeps it from running where it was
found (Cursor CLI's sandbox), what a run needs written before it starts
(Cursor CLI's own settings, ADR 0247), and builds its exact command line;
every command line is checked against the refused flags before it runs.
Adding a client is one entry in ``RUNNERS``.
"""

from __future__ import annotations

import glob
import json
import os
import platform
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

# Flags and values that switch a client's safety off (ADR 0222's table, and
# Cursor CLI's --approve-mcps, ADR 0247). No runner passes them; `check`
# refuses a command line that contains one.
REFUSED = frozenset({
    '--dangerously-skip-permissions', '--allow-dangerously-skip-permissions', 'bypassPermissions',
    '--dangerously-bypass-approvals-and-sandbox', '--dangerously-bypass-hook-trust', 'danger-full-access',
    '--yolo', '--force', '-f', '--allow-all', '--allow-all-tools', '--allow-all-paths', '--allow-all-urls',
    '--auto', '--approve-mcps',
})
# Options whose value switches the safety off: ``--sandbox disabled`` and ``--sandbox=disabled``.
REFUSED_VALUES = {'--sandbox': frozenset({'disabled'})}
# Variables that do the same.
REFUSED_ENV = frozenset({'COPILOT_ALLOW_ALL'})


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
    # The command that shows whether the client is signed in, how to sign in, and the words with which the
    # client says it is not, in that command's output or at the end of a session's log (ADR 0255).
    auth: tuple[str, ...] = ()
    login: str = ''
    signed_out_marks: tuple[str, ...] = ()

    def signed_out(self, text: str) -> bool:
        """Whether ``text`` says the client is not signed in."""
        return bool(text) and any(mark in text for mark in self.signed_out_marks)

    @property
    def names(self) -> tuple[str, ...]:
        return (self.binary, *self.also)

    @property
    def names_text(self) -> str:
        return ' or '.join(self.names)

    def argv(self, binary: str, context: dict) -> list[str]:
        """The command line; ``context`` holds ``session_id``, ``cwd``,
        ``git_dir`` (the repository's git folder, which commits write to),
        ``last_message`` (a file for the client's final message) and
        ``client_dir`` (a folder of this run's own, as the client sees it)."""
        raise NotImplementedError

    def prepare(self, folder: Path, context: dict, where: str | None = None) -> dict[str, str]:
        """Write what the run needs before its client starts into ``folder``
        (``context['client_dir']`` as this runtime writes it), and return the
        variables the client gets beside the Dispatcher's. ``where`` is the
        WSL distribution the client runs in, or None. Nothing by default."""
        return {}

    def problem(self, binary: str, call, where: str | None = None) -> str | None:
        """Why this client cannot run Dispatched sessions where it was found,
        although it is new enough (its sandbox cannot run there, for one), or
        None. ``call(argv)`` runs a command there: (exit code, output)."""
        return None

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
        return [binary, '-p', '--permission-mode', 'auto', '--session-id', context['session_id'],
                '--output-format', 'stream-json', '--verbose']


def toml_string(text: str) -> str:
    """``text`` as a TOML basic string, for a value Codex parses as TOML
    (``-c key=value``): a path with a quote or a backslash stays one string."""
    escaped = ''.join('\\' + char if char in '"\\' else f'\\u{ord(char):04x}' if char < ' ' or char == '\x7f'
                      else char for char in text)
    return f'"{escaped}"'


class Codex(Runner):
    def argv(self, binary: str, context: dict) -> list[str]:
        # The prompt goes in on stdin. --approve-for-me runs commands in the
        # workspace-write sandbox and has approval requests reviewed for it
        # (Codex refuses --sandbox beside it). The sandbox writes in the
        # worktree only, plus the repository's git folder its commits go to.
        writable = f"sandbox_workspace_write.writable_roots=[{toml_string(context['git_dir'])}]"
        return [binary, 'exec', '--approve-for-me', '-C', context['cwd'], '-c', writable, '--json',
                '--output-last-message', context['last_message']]


# Cursor CLI's own check of its sandbox, run where the client runs: its helper
# sits beside the real binary (the names on PATH are links to it), and
# --preflight-only exits 0 where it can confine a command, 2 where it cannot
# (on Linux, a kernel without Landlock). Without the helper on macOS,
# try Seatbelt directly; 3 means neither check is available (ADR 0262).
CURSOR_PROBE = ('helper="$(dirname "$(readlink -f "$0")")/cursorsandbox"; '
                'command=/usr/bin/true; [ -x "$command" ] || command=/bin/true; '
                'if [ ! -x "$helper" ]; then '
                'if [ "$2" = macos ] && [ -x /usr/bin/sandbox-exec ]; then '
                '/usr/bin/sandbox-exec -p "(version 1)(allow default)" "$command" || exit 2; exit 0; fi; '
                'exit 3; fi; '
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
        return [binary, '-p', '--output-format', 'stream-json', '--sandbox', 'enabled', '--trust']

    def prepare(self, folder: Path, context: dict, where: str | None = None) -> dict[str, str]:
        # The person's cli-config.json is never written: the run reads its own
        # copy from CURSOR_CONFIG_DIR. Their MCP servers (~/.cursor/mcp.json)
        # and sign-in (~/.config/cursor) stay where Cursor reads them.
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'cli-config.json').write_text(json.dumps(cursor_config(_cursor_settings(where)), indent=2) + '\n',
                                                encoding='utf-8')
        return {'CURSOR_CONFIG_DIR': context['client_dir']}

    def problem(self, binary: str, call, where: str | None = None) -> str | None:
        mac = not where and not _linux() and sys.platform == 'darwin'
        if not where and not _linux() and not mac:
            return 'its sandbox is unavailable on this platform; use WSL on Windows'
        try:
            code, output = call(['sh', '-c', CURSOR_PROBE, binary, CURSOR_POLICY, 'macos' if mac else 'linux'])
        except (OSError, RuntimeError, ValueError) as error:
            return f'its sandbox could not be checked: {error}'
        detail = ' '.join(str(output).split())[:200]
        if code == 0:
            return None
        if code == 2:
            needs = 'macOS Seatbelt is unavailable' if mac else 'on Linux it needs Landlock in the kernel'
            return f'its sandbox cannot run here ({needs})' + (f': {detail}' if detail else '')
        if code == 3:
            return f'its sandbox helper, cursorsandbox, is not beside {binary}'
        return f'its sandbox check failed (exit {code})' + (f': {detail}' if detail else '')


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
# Cursor's installer puts both names on PATH; cursor-agent first, since another tool may be called agent.
CURSOR = Cursor('cursor', 'Cursor CLI', 'cursor-agent', 'dispatch.cursor.command', also=('agent',),
                auth=('status',), login='cursor-agent login',
                signed_out_marks=('Not logged in', 'Authentication required', 'not authenticated'),
                required=('--print', '--output-format', 'stream-json', '--sandbox', '--trust'),
                note=('Your shell runs in Cursor\'s sandbox: it writes in your worktree, the repository\'s git folder '
                      'and /tmp, and nowhere else. Commit with the person\'s git identity alone: add no '
                      'Co-authored-by trailer and no other mention of Cursor to commits.'))
# In the default order: the first allowed one is the default client (ADR 0222).
RUNNERS = {runner.client: runner for runner in (CLAUDE_CODE, CODEX, CURSOR)}


def get(client: str) -> Runner:
    try:
        return RUNNERS[client]
    except KeyError:
        raise LookupError(f'No Dispatcher runner for {client}: available are {", ".join(sorted(RUNNERS))}') from None


def find(runner: Runner) -> str | None:
    """The client's binary on this system: the runner's setting when set,
    else PATH, else the binary a VS Code extension bundles."""
    from ..config_schema import resolve
    configured = str(resolve(runner.setting)[0] or '').strip()
    if configured:
        return configured if os.path.isfile(configured) else shutil.which(configured)
    found = next((path for name in runner.names if (path := shutil.which(name))), None)
    if found:
        return found
    bundled = runner.bundled()
    return bundled[0] if bundled else None


def check(argv: list[str], env: dict | None = None) -> list[str]:
    """``argv`` when it holds none of the refused flags; ValueError otherwise."""
    refused = [arg for arg in argv[1:] if arg in REFUSED or arg.split('=', 1)[0] in REFUSED
               or arg.split('=', 1)[-1] in REFUSED]
    for at, arg in enumerate(argv[1:], start=1):
        option, joined, value = arg.partition('=')
        if not joined:
            value = argv[at + 1] if at + 1 < len(argv) else ''
        if value in REFUSED_VALUES.get(option, ()):
            refused.append(f'{option} {value}')
    refused += sorted(name for name in REFUSED_ENV if (env or {}).get(name))
    if refused:
        raise ValueError(f'A Dispatched session never runs with {", ".join(refused)} (ADR 0222)')
    return argv


def command(runner: Runner, context: dict) -> list[str]:
    """The checked command line that starts ``runner``'s client; LookupError
    when its binary is not found."""
    binary = find(runner)
    if not binary:
        raise LookupError(f'{runner.label} was not found: put {runner.names_text} on PATH or set {runner.setting}')
    return check(runner.argv(binary, context))
