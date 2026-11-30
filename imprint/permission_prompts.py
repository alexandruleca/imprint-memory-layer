"""Claude Code's permission prompts and questions, answered from the dashboard (ADR 0249).

Claude Code runs a ``PermissionRequest`` hook beside its own dialog: the
terminal asks as always, and whatever the hook prints first settles the
prompt. Imprint's hook (``hook_entry.py permission-request``) writes the
pending prompt to ``data/prompts/<id>.json`` and waits for an answer file
the dashboard's API writes beside it, ``<id>.answer.json``, once, with a
submission token. It takes an answer by renaming it to ``<id>.taken.json``,
and the API reports ``delivered`` only for the submission whose token is on
that taken file, so a second tab cannot claim the first's acknowledgement.
An answer the hook did not take when it ended was not delivered, and the API
says so. It stops waiting when the terminal answers first (the tool call's
result, an interrupt or a new prompt appears in the conversation's
transcript), when Claude Code goes away, or after :data:`WAIT_SECONDS`, and
removes the record and any answer it did not take as it ends.

The record holds only what the dashboard shows, redacted by Imprint's rules:
the tool, a preview of its input, a question's text and options, and what
"Allow always" would add. The hook keeps the full input and Claude Code's
suggestions in memory; an answer names options and suggestions by their
place, so nothing the dashboard sends becomes the tool's input except a
typed answer to a question.

Stdlib only, Imprint's own included (``redaction`` is): the hook imports it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import signal
import sys
import time
from datetime import datetime
from pathlib import Path

FOLDER = 'prompts'
WAIT_SECONDS = 3600         # how long a prompt waits for the dashboard; setup gives Claude Code's timeout a minute more
POLL = 0.5                  # seconds between looks at the answer file and the transcript
PREVIEW_CHARS = 1500
TEXT_CHARS = 300
ANSWER_CHARS = 2000
TAIL_BYTES = 512 * 1024     # how far back the transcript is read for the tool call that asks
SUBAGENT_RECENT = 120.0     # a subagent transcript written this recently may hold the call
ORPHAN_SECONDS = 60.0       # an answer or taken answer without its prompt is removed after this
_ID = re.compile(r'[a-f0-9]{16}')
DENIED = 'The person declined this from Imprint\'s dashboard.'
CLOSED = 'This prompt was answered in the terminal or has ended'
ALREADY = 'This prompt was answered already'
NOTIFICATION = '<task-notification>'   # Claude Code's notice of a background task, written as a user line


def folder(data_dir: str | os.PathLike) -> Path:
    return Path(data_dir) / FOLDER


def _redact(text: str) -> str:
    from imprint import redaction
    return redaction.apply(text, redaction.rule_spans(text))


def _short(text, limit: int = TEXT_CHARS) -> str:
    text = _redact(str(text or '').strip())
    return text if len(text) <= limit else text[:limit - 1] + '…'


# ── Whether the hook takes part ───────────────────────────────────────

def applies(payload, environ=None) -> bool:
    """Whether this hook call is a prompt the person may answer from the
    dashboard: a Claude Code PermissionRequest in an attended session. A
    Dispatched run (``IMPRINT_DISPATCH_RUN``), a print-mode or SDK session
    and Cursor, which also runs Claude Code's hooks, keep their behaviour:
    the hook says nothing and Claude Code decides as before."""
    environ = os.environ if environ is None else environ
    if not isinstance(payload, dict) or 'cursor_version' in payload:
        return False
    if environ.get('IMPRINT_DISPATCH_RUN') or environ.get('CLAUDE_CODE_SESSION_ATTENDED') == '0':
        return False
    if (environ.get('CLAUDE_CODE_ENTRYPOINT') or '').startswith('sdk'):
        return False
    return (payload.get('hook_event_name') in (None, 'PermissionRequest') and isinstance(payload.get('tool_name'), str)
            and bool(payload.get('tool_name')) and isinstance(payload.get('session_id'), str) and bool(payload.get('session_id')))


# ── What the dashboard shows ──────────────────────────────────────────

def _questions(tool_input) -> list[dict]:
    """AskUserQuestion's questions: text, header, whether several options
    may be chosen, and each option's label and description."""
    found = []
    for item in (tool_input or {}).get('questions') or []:
        if not isinstance(item, dict) or not isinstance(item.get('question'), str):
            continue
        options = [o for o in item.get('options') or [] if isinstance(o, dict) and isinstance(o.get('label'), str)]
        found.append({'question': _short(item['question']), 'header': _short(item.get('header') or '', 60),
                      'multi': bool(item.get('multiSelect')),
                      'options': [{'label': _short(o['label'], 120), 'description': _short(o.get('description') or '')}
                                  for o in options]})
    return found


def _rule(rule) -> str:
    if not isinstance(rule, dict):
        return ''
    tool, content = rule.get('toolName') or '', rule.get('ruleContent')
    return f'{tool}({content})' if content else str(tool)


