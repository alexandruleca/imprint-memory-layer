"""Claude Code and Codex as hosted sessions, through their ACP adapters (ADR 0512).

Neither client speaks ACP itself. Each is driven through the adapter the
protocol's own organisation maintains, pinned to the version Remote control
02 checked (``docs/evidence/2026-12-19-remote-control-spike.md``) and started
with ``npx`` from the person's Node 22 or later at the session's place:
``@agentclientprotocol/claude-agent-acp`` runs the person's ``claude``
(``CLAUDE_CODE_EXECUTABLE``) and ``@agentclientprotocol/codex-acp`` the
person's ``codex`` (``CODEX_PATH``), found as the Dispatcher finds them, so
their own versions, settings and sign-ins are used.

They run as a terminal session of theirs runs, without Istaryo's sandbox:
Claude Code in its Manual mode, which asks before every edit and command the
person's allow rules leave out, and Codex in its workspace-write sandbox,
which asks before it writes outside the project or uses the network. A mode
or a choice that switches those checks off (``REFUSED_MODES``,
``REFUSED_OPTIONS``) is never set and never offered, and a session that says
it is in one is ended (:mod:`.sessions`).
"""

from __future__ import annotations

import os
import posixpath
import re
import shutil
from pathlib import Path

from ..dispatch import runners
from .clients import Asked, HostedClient, Start

NODE_MAJOR = 22
CLAUDE_ADAPTER = '@agentclientprotocol/claude-agent-acp@0.118.1'
CODEX_ADAPTER = '@agentclientprotocol/codex-acp@2.16.1'
# Modes that let the agent act without the person, by their ACP ids; Istaryo never sets one, and ends a session
# that reports one. Claude Code's ``auto`` and ``acceptEdits`` and Codex's ``agent`` (Auto review) hand the
# decision to the client's own classifier or accept every edit.
REFUSED_MODES = frozenset({'bypassPermissions', 'auto', 'acceptEdits', 'agent-full-access', 'agent'})
# Choices of a permission request that would switch to such a mode: Claude Code's way out of plan mode.
REFUSED_OPTIONS = frozenset({'exit-plan-bypass', 'exit-plan-auto', 'exit-plan-accept-edits'})
NOTICE = ('No sandbox: it runs as in your terminal, with its own checks, and asks you before each edit or command '
          'your {client} settings do not allow')
CODEX_NOTICE = ("In Codex's own sandbox: it writes only in this project, and asks you before it writes elsewhere or "
                'uses the network')
_VERSION = re.compile(r'^v(\d+)\.')
# ``sh -c START sh <folder of node> <VAR=value>... <npx> --yes <adapter>``: npx and the adapter's own
# ``#!/usr/bin/env node`` find that node first.
START = 'PATH="$1:$PATH"; shift; exec env "$@"'


def node(distro: str | None) -> tuple[str, str]:
    """(node, npx) of Node 22 or later at the session's place, as its login
    shell's PATH or a user folder has them; LookupError otherwise. The place
    is POSIX: no client runs natively on Windows (``unsupported``)."""
    from ..dispatch import clients as dispatch_clients
    where = f' in {distro}' if distro else ' on this device'
    if distro:
        from ..dispatch import wsl
        found = wsl.find(distro, 'node', runners.USER_BINS)
    else:
        home = Path.home()
        found = shutil.which('node') or next(
            (str(path) for folder in runners.USER_BINS for path in sorted(home.glob(f'{folder}/node'))
             if os.access(path, os.X_OK)), None)
    if not found:
        raise LookupError(f'Node.js {NODE_MAJOR} or later was not found{where}: its ACP adapter runs on it')
    try:
        code, said = dispatch_clients._call([found, '--version'], distro)
    except (OSError, RuntimeError) as error:
        raise LookupError(f'Node.js{where} did not say its version: {error}') from None
    version = _VERSION.match(said.strip()) if code == 0 else None
    if not version or int(version[1]) < NODE_MAJOR:
        raise LookupError(f'Node.js {NODE_MAJOR} or later is needed{where}, for its ACP adapter: {found} is '
                          f'{said.strip()[:40] or "of no version it says"}')
    return found, posixpath.join(posixpath.dirname(found), 'npx')


