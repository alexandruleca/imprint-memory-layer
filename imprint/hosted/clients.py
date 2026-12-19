"""The clients Istaryo can host over ACP, and where each runs (ADRs 0278, 0477).

The hosting layer speaks the Agent Client Protocol and knows nothing of a
client but what its entry here says: how its ACP server starts and what
confines it, which models and modes its start form offers and how they are
set, what it asks the person besides permissions, and what stays of a
session so that History can reopen it. Cursor CLI is below; Grok and
OpenCode, which run inside Istaryo's own sandbox, are in :mod:`.inside`; Claude
Code and Codex, through their ACP adapters, in :mod:`.adapters` (ADR 0512).

A session runs where the project lives, by the Dispatcher's rules (ADR
0222): inside the project's WSL distribution on a Windows runtime, natively
on macOS and Linux, never natively on Windows, where no client's sandbox
runs. Its binary is found as the Dispatcher finds it
(``dispatch.<client>.command``, the login shell's PATH, Cursor's own install
folder when another program holds its names there, ADR 0440).
The command line never holds a flag that switches the client's approvals
off (``--force``, ``--yolo``): ``dispatch.runners.check`` refuses it.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from ..dispatch import runners
from . import confine

MODES = ('agent', 'plan', 'ask')
# A model id as a client names one, with Cursor's bracketed parameters ('claude-opus-4-8[effort=high]'); never an option.
_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,99}(\[[A-Za-z0-9=,._ -]{0,200}\])?')
_MODEL_LINE = re.compile(r'^(\S+) - (.+?)\s*$')
MODELS_TTL = 3600.0
_models: dict = {}
_models_lock = threading.Lock()


@dataclass(frozen=True)
class Start:
    """How a session's ACP server starts, and what it is told about it."""
    argv: list[str]
    sandbox: bool                # whether it runs confined
    notice: str                  # what that means, for the person
    reason: str | None = None    # why not, when not confined
    ends: float | None = None    # when the session has to be over: its sign-in ends


@dataclass(frozen=True)
class Asked:
    """What a client asks the person to choose, and how it takes the answer."""
    title: str
    questions: list[dict]        # each: prompt, allowMultiple, options (label, and description where it has one)
    answer: Callable[[list[list[int]]], dict]   # the places of the options chosen for each question → the reply
    skipped: dict                # the reply to Skip
    unanswered: dict             # the reply when the turn or the session ends first


