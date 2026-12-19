"""Hosted agent sessions: started by the person from the dashboard, talked to
there, stopped there (ADRs 0278, 0281, 0283, 0477).

Each session is one ACP server process of its client (``cursor-agent acp``),
started in the project's folder, inside the project's WSL distribution on a
Windows runtime, as its client's entry says (:mod:`.clients`): confined by
Cursor's own helper where that runs (ADR 0322), or by Istaryo's sandbox for
Grok and OpenCode (:mod:`.inside`). It is the
leader of a process group of its own, so Stop ends everything it started
(Cursor's worker-server and its language server included). Imprint is its
ACP client: it opens one ACP session in it, sends the person's messages as
prompts, keeps its own redacted record of what streams back
(:mod:`.record`), and answers its permission requests with the person's
choice.

A session belongs to the dashboard server, not to a window (as replies do,
ADR 0145): hiding or reloading the dashboard leaves it running; only Stop,
the client ending by itself, idle close after two hours with no turn, or
the server stopping ends it. A server that ended without stopping its
sessions has them ended at its next start (:func:`sweep`), by the group and
marker each one's record names.

A hosted session has a Live card whose state comes from the stream
(Working, Waiting for you, Idle); when it ends it appears on History, its
record is learned as ``conversation/<first 8 of its id>``, and History can
reopen it with ``session/load`` in a new process (ADR 0283). A message the
person sends while a turn runs waits and goes as the next turn; sent
"now", it cancels the turn (``session/cancel``) and goes as soon as the
agent has stopped. A permission request or a question
(``cursor/ask_question``) waits in the session for the person's answer, its
record in ADR 0249's prompt store, so Live, the panel, Needs you and the
orb's count show it and any of them answers it (ADR 0281); the session takes
the first answer as a hook would, and a stopped turn or session answers
every request still waiting as cancelled, as ACP asks. Only the person
starts one: the dashboard's API does, and no MCP tool does, so an agent
cannot open sessions that have no sandbox. ``agents.hosted_max`` caps how
many run at once on this device.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

from .. import permission_prompts, processes
from . import acp, adapters, clients, inside, task_tree
from .record import Record, clean, load

MARKER = 'IMPRINT_HOSTED_SESSION'   # carried by the session's processes, whatever group they end up in
NO_SANDBOX = 'No sandbox: commands outside your allowlist ask you'   # sessions from before ADR 0322
START_TIMEOUT = 180.0     # initialize and session/new: Cursor took 19 s with two MCP servers started through WSL
MODE_TIMEOUT = 30.0
STOP_GRACE = 3.0
MESSAGE_CHARS = 20_000
QUEUE_MAX = 20
ENDED_KEPT = 20           # ended sessions held in memory; older ones are read from their files
LOG_TAIL = 600
IDLE_SECONDS = 2 * 3600   # no turn for this long: the session is closed (decision 3)
WAITING_SECONDS = 15 * 60  # after a turn ends, Waiting for you this long, then Idle (as Live)
IDLE_CHECK = 30.0         # how often the idle watcher looks
ANSWER_POLL = 0.2         # seconds between looks for the answers its waiting requests got
SIGN_IN_SPARE = 120.0     # seconds before its sign-in ends in which a session is ended
TIDY_CHECK = 3600.0       # how often the folders of ended sessions are looked after
# The prompt record's fields the dashboard reads, as Live shows them (agents_live.PROMPT_FIELDS).
SHOWN = ('id', 'tool', 'kind', 'description', 'preview', 'questions', 'suggestions', 'created_at', 'expires_at',
         'client', 'terminal_allow', 'hosted', 'project', 'allowlist', 'always', 'options', 'session', 'cwd')

_sessions: dict[str, 'Session'] = {}
_lock = threading.Lock()
_idle_started = False


class Full(RuntimeError):
    """As many hosted sessions run as ``agents.hosted_max`` allows."""


def _data() -> Path:
    from .. import config
    return config.get_data_dir()


def folder() -> Path:
    return _data() / 'hosted'


def limit() -> int:
    """``agents.hosted_max``; a value out of its bounds reads as its default."""
    from ..config_schema import SETTINGS_BY_KEY, resolve
    try:
        return int(resolve('agents.hosted_max')[0])
    except (TypeError, ValueError):
        return int(SETTINGS_BY_KEY['agents.hosted_max'].default)


def _message(text) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ValueError('Write a message first')
    if len(text) > MESSAGE_CHARS:
        raise ValueError(f'A message is at most {MESSAGE_CHARS} characters')
    return text.strip()


def _env(workspace: str, run_id: str) -> dict:
    """The dashboard's environment without what marks a client's or a
    Dispatched session, with the workspace the session's Imprint server
    serves (ADR 0264) and the session's own marker."""
    from ..dispatch.dispatched import _DROPPED_ENV
    env = {key: value for key, value in os.environ.items()
           if key not in _DROPPED_ENV and key != 'IMPRINT_DISPATCH_RUN' and not key.startswith('IMPRINT_WSL_')}
    env['IMPRINT_WORKSPACE'] = workspace
    env[MARKER] = run_id
    return env


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(f'.{path.name}.{secrets.token_hex(4)}')
    staged.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(staged, path)


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class Session:
    """One hosted session: its process, its ACP connection, its record, the
    messages waiting for the turn to end and the requests waiting for the person."""

    def __init__(self, client: clients.HostedClient, project: str, workspace: str, model: str | None, mode: str,
                 *, task: dict | None = None, session_id: str | None = None, load_id: str | None = None,
                 started_at: float | None = None, title: str | None = None, directory: str | None = None,
                 carried_from: str | None = None):
        self.id = session_id or uuid.uuid4().hex[:12]
        self.client, self.project, self.workspace, self.model, self.mode = client, project, workspace, model, mode
        self.task = task                # {'id', 'title'}: started from this Task to work on it (ADR 0297)
        # A terminal conversation it continues (``carry_on``): the folder it ran in, which the client
        # finds it by, and the agent session it was; the project's own folder otherwise.
        self.directory, self.carried_from = directory, carried_from
        # Called once, holding the lock, when the ACP session has opened and just
        # before the first message goes out: never when the start fails first.
        self.before_first: Callable[[], None] | None = None
        self.run_id = f'hosted-{self.id}'
        self.start_remote = False
        self.state = 'starting'         # starting, ready, stopping, ended
        self.turn = False               # a prompt is out
        self.turn_at: float | None = None
        self.active_at = time.time()    # last turn start or end: idle close and Live Idle use it
        self.queue: list[dict] = []
        self.prompts: dict[str, dict] = {}   # prompt record id → its record and the agent's request
        self._watching = False               # a thread looks for their answers
        self.title = title
        self.started_at = started_at if started_at is not None else time.time()
        self.ended_at: float | None = None
        self.outcome: str | None = None
        self.detail: str | None = None
        self.place: dict = {}
        self.proc: subprocess.Popen | None = None
        self.started: clients.Start | None = None   # how it runs: set by launch
        # Its own folder (ADR 0477): "open" while it may hold copies of the person's settings and sign-ins, "kept"
        # with what reopening needs, "gone". None for a client without one.
        self.own_folder: str | None = None
        self.tree: dict | None = None
        self.previous_tree: dict | None = None
        self.identity: str | None = None
        self.conn: acp.Connection | None = None
        self._launching = True          # its process may still be started: an end that comes meanwhile waits for that
        self._end_as: tuple | None = None   # how such an end wants it
        self._ending = False            # one end only, whoever asks for it
        self._putting_away = threading.Lock()
        # Keep Cursor's id across a reopen that fails before session/load returns (ADR 0283).
        self.acp_session: str | None = load_id
        self.load_id = load_id          # the client's ACP session id to reopen with session/load
        self._loading = False           # True while session/load runs: drop its replayed content
        path = folder() / f'{self.id}.jsonl'
        self.record = Record.reopened(path) if load_id and path.is_file() else Record(path)
        self.record.raw_repeats = client.raw_repeats
        self._lock = threading.RLock()
        self._learned = False
        # Set once its end is recorded: the notice, History's rows and its learning.
        # The state says ended before then, so a stop waits on this (stop_all).
        self.finished = threading.Event()

    # ── Starting ──────────────────────────────────────────────────────

    def launch(self) -> None:
        """Start the client's ACP server; LookupError or ValueError with why
        it cannot. A session that was stopped meanwhile has ended on return."""
        self._launch()
        with self._lock:
            self._launching = False
            asked = self._end_as
        if asked:
            self.end(*asked)

    def _launch(self) -> None:
        place = clients.at(self.directory, self.project) if self.directory else clients.place(self.project, self.workspace)
        distro = place['distro']
        reason = self.client.unsupported(distro)
        if reason:
            raise LookupError(reason)
        found = clients.binary(self.client, distro)
        if self.task and self.client.confined:
            place, self.tree = task_tree.open_tree(place, self.task, self.workspace, self.id, self.previous_tree)
            if self.queue:
                self.queue[0]['text'] += (
                    f"\n\nAfter claiming, work in this linked worktree on {self.tree['branch']}. "
                    "Commit there, checkpoint the branch and commit, and move the Task to Review when verified. "
                    "Istaryo manages this checkout. Leave it in place when you finish.")
        self.place = place
        if self.client.confined:   # recorded first: whatever ends this, the folder is found and put away
            self.own_folder = 'open'
            _write(folder() / f'{self.id}.json', self.meta())
        if self._end_as:
            return
        self.started = self.client.start(found, place, session_id=self.id, model=self.model, task=bool(self.task), again=self.load_id)
        if self._end_as:
            return
        argv = self.started.argv
        env = _env(self.workspace, self.run_id)
        from ..dispatch import dispatched, keeper, wsl
        if distro:
            argv = wsl.launch(distro, place['cwd'], argv, self.run_id)   # its group inside the distribution
            env = wsl.launch_env(env, carry=(MARKER,))
        else:
            argv = keeper.command(argv)   # ends what it leaves running (ADR 0501)
        folder().mkdir(parents=True, exist_ok=True)
        with open(folder() / f'{self.id}.log', 'wb') as log:
            self.proc = subprocess.Popen(argv, cwd=None if distro else place['path'], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=log, env=env, **dispatched._group())
        self.identity = processes.started(self.proc.pid)
        self.conn = acp.Connection(self.proc.stdin, self.proc.stdout, on_notification=self._update,
                                   on_request=self._asked)
        self.conn.start()
        self._save()
        threading.Thread(target=self._watch, name=f'hosted-{self.id}-watch', daemon=True).start()

    def boot(self) -> None:
        """Open the ACP session (new, or ``session/load`` when reopening), set
        its mode, then send the first waiting message."""
        try:
            capabilities = {'fs': {'readTextFile': False, 'writeTextFile': False}, 'terminal': False}
            if self.client.elicits:   # without it Claude Code has no AskUserQuestion at all (Remote control 02)
                capabilities['elicitation'] = {'form': {}}
            self.conn.request('initialize', {
                'protocolVersion': acp.PROTOCOL_VERSION, 'clientCapabilities': capabilities,
                'clientInfo': {'name': 'imprint', 'title': 'Istaryo', 'version': acp.CLIENT_VERSION}}, timeout=START_TIMEOUT)
            if self.load_id:
                # Cursor replays its store as session/update while load runs; Imprint
                # already has the conversation, so _update drops that content (ADR 0283).
                self._loading = True
                try:
                    opened = self.conn.request('session/load', {
                        'sessionId': self.load_id, 'cwd': self.place['cwd'], 'mcpServers': [], **self.client.new_session()},
                        timeout=START_TIMEOUT)
                finally:
                    self._loading = False
            else:
                opened = self.conn.request('session/new', {'cwd': self.place['cwd'], 'mcpServers': [],
                                                           **self.client.new_session()}, timeout=START_TIMEOUT)
            opened = opened if isinstance(opened, dict) else {}
            # ACP asks no id of an answer to session/load, and Grok and OpenCode give none.
            acp_session = opened.get('sessionId') or self.load_id
            if not isinstance(acp_session, str):
                raise acp.AcpError('it opened no session')
            self.acp_session = acp_session
            for method, params in self.client.settle(opened, acp_session, self.model, self.mode, bool(self.load_id)):
                self.conn.request(method, params, timeout=MODE_TIMEOUT)
        except Exception as error:  # noqa: BLE001 - whatever it was, the session did not start
            self._loading = False
            if self.state == 'starting':
                why = 'it took too long' if isinstance(error, TimeoutError) else str(error) or type(error).__name__
                action = 'reopen' if self.load_id else 'start'
                self.end('failed', f'{self.client.label} did not {action}: {why}{self._log_tail()}')
            return
        self._save()
        with self._lock:
            if self.state != 'starting':
                return
            self.state = 'ready'
            self.active_at = time.time()
            ready, self.before_first = self.before_first, None
            if ready:
                try:
                    ready()
                except Exception as error:  # noqa: BLE001 - the session has started; it goes on
                    print(f'[imprint] hosted session {self.id}: {error}', file=sys.stderr, flush=True)
            self._next()

    # ── Turns ─────────────────────────────────────────────────────────

    def _next(self) -> None:
        """Send the first waiting message, unless a turn runs (held: the lock)."""
        if self.turn or self.state != 'ready' or not self.queue:
            return
        message = self.queue.pop(0)
        self.record.prompt(message['text'])
        self.turn, self.turn_at, self.active_at = True, time.time(), time.time()
        future = self.conn.call('session/prompt', {'sessionId': self.acp_session,
                                                   'prompt': [{'type': 'text', 'text': message['text']}]})
        future.add_done_callback(self._turn_ended)

    def _turn_ended(self, future) -> None:
        closed = False
        try:
            result = future.result()
            status = result.get('stopReason') if isinstance(result, dict) else None
            failed = status not in ('end_turn', 'cancelled', None)
        except acp.Closed:
            status, failed, closed = None, True, True
        except acp.AcpError as error:
            status, failed = str(error) or 'error', True
        with self._lock:
            self.turn, self.turn_at, self.active_at = False, None, time.time()
            self._unanswered('the turn ended')
            if closed or self.state != 'ready':
                return  # the session is ending: its end says why
            self.record.turn(status, error=failed)
            self._save()
            self._next()

    def send(self, text, *, now: bool = False, remote_device: str | None = None) -> dict:
        """The person's message: sent at once when no turn runs, else kept for
        the turn's end; ``now`` cancels the running turn and sends it next."""
        text = _message(text)
        if remote_device:
            text = f'From {remote_device}: {text}'
        with self._lock:
            if self.state in ('stopping', 'ended'):
                raise LookupError('This session has ended: start a new one')
            if len(self.queue) >= QUEUE_MAX:
                raise ValueError(f'{QUEUE_MAX} messages are waiting already: wait for the turn to end, or stop it')
            message = {'id': secrets.token_hex(6), 'text': text, 'sent_at': time.time()}
            if now:
                self.queue.insert(0, message)
                if self.turn:
                    self._cancel()
            else:
                self.queue.append(message)
            self._next()
            return {**message, 'text': clean(text, MESSAGE_CHARS), 'state': 'waiting' if message in self.queue else 'sent'}

    def _cancel(self) -> None:
        """Ask the agent to stop the running turn (held: the lock), and answer
        the requests it waits on as cancelled, as ACP asks; its prompt then
        ends ``cancelled``, which sends the next message."""
        if self.acp_session and self.conn:
            try:
                self.conn.notify('session/cancel', {'sessionId': self.acp_session})
            except acp.AcpError:
                pass
        self._unanswered('you stopped the turn')

    def cancel(self) -> None:
        with self._lock:
            if self.turn:
                self._cancel()

    # ── What the agent asks ───────────────────────────────────────────

    def _asked(self, request_id, method: str, params: dict) -> None:
        """A request from the agent, on the reader thread."""
        if method == 'session/request_permission':
            self._permission(request_id, params)
            return
        if method == 'elicitation/create' and self.client.elicits:
            if asked := adapters.form(params):
                self._question(request_id, params, asked)
            else:   # ACP's answer to a form the client cannot show: the agent goes on without it
                self.conn.respond(request_id, error=(acp.INVALID_PARAMS, 'Istaryo shows only questions with choices'))
            return
        if plan := self.client.plan(method, params):
            self.record.plan(plan)
        if asked := self.client.asks(method, params):
            self._question(request_id, params, asked)
        elif method in self.client.quiet:
            self.conn.respond(request_id, {})
        else:
            self.conn.respond(request_id, error=(acp.METHOD_NOT_FOUND, f'{method} is not implemented by Istaryo'))

    def _where(self) -> dict:
        return {'session': self.id, 'client': self.client.client, 'project': self.project, 'cwd': self.place.get('cwd')}

    def _permission(self, request_id, params: dict) -> None:
        """``session/request_permission``: its record in the prompt store,
        with the client's own choices, Allow always among them (ADR 0281)."""
        call = params.get('toolCall') if isinstance(params.get('toolCall'), dict) else {}
        options = self.client.options(
            [o for o in params.get('options') or [] if isinstance(o, dict) and isinstance(o.get('optionId'), str)])
        record = permission_prompts.hosted_permission(self._where(), call, options, ends=self.client.always_ends)
        self._hold({'record': record, 'request': request_id, 'call': call.get('toolCallId'),
                    'title': str(call.get('title') or 'A tool call'), 'options': options, 'unanswered': clients.CANCELLED})

    def _question(self, request_id, params: dict, asked: clients.Asked) -> None:
        """A question of the client's own: single or multiple choice, in the
        prompt store; the answer goes back as the client takes it."""
        if not asked.questions:  # nothing Istaryo could show
            self.conn.respond(request_id, asked.skipped)
            return
        record = permission_prompts.hosted_question(self._where(), {'title': asked.title, 'questions': asked.questions})
        self._hold({'record': record, 'request': request_id, 'call': params.get('toolCallId'),
                    'title': asked.title or asked.questions[0]['prompt'], 'asked': asked, 'unanswered': asked.unanswered})

    def _hold(self, prompt: dict) -> None:
        """Keep a request for the person: its record where every reader finds
        it, and a thread that takes its answer."""
        record = prompt['record']
        with self._lock:
            if self.state in ('stopping', 'ended'):
                self.conn.respond(prompt['request'], prompt['unanswered'])
                return
            try:
                permission_prompts.hold(_data(), record)
            except OSError as error:  # nowhere to show it: the agent goes on without it
                self.conn.respond(prompt['request'], prompt['unanswered'])
                self.record.notice(f'A request could not be shown, so it was cancelled: {error}', error=True)
                return
            self.prompts[record['id']] = prompt
            if not self._watching:
                self._watching = True
                threading.Thread(target=self._watch_answers, name=f'hosted-{self.id}-answers', daemon=True).start()

    def _watch_answers(self) -> None:
        """Take the answers the dashboard writes for this session's requests,
        the first for each, as a hook would; ends when none waits."""
        data = _data()
        while True:
            with self._lock:
                if not self.prompts or self.state == 'ended':
                    self._watching = False
                    return
                for prompt in list(self.prompts.values()):
                    path = permission_prompts.folder(data) / f"{prompt['record']['id']}.json"
                    kept = permission_prompts.take(path, prompt['record'])
                    if kept is not None:
                        del self.prompts[prompt['record']['id']]
                        # Off the dashboard first, leaving word for a later answer that this one won.
                        try:
                            permission_prompts.release(data, prompt['record'], answered=True, answer=kept)
                        except OSError:  # the next start removes what is left; the agent still gets its answer
                            pass
                        self._answered(prompt, kept)
            time.sleep(ANSWER_POLL)

    def _answered(self, prompt: dict, kept: dict) -> None:
        """Give the agent the person's answer and record it (held: the lock)."""
        record = prompt['record']
        source = f" from {kept['remote_device']}" if kept.get('remote_device') else ''
        if record['kind'] == 'question':
            asked = prompt['asked']
            if kept['decision'] == 'skip':
                result, said, decision = asked.skipped, 'You skipped its questions', 'skipped'
            else:
                chosen = [given['options'] for given in kept['answers']]
                labels = [', '.join(question['options'][place]['label'] for place in places)
                          for question, places in zip(record['questions'], chosen) if places]
                result, said, decision = asked.answer(chosen), f"You answered: {'; '.join(labels)}", 'answered'
            # Recorded first: the agent's next update may follow its answer at once.
            self.record.decided(prompt['call'], prompt['title'], said + source, True, decision=decision)
            self.conn.respond(prompt['request'], result)
            return
        # As the buttons choose it: to reject once comes before to reject always.
        option = next(o for kind in permission_prompts.CURSOR_CHOICES[kept['decision']] for o in prompt['options'] if o.get('kind') == kind)
        if kept['decision'] == 'allow_always' and record.get('allowlist'):
            said = f"You chose Always allow {', '.join(record['allowlist'])}, added to Cursor's allowlist"
        elif kept['decision'] == 'allow_always':
            said = f"You chose {record['always'] or 'Always allow'}"
        else:
            said = f"You chose {option.get('name') or option['optionId']}"
        self.record.decided(prompt['call'], prompt['title'], said + source, kept['decision'] != 'deny')
        self.conn.respond(prompt['request'], {'outcome': {'outcome': 'selected', 'optionId': option['optionId']}})

    def _unanswered(self, why: str) -> None:
        """Answer every waiting request as cancelled and take it off the
        dashboard (held: the lock)."""
        data = _data()
        for prompt in list(self.prompts.values()):
            if self.conn:
                self.conn.respond(prompt['request'], prompt['unanswered'])
            self.record.decided(prompt['call'], prompt['title'], f'Not answered: {why}', None)
            permission_prompts.release(data, prompt['record'])
        self.prompts.clear()

    # ── What the agent says ───────────────────────────────────────────

    def _update(self, method: str, params: dict) -> None:
        if method != 'session/update':
            return
        update = params.get('update') if isinstance(params.get('update'), dict) else {}
        kind = update.get('sessionUpdate')
        # A client may open in such a mode (Claude Code's adapter opens in auto); ``settle`` sets one that asks
        # before the first message goes, so only a switch after that counts.
        if self.state == 'ready' and (refused := self.client.refused(update)):
            # Off the reader thread: ending waits for the process, whose output this thread reads.
            threading.Thread(target=self.end, name=f'hosted-{self.id}-refused', daemon=True, args=(
                'failed', f'{self.client.label} switched to its {refused} mode, which acts without asking you: '
                          'Istaryo never runs a session in it, so it stopped this one')).start()
            return
        if mode := self.client.mode_of(update):
            self.mode = mode
        # Title and mode still apply during session/load; content is already in our record.
        if self._loading and kind != 'session_info_update':
            return
        if kind == 'agent_message_chunk':
            content = update.get('content') if isinstance(update.get('content'), dict) else {}
            if content.get('type') == 'text':
                self.record.reply(content.get('text'))
        elif kind == 'tool_call':
            self.record.tool(update)
        elif kind == 'tool_call_update':
            self.record.tool_update(update)
        elif kind == 'session_info_update' and isinstance(update.get('title'), str):
            self.title = clean(update['title'], 200)
        # Thinking (agent_thought_chunk) is left out, as on every conversation panel (ADR 0244).

    # ── Ending ────────────────────────────────────────────────────────

    def stop(self, why: str = 'You stopped this session.') -> None:
        with self._lock:
            if self.state in ('stopping', 'ended'):
                return
            self.state = 'stopping'
            self._unanswered('the session was stopped')
        self.end('stopped', why)

    def end(self, outcome: str, detail: str | None = None) -> None:
        """End its process group and record how it ended; learn its
        conversation. The first call does it, and while its process may still
        be started ``launch`` does, with what the first one said."""
        with self._lock:
            if self._ending:
                return
            self.state = 'stopping'
            self._unanswered('the session ended')
            if self._launching:
                self._end_as = self._end_as or (outcome, detail)
                return
            self._ending = True
        self._kill()
        self._put_away()
        if kept := self._close_tree():
            detail = f'{detail} {kept}' if detail else kept
        with self._lock:
            self.state, self.turn, self.ended_at = 'ended', False, time.time()
            self.outcome, self.detail = outcome, detail
            dropped = len(self.queue)
            self.queue.clear()
        try:
            note = detail or 'The session ended.'
            if dropped:
                note += f" {dropped} waiting message{'s were' if dropped > 1 else ' was'} not sent."
            self.record.notice(note, error=outcome in ('failed', 'exited'))
            self.record.close()
            self._save()
            self._ledger(ended=False)   # ensure History has a row before marking it ended
            self._ledger(ended=True)
            self._learn()
        finally:
            self.finished.set()

    def _close_tree(self) -> str | None:
        if self.tree and self.proc and self.proc.poll() is None:
            return f"Kept {self.tree['path']} because its process is still running."
        return task_tree.close(self.tree)

    def _put_away(self) -> None:
        """Its own folder, once nothing of it runs: only what reopening needs.
        One that could not be put away stays "open", and ``tidy`` tries again."""
        with self._putting_away:
            if self.own_folder == 'open':
                try:
                    self.own_folder = self.client.put_away(self.place, self.id, self.acp_session)
                except Exception as error:  # noqa: BLE001 - its end is recorded either way
                    print(f'[imprint] the folder of hosted session {self.id} was not put away: {error}', file=sys.stderr, flush=True)

    def _kill(self) -> None:
        if self.proc is None:
            return
        from ..dispatch import dispatched
        try:
            dispatched.kill(self.proc.pid, self.proc, STOP_GRACE, distro=self.place.get('distro'), run_id=self.run_id,
                            variable=MARKER)
        except Exception as error:  # noqa: BLE001 - its end is recorded either way
            print(f'[imprint] hosted session {self.id} was not ended cleanly: {error}', file=sys.stderr, flush=True)
        for stream in (self.proc.stdin, self.proc.stdout):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass

    def _watch(self) -> None:
        """Its process ending by itself ends the session."""
        code = self.proc.wait()
        if self.state in ('stopping', 'ended'):
            return
        self.end('exited', f'{self.client.label} ended by itself (exit code {code}).{self._log_tail()}')

    def _log_tail(self) -> str:
        try:
            with open(folder() / f'{self.id}.log', 'rb') as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - LOG_TAIL))
                tail = handle.read().decode('utf-8', 'replace').strip()
        except OSError:
            return ''
        return f' It said: {clean(tail, LOG_TAIL)}' if tail else ''

    # ── What the dashboard reads ──────────────────────────────────────

    def _save(self) -> None:
        try:
            _write(folder() / f'{self.id}.json', self.meta())
        except OSError:
            pass
        if self.state not in ('stopping', 'ended'):
            self._ledger(ended=False)

    def _ledger(self, *, ended: bool) -> None:
        """Keep History's row for this hosted session (ADR 0283)."""
        from .. import agent_activity
        try:
            if ended:
                agent_activity.end_hosted(self.id, ended_at=self.ended_at)
                return
            bridge = agent_activity.bridge_of(self.run_id) or {}
            agent_activity.upsert_hosted(
                self.id, client=self.client.hosted, pid=self.proc.pid if self.proc else 0, directory=self.place.get('path'),
                workspace=self.workspace, model=self.model, started_at=self.started_at, run_id=self.run_id,
                start_remote=self.start_remote,
                agent_name=bridge.get('agent_name'), board_session=bridge.get('board_session') or f'hosted:{self.id}')
        except Exception:  # noqa: BLE001 - History can miss one refresh; the files still hold it
            pass

    def _learn(self) -> None:
        if self._learned:
            return
        self._learned = True
        from . import learn
        try:
            learn.index(self.id, self.project, folder() / f'{self.id}.jsonl', workspace=self.workspace)
        except Exception as error:  # noqa: BLE001
            print(f'[imprint] hosted session {self.id} was not learned: {error}', file=sys.stderr, flush=True)

    def meta(self) -> dict:
        return {'id': self.id, 'client': self.client.client, 'project': self.project, 'workspace': self.workspace,
                'path': self.place.get('path'), 'distro': self.place.get('distro'), 'cwd': self.place.get('cwd'),
                'model': self.model, 'mode': self.mode, 'title': self.title, 'task': self.task,
                'acp_session': self.acp_session or self.load_id, 'own_folder': self.own_folder, 'task_tree': self.tree,
                'directory': self.directory, 'carried_from': self.carried_from, 'run_id': self.run_id, 'pid': self.proc.pid if self.proc else None, 'pid_started': self.identity,
                'started_at': self.started_at, 'ended_at': self.ended_at, 'outcome': self.outcome, 'detail': self.detail,
                'active_at': self.active_at, 'hosted': True, **self._sandbox()}

    def _sandbox(self) -> dict:
        """Whether it runs confined, and the notice that says so (ADR 0322)."""
        if self.started is None:
            return {'sandbox': False, 'notice': NO_SANDBOX, 'sandbox_reason': None}
        return {'sandbox': self.started.sandbox, 'notice': self.started.notice, 'sandbox_reason': self.started.reason}

    def _stream_state(self, now: float | None = None) -> str:
        """Working / Waiting for you / Idle from the stream (ADR 0283)."""
        now = now if now is not None else time.time()
        if self.state == 'starting':
            return 'starting'
        if self.state in ('stopping', 'ended'):
            return self.state
        if self.turn or self.prompts:
            return 'working' if self.turn else 'waiting'
        quiet = now - (self.active_at or self.started_at)
        if quiet >= WAITING_SECONDS:
            return 'idle'
        return 'waiting'

    def view(self) -> dict:
        with self._lock:
            state = self._stream_state()
            return {
                'id': self.id, 'client': self.client.hosted, 'label': f'{self.client.label} (hosted)', 'project': self.project,
                'workspace': self.workspace, 'folder': self.place.get('cwd'), 'distro': self.place.get('distro'),
                'model': self.model, 'mode': self.mode, 'title': self.title, 'task': self.task, 'state': state,
                'turn_at': self.turn_at,
                'started_at': self.started_at, 'ended_at': self.ended_at, 'outcome': self.outcome, 'detail': self.detail,
                'last_at': self.record.last_at(), 'active_at': self.active_at, **self._sandbox(),
                'hosted': True, 'reopenable': reopenable(self.meta()),
                'queue': [{'id': m['id'], 'text': clean(m['text'], MESSAGE_CHARS), 'sent_at': m['sent_at']} for m in self.queue],
                # As Live and Needs you show them, answered through /api/agents/prompts (ADR 0281).
                'prompts': [{key: p['record'].get(key) for key in SHOWN}
                            for p in sorted(self.prompts.values(), key=lambda p: p['record']['created_at'])],
            }

    def live_card(self, now: float | None = None) -> dict:
        """A Live agent card for this session (ADR 0283): stream state, Board
        name and held Task when its MCP bridge named itself."""
        from .. import agent_activity, agents_live
        now = now if now is not None else time.time()
        with self._lock:
            state = self._stream_state(now)
            since = self.turn_at or self.active_at or self.started_at
            title = self.title
        if state == 'starting':
            status, doing = 'working', {'kind': 'thinking', 'label': 'Starting', 'detail': '', 'since': since, 'long': False}
        elif state == 'working':
            status, doing = 'working', {'kind': 'thinking', 'label': 'Working', 'detail': '', 'since': since, 'long': False}
        elif state == 'waiting':
            status, doing = 'waiting', {'kind': 'waiting', 'label': 'Waiting for you', 'detail': '', 'since': since, 'long': False}
        else:
            status, doing = 'idle', {'kind': 'idle', 'label': 'Idle', 'detail': '', 'since': since, 'long': False}
        bridge = agent_activity.bridge_of(self.run_id) or {}
        board = bridge.get('board_session') or f'hosted:{self.id}'
        name = bridge.get('agent_name')
        boards = agents_live._boards({self.workspace})
        held = {t['holder'].get('session'): t for tasks_ in boards.values() for t in tasks_}
        return {
            'id': self.id, 'board_session': board, 'name': name, 'client': self.client.hosted, 'client_version': None,
            'model': self.model, 'directory': self.place.get('path'), 'project': self.project,
            'workspace': self.workspace, 'pid': self.proc.pid if self.proc else 0,
            'started_at': self.started_at, 'last_seen': self.active_at or self.started_at,
            'state': status, 'activity': doing, 'question': None, 'since': None,
            'task': agents_live._task(held.get(board), None), 'dispatched': None, 'actions': [],
            'tokens': None, 'transcript': True, 'last_call_at': None, 'messages': [], 'prompts': [],
            'hosted': True, 'title': title,
        }

    def idle_due(self, now: float | None = None) -> bool:
        """Whether it has had no turn for :data:`IDLE_SECONDS`."""
        now = now if now is not None else time.time()
        with self._lock:
            if self.state in ('stopping', 'ended') or self.turn:
                return False
            return now - (self.active_at or self.started_at) >= IDLE_SECONDS

    def signed_out(self, now: float | None = None) -> bool:
        """Whether its sign-in is about to end, and with it the session: one
        that Grok renewed in here would be lost to the person (ADR 0463), and
        OpenCode has none of what renews it."""
        now = now if now is not None else time.time()
        ends = self.started.ends if self.started else None
        return self.state not in ('stopping', 'ended') and ends is not None and now >= ends - SIGN_IN_SPARE


