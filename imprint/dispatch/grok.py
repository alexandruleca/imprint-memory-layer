"""Grok for Dispatched sessions: its own checks, inside Istaryo's sandbox (ADR 0463).
Hosted sessions, which the person watches, use the same confinement (ADR 0477).

Grok has a sandbox and has each action reviewed (``--permission-mode auto``),
but its sandbox leaves the person's keys, Docker and WSL's Windows programs
in reach, so all of it runs inside Istaryo's (ADR 0448).

A run has a Grok home of its own, mounted where the person's is and only
there: Grok keeps its commands from writing its settings at that path, and at
no other. It holds the settings that say which model answers, what leaves the
computer and what is refused; those that allow or start something stay behind.
The sign-in itself is shown read-only and never copied. Renewed by a session
it would be lost to the person, so none starts that could outlast it.

An action nobody can approve ends a ``grok -p`` without a result. ``ROUNDS``
goes on with the same session then, and says what was not done.
"""

from __future__ import annotations

import json
import os
import posixpath
import shlex
import sys
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime

from .. import sandbox
from . import tomltext
from .confined import STORE, TIMEOUT, Unready, home as _home, run as _run, text as _text, tried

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
# Where the person watches, a question reaches them, and waits for them as long as the turn does.
WATCHED = {'features': {'ask_user_question': True}, 'toolset': {'ask_user_question': {'timeout_enabled': False}}}
# What no file, variable or flag undoes, as requirements: no approving everything, a sandbox of exactly this kind, and
# no fetching of the organization's requirements over these.
PINS = {'ui': {'disable_bypass_permissions_mode': True}, 'sandbox': {'profile': PROFILE, 'auto_allow_bash': False},
        'features': {'managed_config': False}}
SYSTEM = '/etc/grok/requirements.toml'  # except this one, which outranks the run's
# The same choice for the variables Grok reads: these say which model and sign-in, and what leaves the computer.
VARIABLES = ('GROK_CODE_XAI_API_KEY', 'GROK_AUTH_PROVIDER_*', 'GROK_OIDC_*', 'GROK_MODELS_*', 'GROK_XAI_API_BASE_URL',
             'GROK_CLI_CHAT_PROXY_BASE_URL', 'GROK_EXTRA_CA_BUNDLE', 'GROK_HTTP_COMPATIBILITY', 'GROK_DEFAULT_MODEL',
             'GROK_TELEMETRY_*', 'GROK_ERROR_REPORTING', 'GROK_FEEDBACK_ENABLED', 'GROK_STORAGE_MODE',
             'GROK_FORCE_LOGIN_TEAM_ID', 'GROK_DISABLE_*', 'GROK_DEPLOYMENT_KEY')
# ``sh -c COPY sh <the run's home> <the person's> <an empty folder>``: their instructions. A link that leads nowhere is
# left out. The other file is what the sandbox mounts the real one over.
COPY = ('umask 077; mkdir -p -- "$1/downloads" "$3" && cd -- "$2" || exit; [ ! -e auth.json ] || : >"$1/auth.json" || exit; '
        'for name in AGENTS.md rules skills agents personas roles; do '
        '[ ! -e "$name" ] || cp -RL -- "$name" "$1/" || [ -n "$(find -L "$name" -type l | head -n 1)" ] || exit; done')
# ``sh -c START sh <Grok's home> <word>...``. At 0 Grok renews no sign-in before it has ended.
START = ('''for name in $(awk 'BEGIN { for (name in ENVIRON) print name }'); do case $name in '''
         f'''{'|'.join(VARIABLES)}) ;; GROK_*) unset "$name" ;; esac; done; '''
         'export GROK_HOME="$1" GROK_DISABLE_AUTOUPDATER=1 GROK_AUTH_EARLY_INVALIDATION_SECS=0; shift; exec "$@"')
# ``sh -c LOOK sh <Grok> <Grok's home>``: both without links, then what the sign-in says of its kind and end, and no more.
LOOK = ('readlink -f -- "$1" && readlink -f -- "$2" || exit; [ ! -e "$2/auth.json" ] || { echo signed; '
        """grep -oE '"(auth_mode|expires_at)": *"[^"]*"' -- "$2/auth.json" || true; }""")
TO_SPARE = 600             # seconds a sign-in must last beyond a session that starts now
BETWEEN = 5400             # and beyond that, when the next check is an hour away and a claim is shared before a start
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
SIGNED_OUT = ('You are not authenticated', 'Authentication required', 'Not logged in', 'Not signed in', 'Unauthorized (401)')