@dataclass(frozen=True)
class HostedClient:
    """One client. What is here is what an ACP client does by the protocol."""
    client: str                  # as the Board names it: "cursor"
    label: str                   # as people read it: "Cursor CLI"
    runner: runners.Runner       # how its binary is found, shared with the Dispatcher
    modes: tuple[str, ...] = MODES
    # Requests of its own that carry nothing to answer; others Istaryo does not know are refused.
    quiet: tuple[str, ...] = ()
    # Whether an "always" it offers ends with the session; Cursor's goes into an allowlist every session reads.
    always_ends: bool = False
    # Whether it only runs inside Istaryo's sandbox, in a folder of its own that has to be put away when it ends.
    confined: bool = False
    # Whether a tool call's raw output says what its content says already, so that only the content is shown.
    raw_repeats: bool = False

    # Whether it asks its questions as ACP's elicitation/create forms, which initialize then says Istaryo shows.
    elicits = False

    @property
    def hosted(self) -> str:
        """Its name on Live and History, which tell it from a terminal session."""
        return f'{self.client}-hosted'

    @property
    def short(self) -> str:
        """Its name in a sentence: "Cursor"."""
        return self.label.removesuffix(' CLI')

    def unsupported(self, distro: str | None) -> str | None:
        """Why it never runs at this place: a folder of this Windows system
        outside WSL."""
        if not distro and sys.platform == 'win32':
            return (f'{self.label} sessions run inside WSL on Windows, where the project\'s folder is: this project\'s '
                    'folder is not in a WSL distribution')
        return None

    def form_notice(self) -> str:
        """What the start form says about its confinement."""
        raise NotImplementedError

    def start(self, found: str, place: dict, *, session_id: str, model: str | None, task: bool, again: str | None) -> Start:
        """How a session of the binary ``found`` starts at ``place``, made
        ready; ``again`` is the client's id of one that goes on. LookupError
        with why it cannot."""
        raise NotImplementedError

    def settle(self, opened: dict, session: str, model: str | None, mode: str, again: bool) -> list[tuple[str, dict]]:
        """The requests that give an opened session its model and mode."""
        if mode == 'agent' or again:
            return []
        return [('session/set_mode', {'sessionId': session, 'modeId': mode})]

    def mode_of(self, update: dict) -> str | None:
        """The mode a session update says it is in now, or None."""
        mode = update.get('currentModeId') if update.get('sessionUpdate') == 'current_mode_update' else None
        return mode if mode in self.modes else None

    def asks(self, method: str, params: dict) -> Asked | None:
        """What a request of its own asks the person to choose."""
        return None

    def new_session(self) -> dict:
        """What ``session/new`` and ``session/load`` carry besides the folder
        and the MCP servers."""
        return {}

    def options(self, offered: list[dict]) -> list[dict]:
        """The choices of a permission request that the person is shown."""
        return offered

    def refused(self, update: dict) -> str | None:
        """The mode a session update says it is in, when that is one Istaryo
        never runs it in: the session is then ended."""
        return None

    def plan(self, method: str, params: dict) -> str:
        """The plan a request of its own shows the person; '' without one."""
        return ''

    def offer(self, distro: str | None) -> dict:
        """``{'models', 'choice', 'reason'}``: what it can work with at this
        place, whether one has to be chosen, and why it cannot start there at
        all. LookupError when only the list is missing."""
        return {'models': models(self, distro), 'choice': False, 'reason': None}

    def put_away(self, place: dict, session_id: str, acp_session: str | None) -> str:
        """Once it has ended: take everything of the person's out of the
        session's own folder. What the folder is then: "kept" with what
        reopening needs, "gone", or still "open" when it could not be removed."""
        return 'gone'

    def forget(self, distro: str | None, session_id: str) -> bool:
        """Remove what is left of the session's own folder: True once it is gone."""
        return True


def _cursor_answer(questions: list[dict], chosen: list[list[int]]) -> dict:
    answers = []
    for question, places in zip(questions, chosen):
        options = [o for o in question.get('options') or [] if isinstance(o, dict) and isinstance(o.get('label'), str)]
        picked = [str(options[place].get('id')) for place in places if place < len(options)]
        if picked:
            answers.append({'questionId': question.get('id'), 'selectedOptionIds': picked})
    return {'outcome': {'outcome': 'answered', 'answers': answers}}


CANCELLED = {'outcome': {'outcome': 'cancelled'}}


class Cursor(HostedClient):
    """Cursor CLI (its hidden ``cursor-agent acp``), inside its own sandbox
    helper where that runs (:mod:`.confine`, ADR 0322)."""

    def argv(self, binary: str, model: str | None) -> list[str]:
        """The checked command line of its ACP server: options before the
        ``acp`` command, which takes the root program's (Cursor's facts)."""
        model_args = ['--model', model] if model else []
        return runners.check([binary, *model_args, 'acp'])

    def form_notice(self) -> str:
        return confine.FORM_NOTICE

    def start(self, found, place, *, session_id, model, task, again) -> Start:
        argv = self.argv(found, model)
        # Checked at each start. A session for a Task needs Istaryo's tools, which do not run inside (ADR 0322).
        held = confine.unconfined(confine.TASK_REASON) if task else confine.check(found, place['cwd'], place['distro'])
        return Start(held.wrap(argv), held.confined, held.notice(), held.reason)

    def asks(self, method: str, params: dict) -> Asked | None:
        if method != 'cursor/ask_question':
            return None
        questions = [q for q in params.get('questions') or [] if isinstance(q, dict) and isinstance(q.get('prompt'), str)]
        return Asked(str(params.get('title') or ''), questions, lambda chosen: _cursor_answer(questions, chosen),
                     {'outcome': {'outcome': 'skipped'}}, CANCELLED)

    def plan(self, method: str, params: dict) -> str:
        # Shown as a reply; refused as a request, Cursor then writes the plan to a file and goes on.
        if method != 'cursor/create_plan':
            return ''
        parts = [f"**Plan: {params.get('name')}**" if params.get('name') else '', params.get('overview'), params.get('plan')]
        return '\n\n'.join(str(part) for part in parts if part)


