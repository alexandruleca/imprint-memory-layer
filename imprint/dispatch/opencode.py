"""OpenCode for Dispatched sessions, confined by Istaryo's sandbox (ADR 0451).

OpenCode has no sandbox and asks only for what its rules name, so it runs
inside Istaryo's (ADR 0448), always with ``--standalone``: without it the
command hands its work to OpenCode's background service, which runs outside.

A run works on copies, mounted where OpenCode looks for the person's
folders: their settings, and their sign-in without the part that renews it.
Their own database is never in its reach. It holds approvals, the addresses
of remote settings and paired machines, which the person's OpenCode acts on
later, outside any sandbox.

Every command that reads the person's settings starts in ``/``: a project's
``.opencode`` folder holds plugins, and they run in whatever reads it.
"""

from __future__ import annotations

import json
import os
import posixpath
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import sandbox

# OpenCode's folders: the variable that moves each, and where it is without one.
FOLDERS = {'config': ('XDG_CONFIG_HOME', '.config'), 'data': ('XDG_DATA_HOME', '.local/share'),
           'state': ('XDG_STATE_HOME', '.local/state'), 'cache': ('XDG_CACHE_HOME', '.cache')}
# What OpenCode reads of Claude Code's: the sandbox hides the rest of that folder.
SHOWN = ('.claude/CLAUDE.md', '.claude/skills')
FREE = 'opencode'          # the provider of OpenCode's own models, some of them free and open to anyone
# What the sandbox holds, whoever allows it. "Ask me first" for everything of one of these would leave a session that
# nobody watches unable to work.
HELD = frozenset({'*', 'shell', 'edit', 'read', 'glob', 'grep', 'external_directory', 'skill', 'subagent', 'todowrite',
                  'webfetch', 'websearch'})
RENEWED_WITHIN = 300       # seconds before the end in which OpenCode renews a sign-in
TIMEOUT = 60
# Rules after the person's own; the last one that matches counts. The sandbox decides which folders can be written.
# Nobody can answer a question, a published artifact leaves the device, and pictures and videos cost money.
RULES = [{'action': 'external_directory', 'resource': '*', 'effect': 'allow'},
         *({'action': action, 'resource': '*', 'effect': 'deny'}
           for action in ('question', 'artifact_publish', 'image_generate', 'video_generate'))]
# ``sh -c COPY sh <the run's folders> <the person's settings> <their cache>``. The service's file holds the password
# that has commands run outside.
COPY = ('umask 077; for kind in config data state cache; do mkdir -p -- "$1/$kind/opencode" || exit; done; '
        '[ ! -d "$2" ] || cp -RL -- "$2/." "$1/config/opencode/" || exit; rm -f -- "$1/config/opencode/"service.json*; '
        '[ ! -d "$3/bin" ] || cp -R -- "$3/bin" "$1/cache/opencode/"')
# A folder for trying the sandbox, beside the runs' own temp folders; prints the home folder and the new one. It gets a
# copy of the sign-in, so one that a crash left goes first.
SCRATCH = ('umask 077; mkdir -p -- "$HOME/.imprint/tmp" && '
           'find "$HOME/.imprint/tmp" -maxdepth 1 -name "check-*" -mmin +60 -exec rm -rf -- {} + ; made=$(mktemp -d -- "$HOME/.imprint/tmp/check-XXXXXX") && '
           'mkdir -- "$made/work" "$made/tmp" && printf "%s\\n" "@scratch" "$HOME" "$made"')


class Unready(RuntimeError):
    """Why OpenCode cannot work here, as people read it."""


@dataclass(frozen=True)
class Person:
    """What a run takes from the person's own OpenCode."""
    binary: str
    home: str
    model: str = ''                                      # "provider/model", with "#variant" when they chose one
    rules: list[dict] = field(default_factory=list)      # permission rules for every agent, in order
    agents: dict[str, list[dict]] = field(default_factory=dict)
    server: str = ''                                     # the shell command of Istaryo's server for this client
    others: tuple[str, ...] = ()                         # the names of their other MCP servers
    folders: dict[str, str] = field(default_factory=dict)

    @property
    def provider(self) -> str:
        return self.model.partition('/')[0]