_DESTINATIONS = {'session': 'for this session', 'localSettings': "in this project's local settings",
                 'projectSettings': "in this project's settings", 'userSettings': 'in your settings'}


def suggestion_label(suggestion) -> str:
    """What one of Claude Code's permission suggestions does, in words."""
    if not isinstance(suggestion, dict):
        return 'Change the permissions'
    where = _DESTINATIONS.get(suggestion.get('destination'), '')
    kind = suggestion.get('type')
    if kind in ('addRules', 'replaceRules'):
        rules = ', '.join(r for r in (_rule(rule) for rule in suggestion.get('rules') or []) if r)
        verb = {'deny': 'Deny', 'ask': 'Always ask for'}.get(suggestion.get('behavior'), 'Allow')
        text = f'{verb} {rules}' if rules else verb
    elif kind == 'addDirectories':
        text = 'Allow working in ' + ', '.join(str(d) for d in suggestion.get('directories') or [])
    elif kind == 'removeDirectories':
        text = 'Stop working in ' + ', '.join(str(d) for d in suggestion.get('directories') or [])
    elif kind == 'setMode':
        text = {'acceptEdits': 'Accept edits without asking', 'plan': 'Switch to plan mode',
                'bypassPermissions': 'Stop asking for permissions'}.get(suggestion.get('mode'), f"Switch to {suggestion.get('mode')} mode")
    else:
        text = 'Change the permissions'
    return _short(f'{text} {where}'.strip(), 200)


def _preview(tool: str, tool_input) -> str:
    """The input the person approves: a command, a file and its change, a
    URL, else the input as JSON; redacted and shortened."""
    data = tool_input if isinstance(tool_input, dict) else {}
    if isinstance(data.get('command'), str):
        text = data['command']
    elif isinstance(data.get('plan'), str):
        text = data['plan']
    elif isinstance(data.get('file_path'), str) and (isinstance(data.get('new_string'), str) or isinstance(data.get('content'), str)):
        change = data.get('new_string') if isinstance(data.get('new_string'), str) else data.get('content')
        text = f"{data['file_path']}\n{change}"
    elif isinstance(data.get('url'), str):
        text = data['url']
    else:
        try:
            text = json.dumps(tool_input, ensure_ascii=False, indent=1)
        except (TypeError, ValueError):
            text = str(tool_input)
    return _short(text, PREVIEW_CHARS)


def describe(payload: dict, now: float | None = None, pid: int | None = None) -> dict:
    """The record the dashboard reads for one pending prompt."""
    now = time.time() if now is None else now
    tool = payload['tool_name']
    tool_input = payload.get('tool_input') if isinstance(payload.get('tool_input'), dict) else {}
    questions = _questions(tool_input) if tool == 'AskUserQuestion' else []
    suggestions = [s for s in payload.get('permission_suggestions') or [] if isinstance(s, dict)]
    description = tool_input.get('description') if isinstance(tool_input.get('description'), str) else ''
    return {
        'id': secrets.token_hex(8), 'session': payload['session_id'], 'transcript': payload.get('transcript_path') or None,
        'cwd': payload.get('cwd') or None, 'tool': tool, 'kind': 'question' if questions else 'permission',
        'description': _short(description) if description else None,
        'preview': '' if questions else _preview(tool, tool_input), 'questions': questions,
        'suggestions': [suggestion_label(s) for s in suggestions],
        'digest': _digest(tool_input),
        'pid': os.getpid() if pid is None else pid, 'created_at': now, 'expires_at': now + WAIT_SECONDS,
    }


def _digest(tool_input) -> str:
    """The same for identical inputs, so the prompts of identical calls
    find each other; taken over the redacted input, so it holds no secret."""
    try:
        text = json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(tool_input)
    return hashlib.sha256(_redact(text).encode('utf-8')).hexdigest()[:16]


# ── The dashboard's answer ────────────────────────────────────────────

