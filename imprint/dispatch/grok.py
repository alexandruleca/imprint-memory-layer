"""Grok for Dispatched sessions: its own checks, inside Istaryo's sandbox (ADR 0458).

Grok has a sandbox and has each action reviewed (``--permission-mode auto``),
but its sandbox leaves the person's keys, Docker and WSL's Windows programs
in reach, so all of it runs inside Istaryo's (ADR 0448).

A run has a Grok home of its own, mounted where the person's is. It holds the
settings that say which model answers, what leaves the computer and what is
refused; those that allow or start something stay behind. The sign-in itself
is shown read-only and never copied. Grok renews one shortly before its end
and the old one is void then, so the person's own Grok renews it first when
it would end during a session.

An action nobody can approve ends a ``grok -p`` without a result. ``ROUNDS``
goes on with the same session then, and says what was not done.
"""

from __future__ import annotations

import json
import os
import posixpath
import shlex
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .. import sandbox
from . import tomltext
from .confined import STORE, TIMEOUT, Unready, home as _home, run as _run, tried

# What Grok reads of other clients' folders: the sandbox hides the rest of them.
SHOWN = ('.claude/CLAUDE.md', '.claude/rules', '.claude/skills', '.cursor/rules', '.cursor/skills')
PROFILE = 'istaryo'        # the profile of Grok's own sandbox that a run works in
# The settings a run takes over: the model, the sign-in and the way to both, what leaves the computer, which tools
# there are, and what is refused. Any other, one of a later version included, stays behind.
TAKEN = ('models', 'model', 'model_providers', 'endpoints', 'auth', 'auth_provider', 'grok_com_config', 'network',
         'telemetry', 'diagnostics', 'harness', 'features', 'compat', 'tools', 'toolset', 'disable_web_search', 'skills',
         'subagents', 'session', 'auto_mode', 'shell_environment_policy', 'permission')
# Nobody can answer a question, pictures and videos cost money, and the servers of the person's account act with their
# accounts elsewhere, which no sandbox holds.
SET = {'features': {'ask_user_question': False, 'image_gen': False, 'video_gen': False, 'remember_mode': False},
       'managed_mcps': {'enabled': False, 'gateway_tools_enabled': False},
       'auto_mode': {'enabled': True}, 'cli': {'auto_update': False}}
# The same choice for the variables Grok reads: these say which model and sign-in, and what leaves the computer.
VARIABLES = ('GROK_CODE_XAI_API_KEY', 'GROK_AUTH_PROVIDER_*', 'GROK_OIDC_*', 'GROK_MODELS_*', 'GROK_XAI_API_BASE_URL',
             'GROK_CLI_CHAT_PROXY_BASE_URL', 'GROK_EXTRA_CA_BUNDLE', 'GROK_HTTP_COMPATIBILITY', 'GROK_DEFAULT_MODEL',
             'GROK_TELEMETRY_*', 'GROK_ERROR_REPORTING', 'GROK_FEEDBACK_ENABLED', 'GROK_STORAGE_MODE',
             'GROK_FORCE_LOGIN_TEAM_ID', 'GROK_DISABLE_*', 'GROK_DEPLOYMENT_KEY')
# ``sh -c COPY sh <the run's home> <the person's>``: their instructions, and their organization's defaults with the
# signature. A link that leads nowhere is left out. The other files are what the sandbox mounts the real ones over.
COPY = ('umask 077; mkdir -p -- "$1/downloads" && cd -- "$2" || exit; [ ! -e auth.json ] || : >"$1/auth.json" || exit; '
        'for name in AGENTS.md rules skills agents personas roles managed_config.toml managed_config.sig.json; do '
        '[ ! -e "$name" ] || cp -RL -- "$name" "$1/" || [ -n "$(find -L "$name" -type l | head -n 1)" ] || exit; done')
# ``sh -c START sh <Grok's home> <word>...``. At 0 Grok renews no sign-in before it has ended.
START = ('''for name in $(awk 'BEGIN { for (name in ENVIRON) print name }'); do case $name in '''
         f'''{'|'.join(VARIABLES)}) ;; GROK_*) unset "$name" ;; esac; done; '''
         'export GROK_HOME="$1" GROK_DISABLE_AUTOUPDATER=1 GROK_AUTH_EARLY_INVALIDATION_SECS=0; shift; exec "$@"')
