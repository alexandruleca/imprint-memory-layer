"""Claude Code's permission prompts and questions, answered from the dashboard (ADR 0249).

Claude Code runs a ``PermissionRequest`` hook beside its own dialog: the
terminal asks as always, and whatever the hook prints first settles the
prompt. Imprint's hook (``hook_entry.py permission-request``) writes the
pending prompt to ``data/prompts/<id>.json`` and waits for an answer file
the dashboard's API writes beside it, ``<id>.answer.json``. It stops waiting
when the terminal answers first (the tool call's result, an interrupt or a
new prompt appears in the conversation's transcript), when Claude Code goes
away, or after :data:`WAIT_SECONDS`, and removes both files as it ends.

The record holds only what the dashboard shows, redacted by Imprint's rules:
the tool, a preview of its input, a question's text and options, and what
"Allow always" would add. The hook keeps the full input and Claude Code's
suggestions in memory; an answer names options and suggestions by their
place, so nothing the dashboard sends becomes the tool's input except a
typed answer to a question.

Stdlib only, Imprint's own included (``redaction`` is): the hook imports it.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import signal
import sys
import time
from pathlib import Path

FOLDER = 'prompts'
WAIT_SECONDS = 3600         # how long a prompt waits for the dashboard; setup gives Claude Code's timeout a minute more
POLL = 0.5                  # seconds between looks at the answer file and the transcript
PREVIEW_CHARS = 1500
TEXT_CHARS = 300
ANSWER_CHARS = 2000
TAIL_BYTES = 512 * 1024     # how far back the transcript is read for the tool call that asks
SUBAGENT_RECENT = 120.0     # a subagent transcript written this recently may hold the call
_ID = re.compile(r'[a-f0-9]{16}')
DENIED = 'The person declined this from Imprint\'s dashboard.'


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
        'pid': os.getpid() if pid is None else pid, 'created_at': now, 'expires_at': now + WAIT_SECONDS,
    }


# ── The dashboard's answer ────────────────────────────────────────────

def check_answer(record: dict, answer) -> dict:
    """The answer as it is kept, or ValueError saying what is wrong with it.

    ``{"decision": "allow"}``; ``{"decision": "allow_always"}`` when Claude
    Code suggested permissions; ``{"decision": "deny", "message": "…"}``; for
    a question, ``{"decision": "answer", "answers": [{"options": [0, 2],
    "text": "…"}, …]}``, one per question, options by their place."""
    if not isinstance(answer, dict):
        raise ValueError('An answer is an object with a decision')
    decision = answer.get('decision')
    message = answer.get('message')
    if message is not None and not isinstance(message, str):
        raise ValueError('A reason is text')
    message = (message or '').strip()[:ANSWER_CHARS]
    if decision == 'deny':
        return {'decision': 'deny', 'message': message}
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


def pending(data_dir, now: float | None = None, alive=None) -> list[dict]:
    """The prompts waiting for an answer, oldest first. A record whose hook
    is gone or past its time is removed (``alive(pid)`` tells, when given)."""
    now = time.time() if now is None else now
    found = []
    try:
        paths = list(folder(data_dir).glob('*.json'))
    except OSError:
        return []
    for path in paths:
        if path.name.endswith('.answer.json') or not _ID.fullmatch(path.stem):
            continue
        record = _read(path)
        if record is None:
            continue
        gone = (record.get('expires_at') or 0) < now or (alive is not None and not alive(record.get('pid')))
        if gone:
            for stale in (path, path.with_name(f'{path.stem}.answer.json')):
                stale.unlink(missing_ok=True)
            continue
        if path.with_name(f'{path.stem}.answer.json').exists():
            record['answered'] = True
        found.append(record)
    return sorted(found, key=lambda r: r.get('created_at') or 0)


def answer(data_dir, prompt_id: str, given, now: float | None = None, settle: float = 3.0) -> dict:
    """Write the dashboard's answer for the hook. ``{"state": "delivered"}``
    once the hook took it within ``settle`` seconds, else ``"sent"``.
    LookupError when the prompt was settled already, ValueError for an
    answer it cannot take."""
    if not isinstance(prompt_id, str) or not _ID.fullmatch(prompt_id):
        raise LookupError('No such prompt')
    path = folder(data_dir) / f'{prompt_id}.json'
    record = _read(path)
    now = time.time() if now is None else now
    if record is None or (record.get('expires_at') or 0) < now:
        raise LookupError('This prompt was answered or has ended')
    kept = check_answer(record, given)
    try:
        _write(path.with_name(f'{prompt_id}.answer.json'), {**kept, 'at': now}, exclusive=True)
    except FileExistsError:
        raise LookupError('This prompt was answered already') from None
    deadline = time.monotonic() + settle
    while time.monotonic() < deadline:
        if not path.exists():
            return {'state': 'delivered'}
        time.sleep(0.1)
    return {'state': 'delivered' if not path.exists() else 'sent'}


# ── Whether the terminal answered first ───────────────────────────────

class Settlement:
    """Reads what Claude Code writes to the conversation's transcripts after
    the hook started: the prompt is settled when the asking tool call gets
    its result, or when an interrupt or a new prompt arrives. Only new bytes
    are read; the call itself is looked for in the last :data:`TAIL_BYTES`,
    in the main transcript and in subagents' recently written ones."""

    def __init__(self, transcript: str | None, tool: str, tool_input, started: float | None = None):
        self.tool = tool
        self.input = tool_input if isinstance(tool_input, dict) else {}
        self.started = time.time() if started is None else started
        self.files: dict[Path, int] = {}
        self.ids: set[str] = set()     # the asking call, when its input matches exactly
        self.near: set[str] = set()    # calls of the same tool without a result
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
        if not self.ids:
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
                if isinstance(block, dict) and block.get('type') == 'tool_use' and block.get('name') == self.tool:
                    (self.ids if block.get('input') == self.input else self.near).add(str(block.get('id')))
            return False
        if record.get('type') != 'user' or record.get('isMeta'):
            return False
        if isinstance(content, list):
            results = {str(b.get('tool_use_id')) for b in content if isinstance(b, dict) and b.get('type') == 'tool_result'}
            if results:
                if not new:  # calls that ended before the prompt are not the one that asks
                    self.ids -= results
                    self.near -= results
                    return False
                # Without a call of exactly this input, a call of the same tool stands for it.
                return bool(results & (self.ids or self.near))
            texts = [b.get('text') for b in content if isinstance(b, dict) and b.get('type') == 'text']
            return new and any(isinstance(t, str) and t.strip() for t in texts)
        return new and isinstance(content, str) and bool(content.strip())