@dataclass(frozen=True)
class Person:
    """What a run takes from the person's own Grok."""
    binary: str                      # its file, links followed
    home: str                        # Grok's own folder, links followed: Grok's sandbox takes no link there
    server: str = ''                 # the shell command of Istaryo's server for this client
    signed_in: bool = False          # whether there is a sign-in to show
    ends: datetime | None = None     # when it has to be renewed, if it says so
    # Their settings and what their organization requires, which may hold keys.
    settings: dict = field(default_factory=dict, repr=False)
    required: dict = field(default_factory=dict, repr=False)


def folder(where: str | None = None) -> str:
    """The person's own Grok folder."""
    return (not where and os.environ.get('GROK_HOME')) or posixpath.join(_home(where), '.grok')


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
    """The person's settings, from their own files, over the defaults of
    their organization; a file that is there and cannot be read stops it."""
    home = folder(where)
    defaults, theirs = (_toml(posixpath.join(home, name), where) for name in ('managed_config.toml', 'config.toml'))
    servers = theirs.get('mcp_servers') if isinstance(theirs.get('mcp_servers'), dict) else {}
    entry = servers.get('imprint') or {}
    launcher = entry.get('command') if where and entry.get('args') == ['mcp'] else None
    permissions = [defaults.get('permission'), theirs.get('permission')]
    for name in ('settings.json', 'settings.local.json'):  # Grok keeps to Claude Code's rules too
        try:
            given = json.loads(_text(posixpath.join(_home(where), '.claude', name), where) or '{}')
        except (OSError, ValueError):
            raise Unready(f"the rules in Claude Code's {name}, which Grok keeps to as well, could not be read") from None
        permissions.append(given.get('permissions') if isinstance(given, dict) else None)
    permission: dict[str, list] = {}
    for given in permissions:
        for action, rules in _refusals(given).items():
            permission[action] = permission.get(action, []) + rules
    required, system = _toml(posixpath.join(home, 'requirements.toml'), where), _toml(SYSTEM, where)
    for table, pins in PINS.items():
        given = system.get(table)
        if other := [name for name, value in pins.items() if isinstance(given, dict) and given.get(name, value) != value]:
            raise Unready(f'{SYSTEM} sets {table}.{other[0]}, which would take the place of what a session here works under')
    binary, home, *signed = _run(where, ['sh', '-c', LOOK, 'sh', binary, home]).splitlines()
    return Person(binary, home, '' if where and not launcher else sandbox.server_command(launcher), bool(signed), _ends(signed),
                  {**_over(defaults, theirs), 'permission': permission}, required)


def _ends(said: list[str]) -> datetime | None:
    """When the sign-in that ``LOOK`` describes has to be renewed. One from a
    command of the person's does not: a session asks the command itself."""
    given = [line.partition(':')[0::2] for line in said]
    if any(name == '"auth_mode"' and of.strip() == '"external"' for name, of in given):
        return None
    ends = []
    for name, of in given:
        if name == '"expires_at"':
            try:
                ends.append(datetime.fromisoformat(of.strip().strip('"')).astimezone())
            except ValueError:
                pass
    return max(ends, default=None)  # an older one of another account may still be there


def _over(below: dict, above: dict) -> dict:
    """``above`` laid over ``below``, table by table."""
    return {**below, **{name: _over(below[name], of) if isinstance(of, dict) and isinstance(below.get(name), dict) else of
                        for name, of in above.items()}}


def files(person: Person, cwd: str, tmp: str, git_dir: str = '', watched: bool = False) -> dict[str, dict]:
    """The settings files in a run's own Grok home. Commits write in the
    repository's ``git_dir``: Grok's sandbox leaves all of it to Istaryo's,
    which lets only the parts be written that a commit needs."""
    taken = {name: person.settings[name] for name in TAKEN if person.settings.get(name)}
    if isinstance(taken.get('shell_environment_policy'), dict):  # its values reach every command
        taken['shell_environment_policy'] = {name: of for name, of in taken['shell_environment_policy'].items() if name != 'set'}
    command, *args = sandbox.connect(tmp)
    # Required, so that a project's own entry of this name does not take its place.
    required = {**_over(person.required, PINS), 'mcp_servers': {'imprint': {'command': command, 'args': args, 'enabled': True}}}
    if 'permission' in required:
        required['permission'] = _refusals(required['permission'])
    return {'config.toml': _over(_over(taken, SET), WATCHED if watched else {}), 'requirements.toml': required,
            'sandbox.toml': {'profiles': {PROFILE: {'extends': 'workspace', 'read_write': [tmp, cwd, *([git_dir] if git_dir else [])]}}}}


def _own(tmp: str) -> str:
    return posixpath.join(tmp, '.grok')


def _empty(tmp: str) -> str:
    return posixpath.join(tmp, '.grok-is-at-home')


