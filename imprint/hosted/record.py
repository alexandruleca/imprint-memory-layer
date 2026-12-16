"""Imprint's own redacted record of a hosted conversation (ADR 0278).

A hosted agent writes no transcript Imprint could read (Cursor's ACP mode
writes none, and runs no hooks), so Imprint records the conversation itself
from the protocol's stream: the person's prompts, the agent's replies, each
tool call with its result, the person's answers to its permission requests
and questions, the end of each turn, and what Imprint has to say (a start that failed, a
stop). Thinking is left out, as everywhere on the conversation panel (ADR
0244). Entries have the panel's shape, so the panel shows them as it shows a
transcript's.

Every entry is redacted before it is kept or shown. A reply arrives in small
pieces: its text is kept raw in memory only while it is being written,
redacted whenever it is read, and kept redacted once it is whole. Each
change gives the entry the record's next version, so the panel asks for
what changed since the version it holds. A finished entry is appended to
``data/hosted/<session>.jsonl`` (one entry a line, in no guaranteed order;
``n`` orders them), which the record outlives the process with.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from ..redaction import redact

TEXT_CHARS = 20_000           # a prompt, reply or plan shown in full up to this
TOOL_CHARS = 2_000            # a tool call's input or result, shortened
RAW_CHARS = 200_000           # a reply's text kept while it is written, at most
TOOL_LABELS = {'execute': 'Running', 'edit': 'Editing', 'delete': 'Deleting', 'move': 'Moving', 'read': 'Reading',
               'search': 'Searching', 'fetch': 'Fetching', 'think': 'Thinking', 'switch_mode': 'Switching mode',
               'other': 'Using a tool'}


def clean(value, limit: int) -> str:
    """``value`` as redacted text, shortened to ``limit`` characters."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    try:
        text = redact(text)
    except RuntimeError as error:  # the Privacy Filter is on and cannot run: show nothing rather than less redaction
        return f'[Not shown: it could not be redacted ({error})]'
    return text if len(text) <= limit else text[:limit] + f'… ({len(text) - limit} more characters)'


def _detail(title) -> str:
    """A tool call's title on one line, without the backticks Cursor puts
    around a command, and Grok after a verb the label says already."""
    text = str(title or '').strip()
    if found := re.fullmatch(r'(?:(?:Execute|Read|Write|Edit|Delete) )?`([^`]+)`', text):
        text = found[1]
    return clean(' '.join(text.split()), 300)


def _input(raw) -> str:
    if isinstance(raw, dict) and isinstance(raw.get('command'), str):
        return clean(raw['command'], TOOL_CHARS)
    if isinstance(raw, dict):   # Grok says which of its tools the input is for, and wraps an MCP tool's
        raw = {key: value for key, value in raw.items() if key != 'variant'}
        raw = raw['tool_input'] if isinstance(raw.get('tool_input'), dict) else raw
    if raw in (None, {}, ''):
        return ''
    return clean(raw, TOOL_CHARS)


def output(update: dict, repeats: bool = False) -> tuple[str, bool]:
    """A finished tool call's result as text, and whether it failed: a
    command's standard output and error with a nonzero exit code, else its
    raw output as JSON, and the text and diffs of its content. Where the raw
    output only ``repeats`` the content, it is shown when that says nothing."""
    raw = update.get('rawOutput')
    parts, failed = [], update.get('status') == 'failed'
    if isinstance(raw, dict) and {'stdout', 'stderr', 'exitCode'} & raw.keys():
        for key in ('stdout', 'stderr'):
            if isinstance(raw.get(key), str) and raw[key].strip():
                parts.append(raw[key].rstrip('\n'))
    elif raw not in (None, {}, '') and not repeats:
        parts.append(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str))
    for block in update.get('content') or []:
        if not isinstance(block, dict):
            continue
        if block.get('type') == 'content' and isinstance(block.get('content'), dict):
            if isinstance(block['content'].get('text'), str) and block['content']['text'].strip():
                parts.append(block['content']['text'])
        elif block.get('type') == 'diff':
            parts.append(f"{block.get('path') or ''}\n--- before\n{block.get('oldText') or ''}\n+++ after\n"
                         f"{block.get('newText') or ''}")
    given = raw if isinstance(raw, dict) else {}
    if not parts and isinstance(given.get('output_for_prompt'), str):   # Grok's command
        parts.append(given['output_for_prompt'])
    elif not parts and given.get('type') == 'MCP' and isinstance(given.get('output'), dict):   # and its MCP tools
        parts += [text if isinstance(text, str) else json.dumps(text, ensure_ascii=False, default=str) for text in given['output'].values()]
    elif not parts and raw not in (None, {}, '') and not _exit(given):
        parts.append(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str))
    if code := _exit(given):
        failed = True
        if not re.search(rf'(?i)exit(?:ed)?(?: with)?(?: code)?:? {code}\b', '\n'.join(parts)[-400:]):
            parts.append(f'Exit code {code}')
    said = [part for part in parts if part.strip()]
    return '\n'.join([*(part.rstrip('\n') for part in said[:-1]), *said[-1:]]), failed