def _run(where: str | None, argv: list[str], given: str = '') -> str:
    """The standard output of ``argv`` where OpenCode runs; Unready when it
    fails. ``given`` goes to its standard input, and may hold a sign-in."""
    if where:
        from . import wsl
        code, out, err = wsl.call(where, argv, timeout=TIMEOUT, given=given.encode())
    else:
        try:
            done = subprocess.run(argv, input=given.encode(), capture_output=True, timeout=TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            raise Unready(f'{argv[0]} did not run: {type(error).__name__}') from None
        code, out, err = done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace')
    if code:
        raise Unready(' '.join(err.split())[:300] or f'it ended with exit code {code}')
    return out


def _ask(binary: str, where: str | None, *words: str, given: str = '', settings: tuple[str, ...] = ()) -> str:
    return _run(where, ['sh', '-c', 'cd / && exec "$@"', 'sh', 'env', *settings, binary, *words, '--standalone'], given)


def _home(where: str | None) -> str:
    if where:
        from . import wsl
        return wsl.home(where)
    return str(Path.home())


def _folders(home: str, where: str | None) -> dict[str, str]:
    """The person's own OpenCode folders, as OpenCode finds them."""
    environ = {} if where else os.environ
    found = {kind: posixpath.join(environ.get(variable) or posixpath.join(home, usual), 'opencode')
             for kind, (variable, usual) in FOLDERS.items()}
    return {**found, 'config': environ.get('OPENCODE_CONFIG_DIR') or found['config']}


def read(binary: str, where: str | None = None) -> Person:
    """The person's settings as OpenCode itself puts them together."""
    try:
        documents = [entry['info'] for entry in json.loads(_ask(binary, where, 'debug', 'config')) if entry.get('type') == 'document']
    except Unready as error:
        raise Unready(f'its settings could not be read: {error}') from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unready('its settings could not be read: this version prints them in another form') from None
    model, rules, agents, servers = '', [], {}, {}
    for info in documents:
        chosen = info.get('model') or {}
        if chosen.get('model'):
            model = f"{chosen['providerID']}/{chosen['model']}" + (f"#{chosen['variant']}" if chosen.get('variant') else '')
        rules += info.get('permissions') or []
        for name, agent in (info.get('agents') or {}).items():
            agents.setdefault(name, []).extend(agent.get('permissions') or [])
        servers.update((info.get('mcp') or {}).get('servers') or {})
    command = (servers.pop('imprint', None) or {}).get('command') or []
    home = _home(where)
    launcher = command[0] if where and len(command) == 2 and command[1] == 'mcp' else None
    server = '' if where and not launcher else sandbox.server_command(launcher)
    return Person(binary, home, model, rules, agents, server, tuple(servers), _folders(home, where))


def _answered(rules: list[dict]) -> list[dict]:
    """``rules`` again, with what they ask about for everything of a ``HELD``
    action allowed. OpenCode turns every other question of an unattended run
    down and lets it go on, so what the person singled out to be asked about
    (``git push *``, a tool that sends messages) is not done without them."""
    lifted = [{**rule, 'effect': 'allow'} if _blanket(rule) else rule for rule in rules]
    return [] if lifted == rules else lifted


def _blanket(rule: dict) -> bool:
    return rule.get('effect') == 'ask' and rule.get('resource') == '*' and rule.get('action') in HELD


def settings(person: Person, tmp: str) -> dict:
    """A run's settings, which OpenCode puts after the person's and the project's."""
    asked = {name: rules for name, given in person.agents.items() if (rules := _answered(given))}
    # Their other servers act with the person's own accounts elsewhere, which no sandbox holds.
    servers = {name: {'type': 'local', 'command': ['true'], 'disabled': True} for name in person.others}
    return {'mcp': {'servers': {**servers, 'imprint': {'type': 'local', 'command': sandbox.connect(tmp), 'codemode': False}}},
            'plugins': ['-imprint'],  # Istaryo's own plugin: the session gets its instructions in the prompt
            'permissions': _answered(person.rules) + RULES,
            'agents': {name: {'permissions': rules} for name, rules in asked.items()},
            'share': 'disabled', 'update': 'disable', 'automations': False, 'snapshots': False, 'warming': False}


def _own(tmp: str, kind: str) -> str:
    return posixpath.join(tmp, '.opencode', kind)


def confine(person: Person, words: list[str], *, cwd: str, tmp: str, session: str = '') -> list[str]:
    """OpenCode with ``words``, inside the sandbox and on the run's own
    folders. Istaryo's server outside takes ``session`` for its conversation:
    OpenCode names none to its MCP servers."""
    server = f'IMPRINT_CLIENT_SESSION={shlex.quote(session)} {person.server}' if session and person.server else person.server
    variables = {'OPENCODE_CONFIG_CONTENT': json.dumps(settings(person, tmp), separators=(',', ':')),
                 'OPENCODE_DB': 'opencode.db',  # in its data folder, whatever the person's variable says
                 'OPENCODE_DISABLE_AUTOUPDATE': '1'}
    if person.provider != FREE:
        # Otherwise a title or a subtask could send the project's text to a provider the person never chose.
        variables['OPENCODE_DISABLE_FREE_MODELS'] = '1'
    return sandbox.wrap(['env', *(f'{name}={value}' for name, value in variables.items()), person.binary, *words, '--standalone'],
                        cwd=cwd, tmp=tmp, shown=SHOWN, server=server,
                        over=tuple((posixpath.join(_own(tmp, kind), 'opencode'), path) for kind, path in person.folders.items()))


def command(binary: str, context: dict) -> list[str]:
    """The command line of a Dispatched session; its prompt comes on standard input."""
    person = context.get('opencode') or Person(binary, '')
    words = ['run', '--format', 'json', '--agent', 'build', '--session', 'ses_' + context['session_id'].replace('-', ''),
             '--title', f"Dispatched session {context['session_id'][:8]}"]
    if person.model:
        words += ['--model', person.model]
    return confine(person, words, cwd=context['cwd'], tmp=context['tmp_dir'], session=context['session_id'])


def refused(argv: list[str]) -> str | None:
    """Why a command line is no Dispatched session of OpenCode's, or None."""
    if not sandbox.confined(argv):
        return "without Istaryo's sandbox"
    inner = sandbox.inner(argv)
    if '--standalone' not in inner or any(word.partition('=')[0] == '--server' for word in inner):
        return 'without a server of its own (--standalone)'
    return None


def last_words(lines: list[str]) -> str:
    """How a session ended, from its log: its last text or error, else its
    last step, or why the sandbox did not start it; '' when it says none."""
    step = ''
    for line in reversed(lines):
        try:
            event = json.loads(line)
        except ValueError:
            if line.startswith(f'{sandbox.NAME}: '):
                return line.partition(': ')[2]
            continue
        kind = event.get('type') if isinstance(event, dict) else None
        said = event.get('error' if kind == 'error' else 'part') if kind in ('text', 'error', 'tool_use') else None
        if not isinstance(said, dict):
            continue
        if kind == 'tool_use':
            given = (said.get('state') or {}).get('input') or {}
            what = given.get('command') or given.get('action') or given.get('path') or ''
            step = step or ' '.join(f"Its last step: {said.get('tool')} {what}".split())
            continue
        text = str(said.get('message' if kind == 'error' else 'text') or '').strip()
        if text:
            return f'The provider of its model refused the sign-in: {text}' if said.get('type') == 'provider.auth' else text
    return step


def lend(entries: list[dict], now: float) -> tuple[list[dict], list[str]]:
    """The person's sign-ins as a run may have them, and the providers whose
    sign-in is over. One that OpenCode renews goes without what renews it: a
    run that renewed it would end the person's own."""
    lent, over = [], []
    for entry in entries:
        value = entry['value']
        if value.get('type') == 'oauth' and value.get('expires'):
            if value['expires'] <= (now + RENEWED_WITHIN) * 1000:
                over.append(entry['integrationID'])
                continue
            entry = {**entry, 'value': {**value, 'refresh': '', 'expires': 0}}
        lent.append(entry)
    return lent, over


def lay_out(person: Person, tmp: str, where: str | None = None) -> None:
    """Make the run's own folders in ``tmp``; Unready when the sign-in for its model is over."""
    own = posixpath.join(tmp, '.opencode')
    try:
        _run(where, ['sh', '-c', COPY, 'sh', own, person.folders['config'], person.folders['cache']])
    except Unready as error:
        raise Unready(f'its settings could not be copied: {error}') from None
    try:
        entries = json.loads(_ask(person.binary, where, 'auth', 'export') or '[]')
        lent, over = lend(entries, time.time())
        if person.provider in over:
            raise Unready(f'its sign-in to {person.provider} has to be renewed: open OpenCode once and send a message')
        if lent:
            _ask(person.binary, where, 'auth', 'import', given=json.dumps(lent), settings=(
                '-u', 'OPENCODE_CONFIG_DIR', '-u', 'OPENCODE_CONFIG_CONTENT', 'OPENCODE_DB=opencode.db',
                *(f'{variable}={_own(tmp, kind)}' for kind, (variable, _) in FOLDERS.items())))
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unready('its sign-in could not be read: this version prints it in another form') from None


def prepare(context: dict, call, where: str | None = None) -> None:
    """Before a session starts: its folders, and the sandbox tried with exactly the folders it gets."""
    person = context['opencode']
    open_ = sandbox.check(call, home=person.home, cwd=context['cwd'], tmp=context['tmp_dir'], git_dir=context.get('git_dir') or '', shown=SHOWN)
    if open_:
        raise Unready(open_)
    lay_out(person, context['tmp_dir'], where)


def problem(binary: str, call, where: str | None = None) -> str | None:
    """Why OpenCode cannot work unattended here, found by having it list its
    models inside the sandbox as a session would; None when it can."""
    try:
        code, said = call(['sh', '-c', SCRATCH])
        home, scratch = said.partition('@scratch\n')[2].split('\n')[:2]
    except (OSError, RuntimeError, ValueError) as error:
        return f'its sandbox could not be tried: {error}'
    if code or not scratch.startswith('/'):
        return "its sandbox could not be tried: ~/.imprint/tmp cannot be written"
    work, tmp = posixpath.join(scratch, 'work'), posixpath.join(scratch, 'tmp')
    try:
        open_ = sandbox.check(call, home=home, cwd=work, tmp=tmp, shown=SHOWN)
        if open_:
            return open_
        person = read(binary, where)
        if not person.model:
            return ('no model is set for it: put "model": "provider/model" in OpenCode\'s opencode.json, '
                    'so that a session nobody watches uses one you chose')
        lay_out(person, tmp, where)
        listed = _run(where, confine(person, ['models'], cwd=work, tmp=tmp)).split()
        if person.model.partition('#')[0] not in listed:
            return (f'its model {person.model} cannot be used in a Dispatched session: sign in to {person.provider} '
                    f'with `opencode auth login`, or set another "model" in its opencode.json')
        return None
    except (Unready, RuntimeError, ValueError) as error:
        return str(error)
    finally:
        try:
            call(['rm', '-rf', '--', scratch])
        except (OSError, RuntimeError):
            pass  # the next try removes it