def reopenable(meta: dict) -> bool:
    """Whether a session's record still has what reopening it needs."""
    return isinstance(meta.get('acp_session'), str) and bool(meta['acp_session']) and meta.get('own_folder') in (None, 'kept')


# ── The sessions of this server ───────────────────────────────────────

def running() -> list[Session]:
    with _lock:
        return [s for s in _sessions.values() if s.state != 'ended']


def busy() -> bool:
    """Whether a hosted session runs: the server stays up for it (ADR 0278)."""
    return bool(running())


def cards(now: float | None = None) -> list[dict]:
    """Live cards for every running hosted session (ADR 0283)."""
    _ensure_idle_watcher()
    return [s.live_card(now) for s in running()]


def _ensure_idle_watcher() -> None:
    global _idle_started
    with _lock:
        if _idle_started:
            return
        _idle_started = True
    threading.Thread(target=_idle_loop, name='hosted-idle', daemon=True).start()


def _idle_loop() -> None:
    tidied = time.monotonic()
    while True:
        time.sleep(IDLE_CHECK)
        try:
            for session in running():
                if session.idle_due():
                    session.end('idle', 'Closed after 2 hours with no turn.')
                elif session.signed_out():
                    session.end('signed_out', f"Closed because {session.client.label}'s sign-in ends now, and it cannot be renewed "
                                f'in here. Open {session.client.label} once and send a message, then reopen this session.')
            if time.monotonic() - tidied >= TIDY_CHECK:
                tidied = time.monotonic()
                tidy()
        except Exception as error:  # noqa: BLE001 - the next pass tries again
            print(f'[imprint] hosted idle watcher: {error}', file=sys.stderr, flush=True)