CURSOR = Cursor('cursor', 'Cursor CLI', runners.CURSOR,
                quiet=('cursor/update_todos', 'cursor/task', 'cursor/generate_image'))


def every() -> dict[str, HostedClient]:
    """Each client by its name, in the start form's order."""
    from . import adapters, inside
    return {client.client: client for client in (CURSOR, inside.GROK, inside.OPENCODE, adapters.CLAUDE, adapters.CODEX)}


def get(client: str) -> HostedClient:
    known = every()
    try:
        return known[client]
    except (KeyError, TypeError):
        raise LookupError(f'Istaryo does not host {client}: it hosts {", ".join(known)}') from None


def check_model(model) -> str | None:
    """The chosen model, or None for the client's default; ValueError for
    anything that is not a model id."""
    if model in (None, ''):
        return None
    if not isinstance(model, str) or not _MODEL.fullmatch(model.strip()):
        raise ValueError('Choose a model from the list, or leave it to the default')
    return model.strip()


def check_mode(mode, client: HostedClient = CURSOR) -> str:
    if mode in (None, ''):
        return 'agent'
    if mode not in client.modes:
        raise ValueError(f'The mode of a {client.label} session is one of {", ".join(client.modes)}')
    return mode


def binary(client: HostedClient, distro: str | None) -> str:
    """The client's binary at the session's place; LookupError when missing."""
    from ..dispatch import clients as dispatch_clients
    try:
        found = dispatch_clients.lookup(client.runner, distro)
    except RuntimeError as error:
        raise LookupError(f'{client.label} could not be looked for{f" in {distro}" if distro else ""}: {error}') from None
    if not found.binary:
        where = f' in {distro}' if distro else ' on this device'
        why = (found.foreign.reason(client.runner) if found.foreign else
               f'install it, put {client.runner.names_text} on PATH or set {client.runner.setting}')
        raise LookupError(f'{client.label} was not found{where}: {why}')
    return found.binary


def parse_models(text: str) -> list[dict]:
    """``cursor-agent models``' list: ``{'id', 'name', 'current'}`` for each."""
    found = []
    for line in (text or '').splitlines():
        match = _MODEL_LINE.match(line.strip())
        if not match or not _MODEL.fullmatch(match[1]):
            continue
        name = match[2]
        current = '(current' in name or '(default' in name
        name = re.sub(r'\s*\((?:current|default)[^)]*\)\s*$', '', name)
        found.append({'id': match[1], 'name': name, 'current': current})
    return found


def remembered(client: HostedClient, distro: str | None, ask: Callable[[], object]):
    """What ``ask`` says of a client's models at a place, kept for an hour."""
    key = (client.client, distro or '')
    with _models_lock:
        cached = _models.get(key)
        if cached and time.monotonic() - cached['at'] < MODELS_TTL:
            return cached['said']
    said = ask()
    with _models_lock:
        _models[key] = {'at': time.monotonic(), 'said': said}
    return said


def models(client: HostedClient, distro: str | None) -> list[dict]:
    """The models the client offers at a place, as its own ``models`` command
    lists them; asked at most hourly. LookupError when it cannot say."""
    def ask() -> list[dict]:
        from ..dispatch import clients as dispatch_clients
        found = binary(client, distro)
        try:
            code, text = dispatch_clients._call([found, 'models'], distro)
        except (OSError, RuntimeError) as error:
            raise LookupError(f'{client.label} did not list its models: {error}') from None
        listed = parse_models(text) if code == 0 else []
        if not listed:
            detail = ' '.join(text.split())[:200]
            raise LookupError(f'{client.label} did not list its models' + (f': {detail}' if detail else ''))
        return listed
    return [dict(m) for m in remembered(client, distro, ask)]