# ``sh -c RENEW sh <Grok's home> <Grok> <seconds>``: renew a sign-in that ends within that time. One that is renewed
# again at once never lasts so long. In ``/``: a project's own settings are read inside the sandbox only.
RENEW = ('cd / && [ -e "$1/auth.json" ] || exit 0; mark() { stat -L -c "%i %y" -- "$1"; }; '
         'export GROK_HOME="$1" GROK_DISABLE_AUTOUPDATER=1 GROK_AUTH_EARLY_INVALIDATION_SECS="$3"; '
         '"$2" models >/dev/null && was=$(mark "$1/auth.json") && "$2" models >/dev/null && '
         '{ [ "$was" = "$(mark "$1/auth.json")" ] || echo short; }')
TO_SPARE = 1800            # seconds a sign-in lasts beyond the longest session: the claim is shared before it starts
# ``sh -c ROUNDS sh <folder> <session> <most rounds> <Grok> <flag>...``, with the prompt on standard input.
ROUNDS = '''dir=$1 session=$2 most=$3 round=1 how=--session-id; shift 3
mkdir -p -- "$dir" && cat >"$dir/prompt" || exit
while :; do
  { "$@" "$how" "$session" --prompt-file "$dir/prompt" 2>"$dir/said"; echo $? >"$dir/code"; } | tee "$dir/events"
  cat "$dir/said" >&2
  read -r code <"$dir/code"
  [ "$code" = 0 ] || exit "$code"
  ! grep -q '^{"type":"result"' "$dir/events" || exit 0
  open=$(sed -n 's/^.*permission required: *//p' "$dir/said" | tail -n 1)
  [ -n "$open" ] || exit 0
  [ "$round" -lt "$most" ] || { echo "istaryo: it was stopped after $most actions that need an approval nobody can give here. The last: $open" >&2; exit 1; }
  round=$((round + 1)) how=--resume
  printf '%s\\n' "Your last action was not run, because it needs an approval and nobody can give one in this session: $open" \\
    'Do not try it again as it was. Go another way: one command per call, every path written out in full, no cd, and files in your worktree and your temp folder only. If there is no other way, say so on the Task as your instructions tell you. Then go on with the Task.' >"$dir/prompt"
done'''
MOST_ROUNDS = 25
FLAGS = ('--output-format', 'stream-json', '--permission-mode', 'auto', '--sandbox', PROFILE, '--no-memory', '--no-plan',
         '--allow', 'MCPTool(imprint__*)')
SIGNED_OUT = ('You are not authenticated', 'Authentication required', 'Not logged in')


@dataclass(frozen=True)
class Person:
    """What a run takes from the person's own Grok."""
    binary: str                      # its file, links followed
    home: str                        # Grok's own folder
    server: str = ''                 # the shell command of Istaryo's server for this client
    signed_in: bool = False          # whether there is a sign-in to show
    # Their settings and what their organization requires, which may hold keys.
    settings: dict = field(default_factory=dict, repr=False)
    required: dict = field(default_factory=dict, repr=False)


def folder(where: str | None = None) -> str:
    """The person's own Grok folder."""
    return (not where and os.environ.get('GROK_HOME')) or posixpath.join(_home(where), '.grok')


def _text(path: str, where: str | None) -> str:
    """What is in the person's file ``path``, '' without one."""
    if where:
        from . import wsl
        return wsl.read(where, path) or ''
    try:
        return Path(path).read_text(encoding='utf-8')
    except FileNotFoundError:
        return ''


def _toml(path: str, where: str | None) -> dict:
    try:
        return tomllib.loads(_text(path, where))
    except (OSError, ValueError) as error:  # whose text may hold a line of the file
        raise Unready(f'its {posixpath.basename(path)} could not be read: {type(error).__name__}') from None


def _refusals(permission, named=('deny', 'ask')) -> dict:
    """What ``permission`` refuses or asks about, as ``[permission]`` has it."""
    given = permission if isinstance(permission, dict) else {}
    kept = {action: [rule for rule in given[action] if isinstance(rule, str)] for action in named if isinstance(given.get(action), list)}
    rules = [rule for rule in given.get('rules') or () if isinstance(rule, dict) and rule.get('action') in named]
    return {**kept, **({'rules': rules} if rules else {})}