def start(project: str, text: str, *, model=None, mode=None, client: str = 'cursor', workspace: str | None = None,
          task: dict | None = None, before_first: Callable[[], None] | None = None, remote_control: bool = False) -> dict:
    """Start a hosted session in ``project`` with ``text`` as its first
    message; Full when ``agents.hosted_max`` run already, LookupError or
    ValueError with why it cannot start. ``task`` names the Task it was
    started to work on (:mod:`.from_task`); ``before_first`` is called
    once the session has opened, just before ``text`` is sent, and not at
    all when it fails or is stopped before."""
    hosted = clients.get(client)
    if not isinstance(project, str) or not project.strip():
        raise ValueError('Choose a project')
    text = _message(text)
    model, mode = clients.check_model(model), clients.check_mode(mode, hosted)
    if workspace is None:
        from .. import config
        workspace = config.get_active_workspace()
    session = Session(hosted, project.strip(), workspace, model, mode, task=task)
    session.start_remote = remote_control
    session.before_first = before_first
    _take_slot(session)
    _ensure_idle_watcher()
    # Waiting before its process starts: a client that exits at once is ended by
    # the watch thread, maybe before launch returns, and that end must count the
    # first message as not sent.
    session.queue.append({'id': secrets.token_hex(6), 'text': text, 'sent_at': time.time()})
    try:
        session.launch()
    except BaseException:
        with _lock:
            _sessions.pop(session.id, None)
        session._kill()
        session._close_tree()
        if session.own_folder:   # it never was a session: its record and its folder go
            record = folder() / f'{session.id}.json'
            if session.client.forget(session.place.get('distro'), session.id):
                record.unlink(missing_ok=True)
            else:   # what it copied of the person's is still there: ``tidy`` finds it by this
                _write(record, {**session.meta(), 'acp_session': None, 'ended_at': time.time(), 'outcome': 'failed'})
        session.finished.set()
        raise
    if session.state == 'starting':
        threading.Thread(target=session.boot, name=f'hosted-{session.id}-boot', daemon=True).start()
    return session.view()


