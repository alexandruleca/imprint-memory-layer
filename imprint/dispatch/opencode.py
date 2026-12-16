"""OpenCode for Dispatched sessions, confined by Istaryo's sandbox (ADR 0451).

OpenCode has no sandbox and asks only for what its rules name, so it runs
inside Istaryo's (ADR 0448), always with ``--standalone``: without it the
command hands its work to OpenCode's background service, which runs outside.

A run works on copies, mounted where OpenCode looks for the person's
folders: their settings, and their sign-in without the part that renews it.
Their own database is never in its reach. It holds approvals, the addresses
of remote settings and paired machines, which the person's OpenCode acts on
later, outside any sandbox.

A command that reads the person's settings outside the sandbox starts in
``/``: a project's ``.opencode`` folder holds plugins, and they run in
whatever reads it. What the project adds is read inside.
"""

from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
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
EVERYTHING = re.compile(r'\*+( \*)?')   # as OpenCode's isUniversalPattern
# The last rule that matches counts, so these come after all others. Nobody can answer a question or give a secret, a
# published artifact leaves the device, and pictures and videos cost money.
REFUSED = [{'action': action, 'resource': '*', 'effect': 'deny'}
           for action in ('question', 'request_secret', 'artifact_publish', 'generate_image', 'generate_video')]
# Agents that a session never works as: it is started as ``build``, and others are asked as subagents.
SESSION_AGENT = 'build'
# ``sh -c COPY sh <the run's folders> <the person's settings> <their cache>``. A link that leads nowhere is left out.
# The services' files (service.json, and service-<name>.json of other channels) hold the password that has commands run
# outside.
COPY = ('umask 077; for kind in config data state cache; do mkdir -p -- "$1/$kind/opencode" || exit; done; '
        '[ ! -d "$2" ] || cp -RL -- "$2/." "$1/config/opencode/" || [ -n "$(find -L "$2" -type l | head -n 1)" ] || exit; '
        'rm -f -- "$1/config/opencode/"service*.json*; '
        '[ ! -d "$3/bin" ] || cp -R -- "$3/bin" "$1/cache/opencode/"')
# A folder for trying the sandbox, beside the runs' own temp folders; prints the home folder and the new one. It gets a
# copy of the sign-in, so one that a crash left goes first.
SCRATCH = ('umask 077; mkdir -p -- "$HOME/.imprint/tmp" && '
           'find "$HOME/.imprint/tmp" -maxdepth 1 -name "check-*" -mmin +15 -exec rm -rf -- {} + ; made=$(mktemp -d -- "$HOME/.imprint/tmp/check-XXXXXX") && '
           'mkdir -- "$made/work" "$made/tmp" && printf "%s\\n" "@scratch" "$HOME" "$made"')
# ``sh -c STORE sh <file>``, with what goes into it on standard input.
STORE = 'umask 077; cat >"$1"'
# ``sh -c START sh <the run's settings> <OpenCode> <words>...``: rules for every agent can outgrow a command line.
START = 'OPENCODE_CONFIG_CONTENT=$(cat -- "$1") && export OPENCODE_CONFIG_CONTENT && shift && exec "$@"'
LONGEST = 120_000          # Linux starts no program with a variable of 131,072 bytes


class Unready(RuntimeError):
    """Why OpenCode cannot work here, as people read it."""


@dataclass(frozen=True)
class Person:
    """What a run takes from the person's own OpenCode."""
    binary: str
    home: str
    model: str = ''                  # "provider/model", with "#variant" when they chose one
    server: str = ''                 # the shell command of Istaryo's server for this client
    others: tuple[str, ...] = ()     # the names of their other MCP servers
    folders: dict[str, str] = field(default_factory=dict)

    @property
    def provider(self) -> str:
        return self.model.partition('/')[0]


def _run(where: str | None, argv: list[str], given: str = '', limit: int = TIMEOUT) -> str:
    """The standard output of ``argv`` where OpenCode runs; Unready when it
    fails. ``given`` goes to its standard input, and may hold a sign-in.
    ``timeout`` ends all that ``argv`` started, also inside a distribution."""
    argv = ['timeout', '-k', '5', str(limit), *argv]
    if where:
        from . import wsl
        code, out, err = wsl.call(where, argv, timeout=limit + 30, given=given.encode())
    else:
        try:
            done = subprocess.run(argv, input=given.encode(), capture_output=True, timeout=limit + 30, check=False)
        except (OSError, subprocess.SubprocessError) as error:
            raise Unready(f'it did not run: {type(error).__name__}') from None
        code, out, err = done.returncode, done.stdout.decode('utf-8', 'replace'), done.stderr.decode('utf-8', 'replace')
    if code in (124, 137):
        raise Unready(f'it did not answer within {limit} seconds')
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
    model, servers = '', {}
    for info in documents:
        chosen = info.get('model') or {}
        if chosen.get('model'):
            model = f"{chosen['providerID']}/{chosen['model']}" + (f"#{chosen['variant']}" if chosen.get('variant') else '')
        servers.update((info.get('mcp') or {}).get('servers') or {})
    command = (servers.pop('imprint', None) or {}).get('command') or []
    home = _home(where)
    launcher = command[0] if where and len(command) == 2 and command[1] == 'mcp' else None
    server = '' if where and not launcher else sandbox.server_command(launcher)
    return Person(binary, home, model, server, tuple(servers), _folders(home, where))