def check_answer(record: dict, answer) -> dict:
    """The answer as it is kept, or ValueError saying what is wrong with it.

    ``{"decision": "allow"}``; ``{"decision": "allow_always"}`` when Claude
    Code suggested permissions; ``{"decision": "deny", "message": "…"}``; for
    a question, ``{"decision": "answer", "answers": [{"options": [0, 2],
    "text": "…"}, …]}``, one per question, options by their place. A Cursor
    call takes only deny and ``{"decision": "terminal"}``, which lets
    Cursor's own prompt ask at once (ADR 0278)."""
    if not isinstance(answer, dict):
        raise ValueError('An answer is an object with a decision')
    decision = answer.get('decision')
    message = answer.get('message')
    if message is not None and not isinstance(message, str):
        raise ValueError('A reason is text')
    message = (message or '').strip()[:ANSWER_CHARS]
    if decision == 'deny':
        return {'decision': 'deny', 'message': message}
    if record.get('terminal_allow'):  # Cursor: Allow is given in its terminal (ADR 0278)
        if decision != 'terminal':
            raise ValueError(TERMINAL_ONLY)
        return {'decision': 'terminal'}
    if decision == 'allow':
        if record.get('kind') == 'question':
            raise ValueError('Answer the question: choose its options or type an answer')
        return {'decision': 'allow'}
    if decision == 'allow_always':
        if record.get('kind') == 'question' or not record.get('suggestions'):
            raise ValueError('Claude Code suggested nothing to allow always for this prompt')
        return {'decision': 'allow_always'}
    if decision != 'answer' or record.get('kind') != 'question':
        raise ValueError('The decision is allow, allow_always, deny or, for a question, answer')
    answers = answer.get('answers')
    questions = record.get('questions') or []
    if not isinstance(answers, list) or len(answers) != len(questions):
        raise ValueError(f'Answer each of the {len(questions)} questions')
    kept = []
    for number, (given, question) in enumerate(zip(answers, questions), 1):
        given = given if isinstance(given, dict) else {}
        options = given.get('options') or []
        text = given.get('text') or ''
        if not isinstance(options, list) or not all(isinstance(o, int) and not isinstance(o, bool) for o in options) \
                or not isinstance(text, str):
            raise ValueError(f'Question {number}: options are their places, an answer is text')
        options = sorted(set(options))
        if any(o < 0 or o >= len(question['options']) for o in options):
            raise ValueError(f'Question {number} has no such option')
        text = text.strip()[:ANSWER_CHARS]
        if not options and not text:
            raise ValueError(f'Question {number}: choose an option or type an answer')
        if not question.get('multi') and len(options) + (1 if text else 0) > 1:
            raise ValueError(f'Question {number} takes one answer')
        kept.append({'options': options, 'text': text})
    return {'decision': 'answer', 'answers': kept}


def output(payload: dict, answer: dict) -> dict:
    """The hook's output for Claude Code: the payload's own input and
    suggestions, chosen by the answer (ADR 0249)."""
    decision = answer['decision']
    if decision == 'deny':
        message = DENIED + (f" They said: {answer['message']}" if answer.get('message') else '')
        verdict = {'behavior': 'deny', 'message': message}
    elif decision == 'answer':
        tool_input = dict(payload.get('tool_input') or {})
        questions = [q for q in tool_input.get('questions') or []
                     if isinstance(q, dict) and isinstance(q.get('question'), str)]
        answers = {}
        for question, given in zip(questions, answer['answers']):
            labels = [o['label'] for o in question.get('options') or [] if isinstance(o, dict) and isinstance(o.get('label'), str)]
            chosen = [labels[i] for i in given['options'] if i < len(labels)]
            if given.get('text'):
                chosen.append(given['text'])
            answers[question['question']] = ', '.join(chosen)
        verdict = {'behavior': 'allow', 'updatedInput': {**tool_input, 'answers': answers}}
    else:
        verdict = {'behavior': 'allow'}
        if decision == 'allow_always':
            verdict['updatedPermissions'] = [s for s in payload.get('permission_suggestions') or [] if isinstance(s, dict)]
    return {'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': verdict}}