def _take_slot(session: Session) -> None:
    """Count a new session among this server's while it starts; Full at the
    cap, ValueError when the conversation it loads runs here already."""
    with _lock:
        if session.load_id and any(s.load_id == session.load_id and s.client is session.client and s.state != 'ended'
                                   for s in _sessions.values()):
            raise ValueError('This conversation already runs as a hosted session')
        cap = limit()
        if len([s for s in _sessions.values() if s.state != 'ended']) >= cap:
            raise Full(f'{cap} hosted session{"s run" if cap != 1 else " runs"} already, the most agents.hosted_max '
                       'allows on this device: stop one first, or raise the limit in Settings')
        _sessions[session.id] = session   # the slot is taken while it starts
        ended = sorted((s for s in _sessions.values() if s.state == 'ended'), key=lambda s: s.ended_at or 0)
        for old in ended[:max(0, len(ended) - ENDED_KEPT)]:
            del _sessions[old.id]


def reopen(session_id: str) -> dict:
    """Start a new process for an ended hosted session and ``session/load``
    the client's ACP session so the conversation continues (ADR 0283)."""
    if not session_id.isalnum():
        raise LookupError('No such hosted session on this device')
    with _lock:
        current = _sessions.get(session_id)
        if current is not None and current.state != 'ended':
            raise ValueError('This session is still running')
    meta = _read(folder() / f'{session_id}.json')
    if meta is None:
        raise LookupError('No such hosted session on this device')
    acp_id = meta.get('acp_session')
    if not isinstance(acp_id, str) or not acp_id:
        raise ValueError('This session cannot be reopened: its client kept no id of it')
    hosted = clients.get(meta.get('client') or 'cursor')
    if not reopenable(meta):
        raise ValueError('This session cannot be reopened: what that needs is no longer kept')
    project = meta.get('project')
    if not isinstance(project, str) or not project.strip():
        raise ValueError('This session has no project to reopen in')
    workspace = meta.get('workspace') or None
    if workspace is None:
        from .. import config
        workspace = config.get_active_workspace()
    model = meta.get('model') if isinstance(meta.get('model'), str) else None
    mode = meta.get('mode') if meta.get('mode') in hosted.modes else 'agent'
    task = meta.get('task') if isinstance(meta.get('task'), dict) else None
    session = Session(hosted, project.strip(), workspace, model, mode, task=task, session_id=session_id, load_id=acp_id,
                      started_at=meta.get('started_at') if isinstance(meta.get('started_at'), (int, float)) else None,
                      title=meta.get('title') if isinstance(meta.get('title'), str) else None,
                      directory=meta.get('directory') if isinstance(meta.get('directory'), str) else None,
                      carried_from=meta.get('carried_from') if isinstance(meta.get('carried_from'), str) else None)
    session.previous_tree = meta.get('task_tree')
    with _lock:
        # Re-check under the same lock that inserts: two concurrent reopens must not both pass.
        current = _sessions.get(session_id)
        if current is not None and current.state != 'ended':
            raise ValueError('This session is still running')
        cap = limit()
        if len([s for s in _sessions.values() if s.state != 'ended']) >= cap:
            raise Full(f'{cap} hosted session{"s run" if cap != 1 else " runs"} already, the most agents.hosted_max '
                       'allows on this device: stop one first, or raise the limit in Settings')
        _sessions[session.id] = session
    _ensure_idle_watcher()
    try:
        session.launch()
    except BaseException:
        with _lock:
            _sessions.pop(session.id, None)
        session._kill()
        session._close_tree()
        if session.own_folder:
            session.acp_session = acp_id
            session._put_away()
            _write(folder() / f'{session_id}.json', {**meta, 'own_folder': session.own_folder})
        session.finished.set()
        raise
    if session.state == 'starting':
        session.record.notice('Reopened from History.')
        threading.Thread(target=session.boot, name=f'hosted-{session.id}-boot', daemon=True).start()
    return session.view()