def read(binary: str, where: str | None = None) -> Person:
    """The person's settings, from their own files."""
    home = folder(where)
    theirs = _toml(posixpath.join(home, 'config.toml'), where)
    servers = theirs.get('mcp_servers') if isinstance(theirs.get('mcp_servers'), dict) else {}
    entry = servers.get('imprint') or {}
    launcher = entry.get('command') if where and entry.get('args') == ['mcp'] else None
    permission = _refusals(theirs.get('permission'))
    for name in ('settings.json', 'settings.local.json'):  # Grok keeps to Claude Code's rules too
        try:
            given = json.loads(_text(posixpath.join(_home(where), '.claude', name), where) or '{}')
        except (OSError, ValueError):
            raise Unready(f"the rules in Claude Code's {name}, which Grok keeps to as well, could not be read") from None
        for action, rules in _refusals(given.get('permissions') if isinstance(given, dict) else None).items():
            permission[action] = permission.get(action, []) + rules
    binary, _, signed = _run(where, ['sh', '-c', 'readlink -f -- "$1" && { [ ! -e "$2" ] || echo signed; }', 'sh', binary,
                                     posixpath.join(home, 'auth.json')]).partition('\n')
    return Person(binary, home, '' if where and not launcher else sandbox.server_command(launcher), bool(signed.strip()),
                  {**theirs, 'permission': permission}, _toml(posixpath.join(home, 'requirements.toml'), where))


def _over(below: dict, above: dict) -> dict:
    """``above`` laid over ``below``, table by table."""
    return {**below, **{name: _over(below[name], of) if isinstance(of, dict) and isinstance(below.get(name), dict) else of
                        for name, of in above.items()}}


def files(person: Person, cwd: str, tmp: str) -> dict[str, dict]:
    """The settings files in a run's own Grok home."""
    taken = {name: person.settings[name] for name in TAKEN if person.settings.get(name)}
    if isinstance(taken.get('shell_environment_policy'), dict):  # its values reach every command
        taken['shell_environment_policy'] = {name: of for name, of in taken['shell_environment_policy'].items() if name != 'set'}
    command, *args = sandbox.connect(tmp)
    # As a requirement, so that a project's own entry of this name does not take its place, and a project's settings
    # for Claude Code do not allow everything.
    ours = {'ui': {'disable_bypass_permissions_mode': True},
            'mcp_servers': {'imprint': {'command': command, 'args': args, 'enabled': True}}}
    return {'config.toml': _over(taken, SET), 'requirements.toml': _over(person.required, ours),
            'sandbox.toml': {'profiles': {PROFILE: {'extends': 'workspace', 'read_write': [tmp, cwd]}}}}


def _own(tmp: str) -> str:
    return posixpath.join(tmp, '.grok')


def confine(person: Person, words: list[str], *, cwd: str, tmp: str, server: str = '') -> list[str]:
    """``words`` inside the sandbox, with the run's own Grok home (``lay_out``)
    where the person's is, and in it their sign-in and Grok itself."""
    auth = posixpath.join(person.home, 'auth.json')
    over = [(person.binary, person.binary), *([(auth, auth)] if person.signed_in else []), (_own(tmp), person.home)]
    return sandbox.wrap(['sh', '-c', START, 'sh', person.home, *words], cwd=cwd, tmp=tmp, shown=SHOWN, over=tuple(over), server=server)


def command(binary: str, context: dict) -> list[str]:
    """The command line of a Dispatched session; its prompt comes on standard input."""
    person = context.get('grok') or Person(binary, posixpath.join(context['tmp_dir'], '.grok'))
    words = ['sh', '-c', ROUNDS, 'sh', posixpath.join(context['tmp_dir'], '.rounds'), context['session_id'], str(MOST_ROUNDS),
             person.binary, *FLAGS]
    # Grok names no conversation to its MCP servers, and itself as Cursor, so Istaryo's gets both from here.
    server = f"IMPRINT_CLIENT=grok IMPRINT_CLIENT_SESSION={shlex.quote(context['session_id'])} {person.server}" if person.server else ''
    return confine(person, words, cwd=context['cwd'], tmp=context['tmp_dir'], server=server)


def refused(argv: list[str]) -> str | None:
    """Why a command line is no Dispatched session of Grok's, or None."""
    if not sandbox.confined(argv):
        return "without Istaryo's sandbox"
    inner = sandbox.inner(argv)
    for flag, value in (('--permission-mode', 'auto'), ('--sandbox', PROFILE)):
        at = [i for i, word in enumerate(inner) if word.partition('=')[0] == flag]
        if [inner[i:i + 2] for i in at] != [[flag, value]]:
            return f'without {flag} {value}'
    return None