def _write(path: Path, data: dict, exclusive: bool = False) -> None:
    """Write a small JSON file whole: through a temporary name, or, for an
    answer, only once."""
    text = json.dumps(data, ensure_ascii=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    if exclusive:
        partial = path.with_name(f'.{path.name}.{secrets.token_hex(4)}')
        partial.write_text(text, encoding='utf-8')
        try:
            os.link(partial, path)   # whole at once; fails when another answer came first
        except FileExistsError:
            raise
        except OSError:  # a filesystem without links: created once, read again until whole
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
                handle.write(text)
        finally:
            partial.unlink(missing_ok=True)
        return
    partial = path.with_name(f'.{path.name}.{secrets.token_hex(4)}')
    partial.write_text(text, encoding='utf-8')
    os.replace(partial, path)


def _read(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _answer_paths(path: Path) -> tuple[Path, Path]:
    """A prompt record's answer file and, once its hook took it, the taken one."""
    return path.with_name(f'{path.stem}.answer.json'), path.with_name(f'{path.stem}.taken.json')


def _unlink(path: Path) -> bool:
    """Remove a file; whether this call removed it."""
    try:
        path.unlink()
    except OSError:  # gone already, or held open on Windows
        return False
    return True


def pending(data_dir, now: float | None = None, alive=None) -> list[dict]:
    """The prompts waiting for an answer, oldest first. A record whose hook
    is gone or past its time is removed (``alive(pid)`` tells, when given),
    and so is an answer left without its prompt for :data:`ORPHAN_SECONDS`."""
    now = time.time() if now is None else now
    found = []
    try:
        paths = list(folder(data_dir).glob('*.json'))
    except OSError:
        return []
    for path in paths:
        stem, _, suffix = path.name.partition('.')
        if suffix in ('answer.json', 'taken.json', 'answered.json') and _ID.fullmatch(stem):
            try:
                orphan = not path.with_name(f'{stem}.json').exists() and path.stat().st_mtime < now - ORPHAN_SECONDS
            except OSError:
                orphan = False
            if orphan:
                _unlink(path)
            continue
        if suffix != 'json' or not _ID.fullmatch(stem):
            continue
        record = _read(path)
        if record is None:
            continue
        gone = (record.get('expires_at') or 0) < now or (alive is not None and not alive(record.get('pid')))
        if gone:
            for stale in (path, *_answer_paths(path)):
                _unlink(stale)
            continue
        if any(p.exists() for p in _answer_paths(path)):
            record['answered'] = True
        found.append(record)
    return sorted(found, key=lambda r: r.get('created_at') or 0)


def _delivery(path: Path, token: str | None = None) -> str | None:
    """Whether the hook took this submission (``"delivered"``), another
    answer or the terminal won (``"already"`` / ``"closed"``), or the hook
    still waits (None). ``token`` is the submission written into the answer
    file: only that token's taken file counts as delivery, so a later write
    cannot consume an earlier one's acknowledgement. The hook removes its
    record only after taking an answer, so a record gone with this answer
    still there means nobody will read it: the answer is removed here."""
    answer_path, taken = _answer_paths(path)
    if taken.exists():
        data = _read(taken)
        if token is not None and (not isinstance(data, dict) or data.get('token') != token):
            _unlink(answer_path)
            return 'already'
        if _unlink(taken) or not taken.exists():
            return 'delivered'
        # Held open (Windows): look again on the next poll while the record stays.
    if path.exists():
        return None
    if _unlink(answer_path):
        return 'closed'
    # Taken just now, or removed by the hook as it ended without it.
    if taken.exists():
        data = _read(taken)
        if token is not None and (not isinstance(data, dict) or data.get('token') != token):
            return 'already'
        return 'delivered' if _unlink(taken) or not taken.exists() else 'closed'
    return 'closed'


def answer(data_dir, prompt_id: str, given, now: float | None = None, settle: float = 3.0) -> dict:
    """Write the dashboard's answer for the hook. ``{"state": "delivered"}``
    once the hook took it within ``settle`` seconds, else ``"sent"``: it is
    waiting for the hook's next look. LookupError when the prompt was settled
    already, also when the terminal settled it while this answer was being
    written; ValueError for an answer it cannot take."""
    if not isinstance(prompt_id, str) or not _ID.fullmatch(prompt_id):
        raise LookupError('No such prompt')
    path = folder(data_dir) / f'{prompt_id}.json'
    answer_path, taken = _answer_paths(path)
    answered = path.with_name(f'{prompt_id}.answered.json')
    record = _read(path)
    now = time.time() if now is None else now
    if record is None or (record.get('expires_at') or 0) < now:
        raise LookupError(CLOSED)
    # The submission path is free again once the hook renames the first
    # answer; taken and the answered marker keep the first winner until cleanup.
    if taken.exists() or answered.exists():
        raise LookupError(ALREADY)
    kept = check_answer(record, given)
    token = secrets.token_hex(8)
    try:
        _write(answer_path, {**kept, 'at': now, 'token': token}, exclusive=True)
    except FileExistsError:
        raise LookupError(ALREADY) from None
    deadline = time.monotonic() + settle
    while True:
        state = _delivery(path, token=token)
        if state == 'already':
            raise LookupError(ALREADY)
        if state == 'closed':
            raise LookupError(CLOSED)
        if state == 'delivered':
            return {'state': 'delivered'}
        if time.monotonic() >= deadline:
            return {'state': 'sent'}
        time.sleep(0.1)


# ── Whether the terminal answered first ───────────────────────────────

class Settlement:
    """Reads what Claude Code writes to the conversation's transcripts after
    the hook started: the prompt is settled when the asking tool call gets
    its result, or when an interrupt or a new prompt arrives. Only new bytes
    are read; the call itself is looked for in the last :data:`TAIL_BYTES`,
    in the main transcript and in subagents' recently written ones.

    Claude Code 2.1's PermissionRequest names no tool-use id, so the asking
    call is the one of this tool and exactly this input still without a
    result (else, any of this tool). Claude Code asks for identical calls of
    one message one at a time, so the first result settles the prompt. When
    another prompt for the same calls was waiting as the result came, or was
    just answered from the dashboard (``shared(at)`` tells), the result does
    not tell which prompt it settled: the prompt stays until every one of
    them has its result. A payload's ``tool_use_id``, where Claude Code gives
    one, is the call."""

    def __init__(self, transcript: str | None, tool: str, tool_input, started: float | None = None,
                 call: str | None = None, shared=None):
        self.tool = tool
        self.input = tool_input if isinstance(tool_input, dict) else {}
        self.started = time.time() if started is None else started
        self.files: dict[Path, int] = {}
        self.call = call if isinstance(call, str) and call else None
        self.seen = False              # whether the asking call was found in a transcript
        self.ids: set[str] = {self.call} if self.call else set()  # calls that may be the asking one
        self.near: set[str] = set()    # calls of the same tool, should none match exactly
        self.done: set[str] = set()    # calls whose result came after the hook started
        self.shared = shared or (lambda at: False)
        self.main = Path(transcript) if transcript else None
        self.baseline: dict[Path, int] = {}
        if self.main is not None:
            self._watch(self.main)

    def _watch(self, path: Path) -> None:
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        self.files[path] = max(0, size - TAIL_BYTES)
        self.baseline[path] = size

    def _subagents(self) -> None:
        if self.main is None:
            return
        try:
            for path in (self.main.parent / self.main.stem / 'subagents').glob('*.jsonl'):
                if path not in self.files and path.stat().st_mtime >= self.started - SUBAGENT_RECENT:
                    self._watch(path)
        except OSError:
            pass

    def _lines(self, path: Path):
        offset = self.files[path]
        try:
            with open(path, 'rb') as handle:
                handle.seek(offset)
                data = handle.read()
        except OSError:
            return
        end = data.rfind(b'\n')
        if end < 0:
            return
        self.files[path] = offset + end + 1
        position = offset
        for line in data[:end + 1].splitlines(keepends=True):
            start, position = position, position + len(line)
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                yield record, start >= self.baseline.get(path, 0)

    def settled(self) -> bool:
        if not self.seen:
            self._subagents()
        for path in list(self.files):
            for record, new in self._lines(path):
                if self._settles(record, new):
                    return True
        return False

    def _settles(self, record: dict, new: bool) -> bool:
        message = record.get('message') if isinstance(record.get('message'), dict) else {}
        content = message.get('content')
        if record.get('type') == 'assistant' and isinstance(content, list):
            for block in content:
                if not isinstance(block, dict) or block.get('type') != 'tool_use':
                    continue
                call = str(block.get('id'))
                if self.call:
                    self.seen = self.seen or call == self.call
                elif block.get('name') == self.tool:
                    exact = block.get('input') == self.input
                    (self.ids if exact else self.near).add(call)
                    self.seen = self.seen or exact
            return False
        if record.get('type') != 'user' or record.get('isMeta'):
            return False
        if isinstance(content, list):
            results = {str(b.get('tool_use_id')) for b in content if isinstance(b, dict) and b.get('type') == 'tool_result'}
            if results:
                # Claude Code may write a line after stamping it: one stamped before the hook started is old.
                new = new and _when(record) >= self.started
                if not new:  # calls that ended before the prompt are not the one that asks
                    if not self.call:
                        self.ids -= results
                        self.near -= results
                    return False
                self.done |= results
                # Without a call of exactly this input, a call of the same tool stands for it.
                calls = self.ids or self.near
                if not results & calls:
                    return False
                return bool(self.call) or calls <= self.done or not self.shared(_when(record))
            texts = [b.get('text') for b in content if isinstance(b, dict) and b.get('type') == 'text']
        else:
            texts = [content]
        # A background task's notice arrives while calls still run; it is not the person.
        prompted = any(isinstance(t, str) and t.strip() and not t.lstrip().startswith(NOTIFICATION) for t in texts)
        if prompted and not new and not self.call:
            # A turn the person began before the prompt: the calls before it
            # ended then, even those an interrupt left without a result.
            self.ids.clear()
            self.near.clear()
        return prompted and new


def _when(record: dict) -> float:
    """When Claude Code wrote a transcript line, else now."""
    stamp = record.get('timestamp')
    if isinstance(stamp, str):
        try:
            return datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp()
        except ValueError:
            pass
    return time.time()


def _shared(data_dir, record: dict, at: float) -> bool:
    """Whether another prompt for the same calls (this session, tool and
    input) was waiting at ``at``, or had been answered from the dashboard by
    then: a result written at ``at`` may be its call's."""
    try:
        paths = list(folder(data_dir).glob('*.json'))
    except OSError:
        return False
    for path in paths:
        stem, _, suffix = path.name.partition('.')
        if stem == record['id'] or suffix not in ('json', 'answered.json') or not _ID.fullmatch(stem):
            continue
        other = _read(path)
        if other is None or any(other.get(k) != record.get(k) for k in ('session', 'tool', 'digest')):
            continue
        if (other.get('created_at') or 0) < at and (suffix == 'json' or (other.get('answered_at') or 0) <= at):
            return True
    return False


# ── The hook ──────────────────────────────────────────────────────────

class _Stopped(Exception):
    pass


def _stop(signum, frame):  # noqa: ARG001 - signal handler signature
    raise _Stopped()


def wait(payload: dict, data_dir, wait_seconds: float = WAIT_SECONDS, poll: float = POLL) -> dict | None:
    """Record the prompt, wait for the dashboard's answer and return the
    hook's output; None when the terminal answered first, Claude Code went
    away or the time ran out. The record and an answer it did not take are
    removed either way; a taken answer stays for the API to see, and the
    next listing removes it once it is old (:data:`ORPHAN_SECONDS`)."""
    record = describe(payload)
    record['expires_at'] = record['created_at'] + wait_seconds
    path = folder(data_dir) / f"{record['id']}.json"
    answer_path, taken = _answer_paths(path)
    settlement = Settlement(payload.get('transcript_path'), payload['tool_name'], payload.get('tool_input'),
                            started=record['created_at'], call=payload.get('tool_use_id'),
                            shared=lambda at: _shared(data_dir, record, at))
    parent = os.getppid() if os.name != 'nt' else None
    handlers = {}
    for name in ('SIGTERM', 'SIGHUP', 'SIGINT'):
        number = getattr(signal, name, None)
        if number is not None:
            try:
                handlers[number] = signal.signal(number, _stop)
            except (ValueError, OSError):
                pass
    try:
        _write(path, record)
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            given = _read(answer_path)
            if given is not None:
                try:
                    kept = check_answer(record, given)
                except ValueError as error:
                    print(f'Imprint ignored an answer: {error}', file=sys.stderr)
                    _unlink(answer_path)
                else:
                    try:  # taking it is what tells the API it was delivered
                        os.rename(answer_path, taken)
                    except OSError:  # held open on Windows: looked at again next time
                        pass
                    else:
                        # Its call's result is coming: prompts for identical calls must not take it as theirs.
                        _write(path.with_name(f"{record['id']}.answered.json"),
                               {k: record[k] for k in ('session', 'tool', 'digest', 'created_at')} | {'answered_at': time.time()})
                        return output(payload, kept)
            if settlement.settled():
                return None
            if parent is not None and os.getppid() != parent:
                return None  # Claude Code ended
            time.sleep(poll)
        return None
    except _Stopped:
        return None
    finally:
        # The record first: once it is gone, an answer still beside it was not
        # taken, and the API removes it if it comes after this one.
        for stale in (path, answer_path):
            _unlink(stale)
        for number, previous in handlers.items():
            try:
                signal.signal(number, previous)
            except (ValueError, OSError):
                pass


# ── Cursor CLI's shell and MCP calls (ADR 0278) ───────────────────────
#
# Cursor runs no PermissionRequest hook. Its beforeShellExecution and
# beforeMCPExecution hooks run before its own prompt, which waits until they
# end; an answer can refuse the call (deny) but not approve it (Cursor's own
# gate still decides after an allow). So for a call Cursor will ask about,
# the hook records it, waits :data:`CURSOR_WAIT_SECONDS` for the dashboard's
# Deny, or its "ask in the terminal now", and then steps aside: Cursor shows
# its prompt in the terminal and Allow is given there.

CURSOR_WAIT_SECONDS = 10    # how long Cursor's own prompt waits for the dashboard; setup gives Cursor's timeout 5 s more
CURSOR_EVENTS = ('beforeShellExecution', 'beforeMCPExecution')
CURSOR_SKIP_FLAGS = {'-p', '--print', '-f', '--force', '--yolo', '--auto-review'}
TERMINAL_ONLY = 'Cursor takes Allow only in its terminal: deny it here, or let the terminal ask now'
_SHELL_SPLIT = re.compile(r'\|\||&&|[;|&\n]')
_ENV_ASSIGN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=\S*\s+')


def _cursor_args(environ=None) -> list[str] | None:
    """Cursor CLI's own command line, found among the hook's ancestors, or
    None where it cannot be read. Natively the hook reads ``/proc`` (``ps``
    on macOS); through the WSL bridge it reads the distribution's ``/proc``
    from Windows, starting at the launcher the bridge names."""
    environ = os.environ if environ is None else environ
    proc, start = environ.get('IMPRINT_CLIENT_PROC'), environ.get('IMPRINT_CLIENT_PID')
    if proc and start and start.isdigit():
        pid = int(start)
    elif sys.platform.startswith('linux'):
        proc, pid = '/proc', os.getppid()
    elif sys.platform == 'darwin':
        proc, pid = None, os.getppid()
    else:
        return None
    for _ in range(8):
        if pid <= 1:
            return None
        if proc:
            try:
                argv = Path(proc, str(pid), 'cmdline').read_bytes().decode('utf-8', 'replace').split('\0')
                stat = Path(proc, str(pid), 'stat').read_text(encoding='utf-8', errors='replace')
                parent = int(stat.rsplit(')', 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                return None
        else:
            import subprocess
            try:
                found = subprocess.run(['ps', '-o', 'ppid=,command=', '-p', str(pid)], capture_output=True, text=True,
                                       timeout=2).stdout.strip()
                parent_text, _, command = found.partition(' ')
                parent, argv = int(parent_text), command.split()
            except (OSError, ValueError, subprocess.SubprocessError):
                return None
        for place, arg in enumerate(argv):
            normalized = arg.replace('\\', '/')
            if normalized.endswith('/index.js') and '/cursor-agent/' in normalized:
                return [a for a in argv[place + 1:] if a]
        pid = parent
    return None


def _cursor_config(payload, environ) -> dict:
    """Cursor CLI's settings where it reads them, with each workspace root's
    ``.cursor/cli.json`` permissions added; empty when none can be read."""
    home = environ.get('IMPRINT_WSL_HOME')
    if home:  # the WSL bridge: the distribution's own file, read from Windows
        try:
            from imprint.wsl_paths import linux_to_windows
            folder = linux_to_windows(home + '/.cursor', environ.get('IMPRINT_WSL_DISTRO', ''),
                                      environ.get('IMPRINT_WSL_MOUNTS', ''))
        except Exception:  # noqa: BLE001 - unknown settings: the call is offered
            folder = None
    else:
        folder = (environ.get('CURSOR_CONFIG_DIR') or '').strip() or (
            os.path.join(environ['XDG_CONFIG_HOME'], 'cursor') if (environ.get('XDG_CONFIG_HOME') or '').strip()
            else str(Path.home() / '.cursor'))
    config = _read(Path(folder, 'cli-config.json')) if folder else None
    config = config or {}
    permissions = config.get('permissions') if isinstance(config.get('permissions'), dict) else {}
    allow = [r for r in permissions.get('allow') or [] if isinstance(r, str)]
    deny = [r for r in permissions.get('deny') or [] if isinstance(r, str)]
    for root in payload.get('workspace_roots') or []:
        if isinstance(root, str) and root:
            project = _read(Path(root, '.cursor', 'cli.json')) or {}
            extra = project.get('permissions') if isinstance(project.get('permissions'), dict) else {}
            allow += [r for r in extra.get('allow') or [] if isinstance(r, str)]
            deny += [r for r in extra.get('deny') or [] if isinstance(r, str)]
    return {**config, 'permissions': {'allow': allow, 'deny': deny}}


def _cursor_rule(kind: str, rule: str) -> str | None:
    """The pattern of a ``Shell(...)`` or ``Mcp(...)`` rule of this kind."""
    match = re.fullmatch(rf'\s*{kind}\((.*)\)\s*', rule)
    return match.group(1).strip() if match else None


def _shell_matches(pattern: str, command: str) -> bool:
    """Cursor's own test of one command against a ``Shell(...)`` rule: the
    whole command or its first word, exactly, by glob or as a prefix."""
    import fnmatch
    base = command.split(' ', 1)[0]
    if ':' in pattern:  # Shell(command:arguments)
        name, _, arguments = pattern.partition(':')
        rest = command.split(' ', 1)[1].strip() if ' ' in command else ''
        if (fnmatch.fnmatchcase(base, name) or fnmatch.fnmatchcase(command, name)) and fnmatch.fnmatchcase(rest, arguments):
            return True
    return (fnmatch.fnmatchcase(command, pattern) or command.startswith(pattern + ' ')
            or fnmatch.fnmatchcase(base, pattern) or base == pattern)


def _shell_commands(command: str) -> list[str]:
    parts = []
    for part in _SHELL_SPLIT.split(command or ''):
        part = part.strip().lstrip('(').rstrip(')').strip()
        while _ENV_ASSIGN.match(part):
            part = _ENV_ASSIGN.sub('', part, count=1)
        if part:
            parts.append(part)
    return parts


def _listed(payload: dict, rules: list[str]) -> str:
    """``"all"`` when the call is covered by these rules, ``"some"`` when a
    part of it is, else ``""``."""
    import fnmatch
    if payload.get('hook_event_name') == 'beforeMCPExecution':
        name = f"{payload.get('mcp_server_name') or ''}:{payload.get('tool_name') or ''}"
        patterns = [p for p in (_cursor_rule('Mcp', r) for r in rules) if p]
        return 'all' if any(fnmatch.fnmatchcase(name, p) for p in patterns) else ''
    patterns = [p for p in (_cursor_rule('Shell', r) for r in rules) if p]
    commands = _shell_commands(payload.get('command') or '')
    hits = [any(_shell_matches(p, c) for p in patterns) for c in commands]
    return 'all' if hits and all(hits) else 'some' if any(hits) else ''


def cursor_applies(payload, environ=None, args=None) -> bool:
    """Whether Cursor CLI will ask the person about this shell or MCP call
    in an attended session, so the dashboard may refuse it first. Dispatched
    runs, print mode, Run Everything (``--force``, ``--yolo`` or the
    settings' ``unrestricted``), Auto-review, a sandboxed command and a call
    the allow or deny lists settle are left alone: the hook says nothing and
    Cursor goes on at once. ``args`` is Cursor's command line, else read."""
    environ = os.environ if environ is None else environ
    if not isinstance(payload, dict) or 'cursor_version' not in payload:
        return False
    if payload.get('hook_event_name') not in CURSOR_EVENTS or environ.get('IMPRINT_DISPATCH_RUN'):
        return False
    session = payload.get('conversation_id') or payload.get('session_id')
    if not isinstance(session, str) or not session:
        return False
    if payload['hook_event_name'] == 'beforeShellExecution':
        if payload.get('sandbox') is True or not isinstance(payload.get('command'), str) or not payload['command'].strip():
            return False
    elif not isinstance(payload.get('tool_name'), str) or not payload['tool_name']:
        return False
    args = _cursor_args(environ) if args is None else args
    if args is not None and any(a in CURSOR_SKIP_FLAGS for a in args):
        return False
    config = _cursor_config(payload, environ)
    if config.get('approvalMode') == 'unrestricted':
        return False
    rules = config['permissions']
    if _listed(payload, rules['deny']) or _listed(payload, rules['allow']) == 'all':
        return False
    return True


def cursor_describe(payload: dict, now: float | None = None, pid: int | None = None,
                    wait_seconds: float = CURSOR_WAIT_SECONDS) -> dict:
    """The record the dashboard reads for one Cursor call waiting to be asked."""
    now = time.time() if now is None else now
    shell = payload['hook_event_name'] == 'beforeShellExecution'
    if shell:
        tool, text, tool_input = 'Shell', payload['command'], {'command': payload['command']}
    else:
        raw = payload.get('tool_input')
        try:
            tool_input = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            tool_input = raw
        server = payload.get('mcp_server_name') or ''
        tool = f"MCP {server}: {payload['tool_name']}" if server else f"MCP: {payload['tool_name']}"
        text = _preview(tool, tool_input) if isinstance(tool_input, dict) else str(tool_input or '')
    roots = payload.get('workspace_roots')
    cwd = payload.get('cwd') or (roots[0] if isinstance(roots, list) and roots and isinstance(roots[0], str) else None)
    return {
        'id': secrets.token_hex(8), 'session': payload.get('conversation_id') or payload.get('session_id'),
        'transcript': payload.get('transcript_path') or None, 'cwd': cwd or None, 'client': 'cursor',
        'tool': tool, 'kind': 'permission', 'description': None, 'preview': _short(text, PREVIEW_CHARS),
        'questions': [], 'suggestions': [], 'terminal_allow': True, 'digest': _digest(tool_input),
        'pid': os.getpid() if pid is None else pid, 'created_at': now, 'expires_at': now + wait_seconds,
    }


def cursor_output(answer: dict) -> dict | None:
    """The hook's output for Cursor: a deny with the person's reason, which
    Cursor shows in the terminal and gives the agent; None lets Cursor's own
    prompt ask at once."""
    if answer['decision'] != 'deny':
        return None
    message = DENIED + (f" They said: {answer['message']}" if answer.get('message') else '')
    return {'permission': 'deny', 'user_message': message, 'agent_message': message}


def cursor_wait(payload: dict, data_dir, wait_seconds: float = CURSOR_WAIT_SECONDS, poll: float = 0.25) -> dict | None:
    """Record the call, wait for the dashboard's Deny or "ask in the terminal
    now" and return the hook's output; None when the person let the terminal
    ask, Cursor went away or the time ran out. Cursor's prompt waits for this
    hook, so the terminal cannot answer meanwhile. The record and an answer it
    did not take are removed either way."""
    record = cursor_describe(payload, wait_seconds=wait_seconds)
    path = folder(data_dir) / f"{record['id']}.json"
    answer_path, taken = _answer_paths(path)
    parent = os.getppid() if os.name != 'nt' else None
    handlers = {}
    for name in ('SIGTERM', 'SIGHUP', 'SIGINT'):
        number = getattr(signal, name, None)
        if number is not None:
            try:
                handlers[number] = signal.signal(number, _stop)
            except (ValueError, OSError):
                pass
    try:
        _write(path, record)
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            given = _read(answer_path)
            if given is not None:
                try:
                    kept = check_answer(record, given)
                except ValueError as error:
                    print(f'Imprint ignored an answer: {error}', file=sys.stderr)
                    _unlink(answer_path)
                else:
                    try:
                        os.rename(answer_path, taken)
                    except OSError:  # held open on Windows: looked at again next time
                        pass
                    else:
                        return cursor_output(kept)
            if parent is not None and os.getppid() != parent:
                return None  # Cursor ended
            time.sleep(poll)
        return None
    except _Stopped:
        return None
    finally:
        for stale in (path, answer_path):
            _unlink(stale)
        for number, previous in handlers.items():
            try:
                signal.signal(number, previous)
            except (ValueError, OSError):
                pass