# ── Continuing a terminal conversation ────────────────────────────────

# Claude Code names a conversation's transcript by its session id, which ``session/load`` takes.
CONVERSATION_ID = re.compile(r'[0-9A-Za-z][0-9A-Za-z-]{7,63}')
CARRIED = ('Continues the Claude Code conversation you had in your terminal. Claude Code loaded it, so it knows '
           'what was said there; that part shows in History under the terminal session.')


def _conversation(transcript: str) -> str | None:
    """Claude Code's id of the conversation a transcript holds: its file name."""
    stem, dot, kind = re.split(r'[\\/]', transcript)[-1].rpartition('.')
    return stem if dot and kind == 'jsonl' and CONVERSATION_ID.fullmatch(stem) else None


def continuable(session: dict) -> bool:
    """Whether History offers to continue an agent session as a hosted one
    (``carry_on``): an ended terminal Claude Code conversation whose
    transcript Istaryo found, outside the worktrees agents keep. Read from
    its record alone, so History opens no file: ``carry_on`` checks them."""
    from .. import agent_activity
    from ..dispatch import folders
    from ..tasks import client_id
    transcript, directory = session.get('transcript'), session.get('directory')
    return (client_id(session.get('client')) == 'claude-code' and not agent_activity.is_hosted(session)
            and not session.get('connected') and isinstance(transcript, str) and _conversation(transcript) is not None
            and isinstance(directory, str) and bool(directory) and not folders._agent_worktree(directory))