def last_words(lines: list[str]) -> str:
    """How a session ended, from its log: why it was stopped or did not
    start, its last text or error, else its last step; '' when it says none."""
    step = ''
    for line in reversed(lines):
        try:
            event = json.loads(line)
        except ValueError:
            for mark in (f'{sandbox.NAME}: ', 'istaryo: ', 'Error: '):
                if line.startswith(mark):
                    return line.removeprefix(mark).strip()
            continue
        kind = event.get('type') if isinstance(event, dict) else None
        if kind == 'result' and event.get('is_error') and str(event.get('result') or '').strip():
            return str(event['result']).strip()
        if kind == 'assistant' and isinstance(event.get('message'), dict):
            parts = event['message'].get('content')
            text = '\n'.join(str(part.get('text') or '') for part in parts if isinstance(part, dict)) if isinstance(parts, list) else str(parts or '')
            if text.strip():
                return text.strip()
        if kind == 'tool_call' and not step:
            step = _step(event.get('tool_call'))
    return step


def _step(call) -> str:
    """One call of a tool, in a few words: never its arguments whole, which may hold the claim's token."""
    name, given = next(iter(call.items()), ('', None)) if isinstance(call, dict) else ('', None)
    args = given.get('args') if isinstance(given, dict) and isinstance(given.get('args'), dict) else {}
    inner = args.get('args') if isinstance(args.get('args'), dict) else {}
    what = args.get('command') or args.get('path') or ' '.join(str(part) for part in (args.get('toolName') or args.get('name'), inner.get('action')) if part)
    return ' '.join(f"Its last step: {name.removesuffix('ToolCall')} {what}".split()) if name else ''


def lay_out(person: Person, cwd: str, tmp: str, where: str | None = None) -> None:
    """Make the run's own Grok home in ``tmp``, for work in ``cwd``."""
    own = _own(tmp)
    try:
        _run(where, ['sh', '-c', COPY, 'sh', own, person.home])
    except Unready as error:
        raise Unready(f'its settings could not be copied: {error}') from None
    for name, made in files(person, cwd, tmp).items():
        _run(where, ['sh', '-c', STORE, 'sh', posixpath.join(own, name)], tomltext.document(made))


def renew(person: Person, where: str | None = None) -> None:
    """Have the person's Grok renew a sign-in that could end during a
    session; Unready when it cannot last for one."""
    from . import guards
    minutes = guards.limit('dispatch.session_minutes')
    try:
        said = _run(where, ['sh', '-c', RENEW, 'sh', person.home, person.binary, str(int(60 * minutes + TO_SPARE))], limit=2 * TIMEOUT)
    except Unready as error:
        raise Unready(f'its sign-in could not be checked: {error}') from None
    if said.strip():
        raise Unready(f'its sign-in ends sooner than a session may ({minutes:g} minutes, dispatch.session_minutes), and renewed '
                      'inside one it would be lost to you: set a lower limit, or give Grok an API key')


def prepare(context: dict, call, where: str | None = None) -> None:
    """Before a session starts: its folders, and the sandbox tried with exactly the folders it gets."""
    person = context['grok']
    open_ = sandbox.check(call, home=_home(where), cwd=context['cwd'], tmp=context['tmp_dir'], git_dir=context.get('git_dir') or '', shown=SHOWN)
    if open_:
        raise Unready(open_)
    lay_out(person, context['cwd'], context['tmp_dir'], where)


def problem(binary: str, call, where: str | None = None) -> str | None:
    """Why Grok cannot work unattended here, found by having it list its
    models inside both sandboxes as a session would; None when it can."""
    def attempt(work: str, tmp: str) -> str | None:
        person = read(binary, where)
        renew(person, where)
        lay_out(person, work, tmp, where)
        try:
            said = _run(where, confine(person, [person.binary, '--sandbox', PROFILE, 'models'], cwd=work, tmp=tmp, server=person.server),
                        limit=sandbox.STARTING + TIMEOUT)
        except Unready as error:
            raise Unready(f'it does not start inside the sandbox: {error}') from None
        if any(mark in said for mark in SIGNED_OUT):
            return 'it is not signed in here: run `grok login`'
        return None
    return tried(call, SHOWN, attempt)