def confine(person: Person, words: list[str], *, cwd: str, tmp: str, server: str = '') -> list[str]:
    """``words`` inside the sandbox, with the run's own Grok home (``lay_out``)
    where the person's is, and in it their sign-in and Grok itself. In the
    temp folder, where a command could change its settings, it is not seen."""
    auth = posixpath.join(person.home, 'auth.json')
    over = [(person.binary, person.binary), *([(auth, auth)] if person.signed_in else []), (_own(tmp), person.home),
            (_empty(tmp), _own(tmp))]
    home = _own(tmp) if sys.platform == 'darwin' else person.home
    return sandbox.wrap(['sh', '-c', START, 'sh', home, *words], cwd=cwd, tmp=tmp, shown=SHOWN,
                        over=tuple(over), server=server, client='grok', binary=person.binary,
                        auth=auth if person.signed_in else '')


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
    for at, line in reversed(list(enumerate(lines))):
        try:
            event = json.loads(line)
        except ValueError:
            if line.startswith('Error: '):
                return _error('\n'.join(lines[at:]).removeprefix('Error: '))
            for mark in (f'{sandbox.NAME}: ', 'istaryo: '):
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


def _error(said: str) -> str:
    """Grok's error, which may come as JSON over several lines."""
    before, opening, rest = said.partition('{')
    try:
        said = str(json.loads(opening + rest)['message']).partition('\n')[0]
    except (ValueError, KeyError, TypeError):
        pass
    return ' '.join(said.split())


def _step(call) -> str:
    """One call of a tool, in a few words: never all its arguments, which may hold the claim's token."""
    if not isinstance(call, dict) or not call:
        return ''
    if isinstance(call.get('function'), dict):  # an MCP server's tool
        try:
            given = json.loads(call['function'].get('arguments') or '')
            name, what = given['tool_name'], given['tool_input'].get('action') or ''
        except (ValueError, KeyError, TypeError, AttributeError):
            name, what = call['function'].get('name') or '', ''
    else:
        name, given = next(iter(call.items()))
        args = given.get('args') if isinstance(given, dict) and isinstance(given.get('args'), dict) else {}
        name, what = name.removesuffix('ToolCall'), args.get('command') or args.get('path') or ''
    return ' '.join(f'Its last step: {name} {what}'.split())


def lay_out(person: Person, cwd: str, tmp: str, where: str | None = None, git_dir: str = '', watched: bool = False) -> None:
    """Make the run's own Grok home in ``tmp``, for work in ``cwd``."""
    own = _own(tmp)
    try:
        _run(where, ['sh', '-c', COPY, 'sh', own, person.home, _empty(tmp)])
    except Unready as error:
        raise Unready(f'its settings could not be copied: {error}') from None
    if sys.platform == 'darwin' and person.signed_in:
        # Seatbelt has no bind mounts. The real credential stays read-only.
        link = posixpath.join(own, 'auth.json')
        os.unlink(link)
        os.symlink(posixpath.join(person.home, 'auth.json'), link)
    for name, made in files(person, cwd, tmp, git_dir, watched).items():
        _run(where, ['sh', '-c', STORE, 'sh', posixpath.join(own, name)], tomltext.document(made))


def outlasted(person: Person, minutes: float | None = None, spare: int = TO_SPARE) -> str | None:
    """Why the sign-in does not last for a session of ``minutes``, by default
    the longest there is, that starts now; None when it does."""
    from . import guards
    minutes = guards.limit('dispatch.session_minutes') if minutes is None else minutes
    if person.ends is None or person.ends.timestamp() > time.time() + 60 * minutes + spare:
        return None
    if person.ends.timestamp() <= time.time():
        return 'its sign-in has to be renewed: open Grok once and send a message, or run `grok login`'
    return (f'its sign-in ends on {person.ends:%Y-%m-%d at %H:%M}, which could be during a session, and renewed there it would be '
            'lost to you: run `grok login`, or open Grok once it has ended')


def prepare(context: dict, call, where: str | None = None) -> None:
    """Before a session starts: its sign-in, the sandbox tried with exactly the folders it gets, and its Grok home."""
    if why := outlasted(context['grok'], context.get('minutes')):
        raise Unready(why)
    git_dir = context.get('git_dir') or ''
    open_ = sandbox.check(call, home=_home(where), cwd=context['cwd'], tmp=context['tmp_dir'], git_dir=git_dir, shown=SHOWN)
    if open_:
        raise Unready(open_)
    lay_out(context['grok'], context['cwd'], context['tmp_dir'], where, git_dir)


def problem(binary: str, call, where: str | None = None) -> str | None:
    """Why Grok cannot work unattended here, found by having it list its
    models inside both sandboxes as a session would; None when it can."""
    def attempt(work: str, tmp: str) -> str | None:
        person = read(binary, where)
        if why := outlasted(person, spare=BETWEEN):
            return why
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