def carry_on(agent_session: str, text: str, *, remote_control: bool = False) -> dict:
    """Continue an ended terminal Claude Code conversation as a hosted
    session (ADR 0512): a new process ``session/load``s it in the folder it
    ran in, which Claude Code finds it by, and ``text`` goes on from it as
    the person's next message. Full at the cap; LookupError or ValueError
    with why it cannot."""
    from .. import agent_activity, config
    from ..dispatch import folders
    if not isinstance(agent_session, str) or not agent_session.strip():
        raise ValueError('Choose the conversation to continue')
    row = agent_activity.get_session(agent_session.strip())
    if row is None:
        raise LookupError('No such agent session on this device')
    if not continuable(row):
        if agent_activity.is_hosted(row):
            raise ValueError('It is a hosted session already: reopen it instead')
        if row.get('connected'):
            raise ValueError('This conversation is still open in its terminal: end it there first')
        if isinstance(row.get('directory'), str) and folders._agent_worktree(row['directory']):
            raise ValueError('It ran in a worktree Istaryo keeps for its agents, which may be gone or in use by now')
        raise ValueError('Only a Claude Code conversation whose transcript Istaryo found can continue as a hosted session')
    transcript, directory = row['transcript'], row['directory']
    if not os.path.isfile(transcript):
        raise LookupError(f'Its transcript, {transcript}, is no longer on this device')
    text = _message(text)
    project = folders._session_project(directory) or os.path.basename(directory.rstrip('\\/')) or 'project'
    workspace = row.get('workspace') or config.get_active_workspace()
    session = Session(clients.get('claude-code'), project, workspace, None, 'agent', load_id=_conversation(transcript),
                      directory=directory, carried_from=row['id'])
    session.start_remote = remote_control
    _take_slot(session)
    _ensure_idle_watcher()
    session.queue.append({'id': secrets.token_hex(6), 'text': text, 'sent_at': time.time()})
    try:
        session.launch()
    except BaseException:
        with _lock:
            _sessions.pop(session.id, None)
        session._kill()
        session.finished.set()
        raise
    if session.state == 'starting':
        session.record.notice(CARRIED)
        threading.Thread(target=session.boot, name=f'hosted-{session.id}-boot', daemon=True).start()
    return session.view()