# ── The hook ──────────────────────────────────────────────────────────

class _Stopped(Exception):
    pass


def _stop(signum, frame):  # noqa: ARG001 - signal handler signature
    raise _Stopped()


def wait(payload: dict, data_dir, wait_seconds: float = WAIT_SECONDS, poll: float = POLL) -> dict | None:
    """Record the prompt, wait for the dashboard's answer and return the
    hook's output; None when the terminal answered first, Claude Code went
    away or the time ran out. The record and answer are removed either way."""
    record = describe(payload)
    record['expires_at'] = record['created_at'] + wait_seconds
    path = folder(data_dir) / f"{record['id']}.json"
    answer_path = path.with_name(f"{record['id']}.answer.json")
    settlement = Settlement(payload.get('transcript_path'), payload['tool_name'], payload.get('tool_input'),
                            started=record['created_at'])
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
                    return output(payload, check_answer(record, given))
                except ValueError as error:
                    print(f'Imprint ignored an answer: {error}', file=sys.stderr)
                    answer_path.unlink(missing_ok=True)
            if settlement.settled():
                return None
            if parent is not None and os.getppid() != parent:
                return None  # Claude Code ended
            time.sleep(poll)
        return None
    except _Stopped:
        return None
    finally:
        for stale in (path, answer_path):
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass
        for number, previous in handlers.items():
            try:
                signal.signal(number, previous)
            except (ValueError, OSError):
                pass