def _form_option(option: dict) -> dict | None:
    """``{'label', 'value', 'description'}`` of one choice of a form's enum."""
    if not isinstance(option, dict) or not isinstance(option.get('const'), (str, int, float, bool)):
        return None
    label = option.get('title') if isinstance(option.get('title'), str) and option['title'].strip() else str(option['const'])
    shown = {'label': label, 'value': option['const']}
    if isinstance(option.get('description'), str) and option['description'].strip():
        shown['description'] = option['description']
    return shown


def _choices(field: dict) -> tuple[list[dict], bool] | None:
    """A form field's choices and whether several may be taken, or None for a
    field that is not a choice (free text, a number, a yes or no)."""
    multiple = field.get('type') == 'array'
    spec = field.get('items') if multiple and isinstance(field.get('items'), dict) else field
    listed = spec.get('anyOf') or spec.get('oneOf')
    if isinstance(listed, list):
        options = [shown for shown in map(_form_option, listed) if shown]
    elif isinstance(spec.get('enum'), list):
        names = spec.get('enumNames') if isinstance(spec.get('enumNames'), list) else []
        options = [shown for index, value in enumerate(spec['enum'])
                   if (shown := _form_option({'const': value, 'title': names[index] if index < len(names) else None}))]
    else:
        return None
    return (options, multiple) if options else None


def form_questions(params: dict) -> list[dict] | None:
    """The questions of an ACP ``elicitation/create`` form, as the prompt store
    shows them, each with its ``field``; None when it asks what Istaryo cannot
    show: a URL, or a required field that is not a choice. Optional free-text
    companions (Claude Code's "Other", Codex's note) are left out."""
    schema = params.get('requestedSchema') if isinstance(params.get('requestedSchema'), dict) else {}
    properties = schema.get('properties') if isinstance(schema.get('properties'), dict) else {}
    if params.get('mode', 'form') != 'form' or not properties:
        return None
    required = set(schema.get('required') or []) if isinstance(schema.get('required'), list) else set()
    message = str(params.get('message') or '').strip()
    questions = []
    for name, field in properties.items():
        found = _choices(field) if isinstance(field, dict) else None
        if not found:
            if name in required:
                return None
            continue
        options, multiple = found
        prompt = next((str(field[key]).strip() for key in ('description', 'title')
                       if isinstance(field.get(key), str) and field[key].strip()), '')
        questions.append({'prompt': prompt or message or 'Choose', 'allowMultiple': multiple, 'options': options, 'field': name})
    if len(questions) == 1 and message:
        questions[0]['prompt'] = message
    return questions or None


def form_answer(questions: list[dict], chosen: list[list[int]]) -> dict:
    """The ``accept`` reply carrying the values of the options chosen."""
    content = {}
    for question, places in zip(questions, chosen):
        values = [question['options'][place]['value'] for place in places if place < len(question['options'])]
        if values:
            content[question['field']] = values if question['allowMultiple'] else values[0]
    return {'action': 'accept', 'content': content}


def form(params: dict) -> Asked | None:
    """What an ``elicitation/create`` form asks the person to choose: Skip
    declines it, and a turn or session that ends first cancels it."""
    questions = form_questions(params)
    if not questions:
        return None
    title = str(params.get('message') or '').strip() if len(questions) > 1 else ''
    return Asked(title, questions, lambda chosen: form_answer(questions, chosen), {'action': 'decline'}, {'action': 'cancel'})