def get(session_id: str) -> Session:
    with _lock:
        session = _sessions.get(session_id)
    if session is None:
        raise LookupError('No such hosted session on this device')
    return session


def listing() -> dict:
    """This server's hosted sessions, running first, newest first, with the cap."""
    with _lock:
        sessions = list(_sessions.values())
    views = sorted((s.view() for s in sessions), key=lambda v: (v['state'] == 'ended', -v['started_at']))
    return {'sessions': views, 'max': limit(), 'running': sum(1 for v in views if v['state'] != 'ended'),
            'notice': clients.CURSOR.form_notice()}


def conversation(session_id: str, after: int = 0) -> dict:
    """The entries of a session's record changed after version ``after``,
    with the session; a session this server no longer holds, from its files."""
    with _lock:
        session = _sessions.get(session_id)
    if session is not None:
        # The state first: a turn's end is recorded before the session shows
        # as waiting, so one that does has that end among its entries.
        view = session.view()
        entries, version = session.record.since(max(0, int(after or 0)))
        return {'session': view, 'entries': entries, 'version': version}
    if not session_id.isalnum():
        raise LookupError('No such hosted session on this device')
    meta = _read(folder() / f'{session_id}.json')
    if meta is None:
        raise LookupError('No such hosted session on this device')
    entries = load(folder() / f'{session_id}.jsonl') if not after else []
    hosted = clients.every().get(meta.get('client') or '') or clients.CURSOR
    shown = {'id': meta['id'], 'client': hosted.hosted, 'label': f'{hosted.label} (hosted)',
             'project': meta.get('project'), 'workspace': meta.get('workspace'), 'folder': meta.get('cwd'),
             'distro': meta.get('distro'), 'model': meta.get('model'), 'mode': meta.get('mode'), 'title': meta.get('title'),
             'task': meta.get('task'), 'state': 'ended', 'turn_at': None, 'started_at': meta.get('started_at'),
             'ended_at': meta.get('ended_at'),
             'outcome': meta.get('outcome'), 'detail': meta.get('detail'), 'last_at': None, 'active_at': meta.get('active_at'),
             'sandbox': meta.get('sandbox') is True, 'notice': meta.get('notice') or NO_SANDBOX,
             'sandbox_reason': meta.get('sandbox_reason'), 'hosted': True,
             'reopenable': reopenable(meta),
             'queue': [], 'prompts': []}
    return {'session': shown, 'entries': entries, 'version': max((e.get('n') or 0 for e in entries), default=0) or 1}