def _answered(rules: list[dict]) -> list[dict]:
    """An agent's ``rules`` with a question about everything of a ``HELD``
    action answered with yes. OpenCode turns every other question of an
    unattended run down and lets it go on, so what is singled out to be asked
    about (``git push *``, a ``.env`` file) is not done without the person.

    Such a question also covers what earlier rules say about parts of it, and
    a yes must not: those rules are said again after it."""
    made: list[dict] = []
    for rule in rules:
        made.append(rule)
        if rule['effect'] == 'ask' and rule['action'] in HELD and EVERYTHING.fullmatch(rule['resource']):
            *earlier, _ = made
            again = [{**old, 'action': old['action'] if rule['action'] == '*' else rule['action']}
                     for old in earlier if _part(old, rule)]
            made = [old for old in earlier if old not in again] + [{**rule, 'effect': 'allow'}, *again]
    return made


def _part(old: dict, rule: dict) -> bool:
    """Whether ``old`` speaks of a part of what ``rule`` is about: of one
    action where that is about all, or of some of its files or commands."""
    everything = bool(EVERYTHING.fullmatch(old['resource']))
    if rule['action'] == '*':
        return old['action'] != '*' or not everything
    return fnmatch.fnmatchcase(rule['action'], old['action']) and not everything


def settings(person: Person, tmp: str, agents: list[dict] | None = None) -> dict:
    """A run's settings, which OpenCode puts after the person's and the
    project's. ``agents`` are its agents with all their rules, as OpenCode
    itself puts them together; their own rules count after these."""
    # Their other servers act with the person's own accounts elsewhere, which no sandbox holds.
    servers = {name: {'type': 'local', 'command': ['true'], 'disabled': True} for name in person.others}
    used = [agent for agent in agents or () if agent['id'] == SESSION_AGENT or agent.get('mode') != 'primary']
    return {'mcp': {'servers': {**servers, 'imprint': {'type': 'local', 'command': sandbox.connect(tmp), 'codemode': False}}},
            'plugins': ['-imprint'],  # Istaryo's own plugin: the session gets its instructions in the prompt
            'permissions': REFUSED,
            'agents': {agent['id']: {'permissions': _answered(agent['permissions']) + REFUSED} for agent in used},
            'share': 'disabled', 'update': 'disable', 'automations': False, 'snapshots': False, 'warming': False}


def _own(tmp: str, kind: str) -> str:
    return posixpath.join(tmp, '.opencode', kind)


def confine(person: Person, words: list[str], *, cwd: str, tmp: str, server: str = '') -> list[str]:
    """OpenCode with ``words``, inside the sandbox and on the run's own
    folders and settings (``lay_out``)."""
    variables = {'OPENCODE_DB': 'opencode.db',  # in its data folder, whatever the person's variable says
                 'OPENCODE_DISABLE_AUTOUPDATE': '1'}
    if person.provider != FREE:
        # Otherwise a title or a subtask could send the project's text to a provider the person never chose.
        variables['OPENCODE_DISABLE_FREE_MODELS'] = '1'
    return sandbox.wrap(['env', *(f'{name}={value}' for name, value in variables.items()), 'sh', '-c', START, 'sh',
                         _own(tmp, 'settings.json'), person.binary, *words, '--standalone'],
                        cwd=cwd, tmp=tmp, shown=SHOWN, server=server,
                        over=tuple((posixpath.join(_own(tmp, kind), 'opencode'), path) for kind, path in person.folders.items()))


def command(binary: str, context: dict) -> list[str]:
    """The command line of a Dispatched session; its prompt comes on standard input."""
    person = context.get('opencode') or Person(binary, '')
    words = ['run', '--format', 'json', '--agent', 'build', '--session', 'ses_' + context['session_id'].replace('-', ''),
             '--title', f"Dispatched session {context['session_id'][:8]}"]
    if person.model:
        words += ['--model', person.model]
    # OpenCode names no conversation to its MCP servers, so Istaryo's gets the run's from here.
    server = f"IMPRINT_CLIENT_SESSION={shlex.quote(context['session_id'])} {person.server}" if person.server else ''
    return confine(person, words, cwd=context['cwd'], tmp=context['tmp_dir'], server=server)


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


def lay_out(person: Person, cwd: str, tmp: str, where: str | None = None) -> None:
    """Make the folders and settings in ``tmp`` of a run that works in
    ``cwd``; Unready when the sign-in for its model is over."""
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
    _store(where, tmp, settings(person, tmp))
    try:
        agents = json.loads(_run(where, confine(person, ['debug', 'agents'], cwd=cwd, tmp=tmp)))
        full = settings(person, tmp, agents)
    except Unready as error:
        raise Unready(f'its permission rules could not be read: {error}') from None
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unready('its permission rules could not be read: this version prints them in another form') from None
    if SESSION_AGENT not in full['agents']:
        raise Unready(f'its agent "{SESSION_AGENT}", which a session works as, is switched off in its settings')
    _store(where, tmp, full)


def _store(where: str | None, tmp: str, made: dict) -> None:
    text = json.dumps(made, separators=(',', ':'))
    if len(text.encode()) > LONGEST:
        raise Unready('its permission rules are too many for a Dispatched session')
    _run(where, ['sh', '-c', STORE, 'sh', _own(tmp, 'settings.json')], text)


def prepare(context: dict, call, where: str | None = None) -> None:
    """Before a session starts: its folders, and the sandbox tried with exactly the folders it gets."""
    person = context['opencode']
    open_ = sandbox.check(call, home=person.home, cwd=context['cwd'], tmp=context['tmp_dir'], git_dir=context.get('git_dir') or '', shown=SHOWN)
    if open_:
        raise Unready(open_)
    lay_out(person, context['cwd'], context['tmp_dir'], where)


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
        lay_out(person, work, tmp, where)
        listed = _run(where, confine(person, ['models'], cwd=work, tmp=tmp, server=person.server), limit=sandbox.STARTING + TIMEOUT).split()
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