class Adapter(HostedClient):
    """A client hosted through an ACP adapter that ``npx`` runs."""
    adapter: str = ''
    executable: str = ''     # the variable that names the person's binary to the adapter
    elicits = True
    own_sandbox = False      # whether it runs in a sandbox of its own, which ``start`` then reports as its confinement

    def offer(self, distro: str | None) -> dict:
        try:
            node(distro)
        except LookupError as error:
            return {'models': [], 'choice': False, 'reason': f'{self.label} cannot start here: {error}'}
        return {'models': [], 'choice': False, 'reason': None}

    def argv(self, found: str, distro: str | None) -> list[str]:
        node_binary, npx = node(distro)
        return runners.check(['sh', '-c', START, 'sh', posixpath.dirname(node_binary), f'{self.executable}={found}',
                              *self.variables(), npx, '--yes', self.adapter])

    def variables(self) -> list[str]:
        return []

    def start(self, found, place, *, session_id, model, task, again) -> Start:
        try:
            argv = self.argv(found, place['distro'])
        except ValueError as error:
            raise LookupError(f'{self.label} cannot start here: {error}') from None
        reason = None if self.own_sandbox else f'{self.label} runs as in your terminal, with its own checks of each action'
        return Start(argv, self.own_sandbox, self.form_notice(), reason)

    def options(self, offered: list[dict]) -> list[dict]:
        return [o for o in offered if o.get('optionId') not in REFUSED_OPTIONS]

    def refused(self, update: dict) -> str | None:
        mode = update.get('currentModeId') if update.get('sessionUpdate') == 'current_mode_update' else None
        if update.get('sessionUpdate') == 'config_option_update':
            mode = next((o.get('currentValue') for o in update.get('configOptions') or []
                         if isinstance(o, dict) and o.get('id') == 'mode'), None)
        return mode if mode in REFUSED_MODES else None


class ClaudeCode(Adapter):
    """Claude Code through ``claude-agent-acp``: Manual mode as Istaryo's
    Agent, Plan as Plan. The session is opened without bypass in its catalog
    (``allowDangerouslySkipPermissions: false``), and its "always" lasts the
    session."""
    adapter = CLAUDE_ADAPTER
    executable = 'CLAUDE_CODE_EXECUTABLE'
    MODE_IDS = {'agent': 'default', 'plan': 'plan'}

    def form_notice(self) -> str:
        return NOTICE.format(client='Claude Code')

    def new_session(self) -> dict:
        return {'_meta': {'claudeCode': {'options': {'allowDangerouslySkipPermissions': False}}}}

    def settle(self, opened, session, model, mode, again):
        asked = [('session/set_config_option', {'sessionId': session, 'configId': 'model', 'value': model})] if model else []
        # Set every time: it opens in auto, or in whatever the person's defaultMode says.
        return asked + [('session/set_mode', {'sessionId': session, 'modeId': self.MODE_IDS[mode]})]

    def mode_of(self, update):
        now = update.get('currentModeId') if update.get('sessionUpdate') == 'current_mode_update' else None
        return next((mode for mode, name in self.MODE_IDS.items() if name == now), None)


class Codex(Adapter):
    """Codex through ``codex-acp``: its workspace-write preset, which asks
    the person (not Codex's own reviewer) for what leaves the sandbox, with
    the default or plan collaboration mode. ``NO_BROWSER`` keeps a sign-in
    from opening a browser."""
    adapter = CODEX_ADAPTER
    executable = 'CODEX_PATH'
    own_sandbox = True
    SANDBOX = 'workspace-write'
    COLLABORATION = {'agent': 'default', 'plan': 'plan'}

    def form_notice(self) -> str:
        return CODEX_NOTICE

    def variables(self) -> list[str]:
        return ['NO_BROWSER=1']

    def settle(self, opened, session, model, mode, again):
        asked = [('session/set_config_option', {'sessionId': session, 'configId': 'model', 'value': model})] if model else []
        return asked + [('session/set_mode', {'sessionId': session, 'modeId': self.SANDBOX}),
                        ('session/set_config_option', {'sessionId': session, 'configId': 'collaboration_mode',
                                                       'value': self.COLLABORATION[mode]})]

    def mode_of(self, update):
        if update.get('sessionUpdate') != 'config_option_update':
            return None
        now = next((o.get('currentValue') for o in update.get('configOptions') or []
                    if isinstance(o, dict) and o.get('id') == 'collaboration_mode'), None)
        return next((mode for mode, name in self.COLLABORATION.items() if name == now), None)


CLAUDE = ClaudeCode('claude-code', 'Claude Code', runners.CLAUDE_CODE, modes=('agent', 'plan'), always_ends=True)
CODEX = Codex('codex', 'Codex', runners.CODEX, modes=('agent', 'plan'), always_ends=True)