def stop(session_id: str) -> dict:
    session = get(session_id)
    session.stop()
    return session.view()


def stop_all(why: str = 'The dashboard server stopped, which ends its hosted sessions.') -> None:
    """End every running session, at once: the server is stopping. Returns
    once each end, these and any already under way, is recorded, or after
    the stops' grace, so no end is cut off while it writes History."""
    with _lock:
        every = list(_sessions.values())
    threads = [threading.Thread(target=s.stop, args=(why,), daemon=True) for s in every if s.state != 'ended']
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + STOP_GRACE * 4 + 10
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    for session in every:
        session.finished.wait(max(0.0, deadline - time.monotonic()))


def sweep() -> list[str]:
    """End what an earlier server left running: a session whose record has
    no end, by its process group and marker, as the record names them. A
    distribution that is not running holds none, and is not started to ask."""
    from ..dispatch import dispatched, wsl
    ended = []
    # Requests an earlier server held wait for no one: off Live, Needs you and the orb's count.
    permission_prompts.drop_hosted(_data(), [s.id for s in running()])
    try:
        records = list(folder().glob('*.json'))
    except OSError:
        return ended
    running_distros = None
    for path in records:
        meta = _read(path)
        if meta is None or meta.get('ended_at') or not isinstance(meta.get('id'), str):
            continue
        with _lock:
            if meta['id'] in _sessions:
                continue
        run_id = meta.get('run_id') or f"hosted-{meta['id']}"
        try:
            if meta.get('distro'):
                if running_distros is None:
                    from ..wsl_paths import running_distributions
                    running_distros = set(running_distributions() or [])
                if meta['distro'] in running_distros and wsl.group_alive(meta['distro'], run_id, MARKER):
                    dispatched.kill(0, grace=STOP_GRACE, distro=meta['distro'], run_id=run_id, variable=MARKER)
            else:
                dispatched.kill(meta.get('pid') or 0, grace=STOP_GRACE, run_id=run_id, identity=meta.get('pid_started'),
                                variable=MARKER)
        except Exception as error:  # noqa: BLE001 - the next start tries again
            print(f"[imprint] could not end hosted session {meta['id']}: {error}", file=sys.stderr, flush=True)
            continue
        meta.update(ended_at=time.time(), outcome='ended',
                    detail='The dashboard server ended before it stopped this session; its next start ended it.')
        Record.reopened(folder() / f"{meta['id']}.jsonl").notice(meta['detail'])
        _write(path, meta)
        ended.append(meta['id'])
    tidy()
    return ended


def tidy(now: float | None = None) -> None:
    """Look after the own folders of ended sessions (ADR 0477): put away what
    a server that ended early left open, and remove what was kept for
    ``inside.KEPT_DAYS``. A distribution that is not running is left for later."""
    now = now if now is not None else time.time()
    running_distros = None
    for path in list(folder().glob('*.json')):
        meta = _read(path)
        if meta is None or not meta.get('ended_at') or meta.get('own_folder') not in ('open', 'kept'):
            continue
        if meta['own_folder'] == 'kept' and now - meta['ended_at'] < inside.KEPT_DAYS * 86400:
            continue
        distro = meta.get('distro')
        if distro:
            if running_distros is None:
                from ..wsl_paths import running_distributions
                running_distros = set(running_distributions() or [])
            if distro not in running_distros:
                continue
        with _lock:
            current = _sessions.get(meta['id'])
            if current is not None and current.state != 'ended':   # reopened meanwhile
                continue
        try:
            client = clients.get(meta.get('client'))
            if meta['own_folder'] == 'kept':
                if not client.forget(distro, meta['id']):
                    continue
                meta['own_folder'] = 'gone'
            else:
                meta['own_folder'] = client.put_away(meta, meta['id'], meta.get('acp_session'))
            _write(path, meta)
            if current is not None:
                current.own_folder = meta['own_folder']
        except Exception as error:  # noqa: BLE001 - the next pass tries again
            print(f"[imprint] the folder of hosted session {meta['id']} was not put away: {error}", file=sys.stderr, flush=True)