def found_at(distro: str | None) -> list[dict]:
    """The clients the start form offers at a place: those whose binary is
    there, each with its modes, what it says of its confinement (``sandbox``:
    it only runs inside Istaryo's), and why it cannot run there, if it cannot. ``missing`` ones only say why."""
    def look(client: HostedClient) -> dict:
        shown = {'client': client.client, 'label': client.label, 'modes': list(client.modes), 'notice': client.form_notice(),
                 'sandbox': client.confined, 'available': False, 'missing': False, 'reason': client.unsupported(distro)}
        try:
            binary(client, distro)
        except LookupError as error:
            return {**shown, 'missing': True, 'reason': str(error)}
        return {**shown, 'available': not shown['reason']}
    known = list(every().values())
    with ThreadPoolExecutor(len(known)) as pool:
        return list(pool.map(look, known))


# ── Where a project lives ─────────────────────────────────────────────

def _located(path: str) -> tuple[str | None, str]:
    """(WSL distribution, folder as the client there sees it)."""
    from ..dispatch import git
    return git.location(path)


def place(project: str, workspace: str | None) -> dict:
    """Where a project's hosted session runs on this device: ``{'project',
    'path', 'distro', 'cwd'}``, ``path`` as this runtime opens the folder
    and ``cwd`` as the client sees it. The folder is the project's mapping,
    else that of the latest agent session in it, as the Dispatcher finds it
    (ADR 0220); no git repository is needed. LookupError with the reason."""
    from .. import workspace_policy
    from ..dispatch import folders
    path = workspace_policy.project_root(project, workspace) or folders._from_sessions(project)
    if not path:
        raise LookupError(f'No folder is known for {project} on this device: map one with '
                          f'`istaryo workspace map {project} <dir>`')
    return at(path, project)


def at(path: str, project: str) -> dict:
    """A hosted session's place in one folder, as :func:`place` gives it:
    a terminal conversation continues where it ran (``sessions.carry_on``)."""
    if not os.path.isdir(path):
        raise LookupError(f'{path} is not a folder on this device')
    distro, cwd = _located(path)
    return {'project': project, 'path': path, 'distro': distro, 'cwd': cwd}


def unsupported(distro: str | None) -> str | None:
    """Why no client runs at this place, or None."""
    reasons = [client.unsupported(distro) for client in every().values()]
    return reasons[0] if all(reasons) else None


def projects(workspace: str | None, *, limit: int = 60) -> list[dict]:
    """The projects this device knows a folder for, for the start form:
    mapped ones, then those of recent agent sessions, each once, with where
    its session would run. A folder in a WSL distribution that is not
    running is listed without looking into it, which would start it."""
    from .. import agent_activity, workspace_policy
    from ..dispatch import folders
    seen: dict[str, dict] = {}
    try:
        with workspace_policy._db(immediate=False) as conn:
            mapped = list(conn.execute('SELECT project, path FROM project_roots WHERE workspace=? ORDER BY project',
                                       (workspace_policy.workspace_name(workspace),)))
    except Exception:  # noqa: BLE001 - the form lists the recent folders without the mappings
        mapped = []
    recent = [(folders._session_project(d), d) for d in agent_activity.recent_directories(folders.RECENT_FOLDERS)]
    running = None
    for project, path in [*mapped, *recent]:
        if not project or project in seen or len(seen) >= limit:
            continue
        distro, cwd = _located(path)
        if distro:
            if running is None:
                running = set(folders._running_distributions(30.0))
            if distro not in running:
                seen[project] = {'project': project, 'path': path, 'distro': distro, 'cwd': cwd, 'available': True,
                                 'reason': None}
                continue
        if not os.path.isdir(path):
            continue
        reason = unsupported(distro)
        seen[project] = {'project': project, 'path': path, 'distro': distro, 'cwd': cwd, 'available': not reason,
                         'reason': reason}
    return list(seen.values())