def _exit(raw: dict) -> int:
    """The exit code of a command, where each client puts it; 0 without one."""
    for code in (raw.get('exitCode'), raw.get('exit_code'), raw['metadata'].get('exit') if isinstance(raw.get('metadata'), dict) else None):
        if isinstance(code, int) and not isinstance(code, bool):
            return code
    return 0


class Record:
    """One hosted conversation's entries, kept in memory while it runs and
    appended to ``path`` as each is finished."""

    def __init__(self, path: Path | None = None):
        self.path = path
        self.raw_repeats = False             # of its client: see ``output``
        self.version = 0
        self._n = 0
        self._entries: dict[str, dict] = {}
        self._raw: dict[str, str] = {}       # replies being written: entry id → raw text
        self._open: str | None = None        # the reply being written
        self._tools: dict[str, str] = {}     # the agent's tool call id (may hold a newline) → entry id
        self._unnamed: set[str] = set()      # tool calls whose title is only their tool's name so far
        self._not_run: dict[str, str] = {}   # tool calls refused or left unanswered → what their result says
        self._lock = threading.RLock()

    @classmethod
    def reopened(cls, path: Path) -> 'Record':
        """A record that goes on after the entries ``path`` holds, with those
        entries already in memory so the panel of a running reopened session
        shows the earlier conversation (ADR 0283)."""
        record = cls(path)
        for entry in load(path):
            record.version += 1
            record._entries[entry['id']] = {**entry, 'v': record.version}
            if (entry.get('n') or 0) > record._n:
                record._n = int(entry['n'])
        return record

    # ── Changes ───────────────────────────────────────────────────────

    def _add(self, prefix: str, entry: dict, *, final: bool = True) -> dict:
        self._n += 1
        self.version += 1
        entry = {'id': f'{prefix}{self._n}', 'n': self._n, 'at': time.time(), **entry, 'v': self.version}
        self._entries[entry['id']] = entry
        if final:
            self._keep(entry)
        return entry

    def _touch(self, entry: dict) -> None:
        self.version += 1
        entry['v'] = self.version

    def _keep(self, entry: dict) -> None:
        if self.path is None:
            return
        line = {key: value for key, value in entry.items() if key != 'v'}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, 'a', encoding='utf-8') as handle:
                handle.write(json.dumps(line, ensure_ascii=False) + '\n')
        except OSError:
            pass  # the panel still shows it; the record on disk misses one entry

    def _close_reply(self) -> None:
        if self._open is None:
            return
        entry = self._entries[self._open]
        entry['text'] = clean(self._raw.pop(self._open, ''), TEXT_CHARS)
        entry.pop('open', None)
        self._touch(entry)
        self._open = None
        if entry['text'].strip():
            self._keep(entry)
        else:
            del self._entries[entry['id']]

    def prompt(self, text: str) -> dict:
        with self._lock:
            self._close_reply()
            return dict(self._add('p', {'kind': 'prompt', 'text': clean(text, TEXT_CHARS)}))

    def reply(self, text: str) -> None:
        """A piece of the agent's reply."""
        if not isinstance(text, str) or not text:
            return
        with self._lock:
            if self._open is None:
                self._open = self._add('r', {'kind': 'reply', 'text': '', 'open': True}, final=False)['id']
                self._raw[self._open] = ''
            raw = self._raw[self._open]
            if len(raw) < RAW_CHARS:
                self._raw[self._open] = raw + text[:RAW_CHARS - len(raw)]
            self._touch(self._entries[self._open])

    def plan(self, text: str) -> None:
        """A plan the agent wrote, shown as a reply."""
        with self._lock:
            self._close_reply()
            self._add('r', {'kind': 'reply', 'text': clean(text, TEXT_CHARS)})

    def tool(self, update: dict) -> None:
        """A tool call the agent started (``tool_call``)."""
        call = update.get('toolCallId')
        if not isinstance(call, str) or not call:
            return
        with self._lock:
            self._close_reply()
            if call in self._tools:
                self._update_tool(self._entries[self._tools[call]], update)
                return
            kind = str(update.get('kind') or 'other')
            entry = self._add('t', {'kind': 'tool', 'tool': kind, 'label': TOOL_LABELS.get(kind, 'Using a tool'),
                                    'detail': _detail(update.get('title')), 'input': _input(update.get('rawInput'))},
                              final=False)
            entry['call'] = entry['id']
            self._tools[call] = entry['id']
            if update.get('title') == update.get('name'):   # OpenCode's, until it asks or runs it
                self._unnamed.add(entry['id'])
                self._name(entry, update.get('rawInput'))
            if update.get('status') in ('completed', 'failed'):
                self._finish_tool(entry, update)

    def tool_update(self, update: dict) -> None:
        """A change to a tool call (``tool_call_update``): its title, input,
        and once it ends, its result."""
        call = update.get('toolCallId')
        with self._lock:
            entry_id = self._tools.get(call) if isinstance(call, str) else None
            if entry_id is None:
                if isinstance(call, str) and call:
                    self.tool(update)
                return
            entry = self._entries[entry_id]
            self._update_tool(entry, update)

    def _update_tool(self, entry: dict, update: dict) -> None:
        changed = False
        if entry.get('tool') == 'other' and update.get('kind') in TOOL_LABELS and update['kind'] != 'other':
            entry.update(tool=update['kind'], label=TOOL_LABELS[update['kind']])   # Grok says it after the call began
            changed = True
        raw = update.get('rawInput')
        if update.get('title'):
            entry['detail'] = _detail(update['title'])
            self._unnamed.discard(entry['id'])
            changed = True
        elif entry['id'] in self._unnamed:
            changed = self._name(entry, raw)
        # A command may follow what came first, such as the folder it runs in.
        if raw not in (None, {}) and (not entry.get('input') or (isinstance(raw, dict) and raw.get('command'))):
            entry['input'] = _input(raw)
            changed = True
        if update.get('status') in ('completed', 'failed') and not entry.get('done'):
            self._finish_tool(entry, update)
        elif changed:
            self._touch(entry)

    def _name(self, entry: dict, raw) -> bool:
        """Name a call after what it is for, where its title does not."""
        about = next((raw[key] for key in ('path', 'filePath', 'url', 'pattern') if isinstance(raw.get(key), str)), None) if isinstance(raw, dict) else None
        if not about:
            return False
        entry['detail'] = _detail(about)
        self._unnamed.discard(entry['id'])
        return True

    def _finish_tool(self, entry: dict, update: dict) -> None:
        text, failed = output(update, self.raw_repeats)
        if not text and entry['id'] in self._not_run:
            text, failed = self._not_run[entry['id']], True
        entry['done'] = True
        self._touch(entry)
        self._keep(entry)
        self._add('x', {'kind': 'result', 'call': entry['id'], 'text': clean(text, TOOL_CHARS) if text else 'No output.',
                        'error': failed})

    def decided(self, call: str | None, title: str, answer: str, allowed: bool | None, *,
                decision: str | None = None) -> None:
        """The person's answer to a permission request or a question:
        ``allowed`` None when nobody answered it (the turn was stopped, the
        session ended); ``decision`` names a question's (answered, skipped)."""
        with self._lock:
            entry_id = self._tools.get(call) if isinstance(call, str) else None
            if entry_id and not allowed:
                self._not_run[entry_id] = ('Not run: you rejected it.' if allowed is False
                                           else 'Not run: its request was not answered.')
            self._add('a', {'kind': 'permission', 'text': clean(answer, 300), 'detail': _detail(title),
                            'decision': decision or ('allowed' if allowed else 'rejected' if allowed is False else 'unanswered'),
                            'call': entry_id})

    def turn(self, status: str | None, error: bool = False) -> None:
        """The end of a turn, with how it ended (``end_turn``, ``cancelled``…)."""
        with self._lock:
            self._close_reply()
            self._add('e', {'kind': 'turn', 'status': status or None, 'error': error})

    def notice(self, text: str, error: bool = False) -> None:
        """What Imprint has to say in the conversation."""
        with self._lock:
            self._close_reply()
            self._add('n', {'kind': 'notice', 'text': clean(text, TOOL_CHARS), 'error': error})

    def close(self) -> None:
        """The conversation ended: the reply being written is kept as it is,
        and a tool call without a result gets one that says it ended so."""
        with self._lock:
            self._close_reply()
            for entry_id in list(self._tools.values()):
                entry = self._entries.get(entry_id)
                if entry and not entry.get('done'):
                    self._finish_tool(entry, {'content': [{'type': 'content', 'content': {
                        'type': 'text', 'text': 'No result: the session ended first.'}}]})

    # ── Reading ───────────────────────────────────────────────────────

    def _shown(self, entry: dict) -> dict:
        shown = {key: value for key, value in entry.items() if key != 'done'}
        if entry['id'] in self._raw:
            shown['text'] = clean(self._raw[entry['id']], TEXT_CHARS)
        return shown

    def since(self, version: int = 0) -> tuple[list[dict], int]:
        """The entries added or changed after ``version``, in order, and the
        record's version now."""
        with self._lock:
            changed = [self._shown(e) for e in self._entries.values() if e['v'] > version]
            return sorted(changed, key=lambda e: e['n']), self.version

    def last_at(self) -> float | None:
        with self._lock:
            return max((e['at'] for e in self._entries.values()), default=None)


def load(path: Path) -> list[dict]:
    """A finished conversation's entries from its file, in order."""
    found: dict[str, dict] = {}
    try:
        with open(path, encoding='utf-8') as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and isinstance(entry.get('id'), str):
                    found[entry['id']] = entry
    except OSError:
        return []
    return sorted(found.values(), key=lambda e: e.get('n') or 0)
