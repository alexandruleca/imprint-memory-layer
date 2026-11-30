"""Learn a hosted conversation into memory from Imprint's own record (ADR 0283).

Cursor's ACP mode writes no transcript and runs no Stop hook, so the learner
never sees these sessions. When a hosted session ends, its redacted record
becomes a conversation source under ``conversation/<first 8 of its id>``,
the same key shape other clients use, through the same replace-source path
as :func:`imprint.cli_conversations.index_transcript`.
"""

from __future__ import annotations

import json
from pathlib import Path

from .record import load


def source_key(session_id: str) -> str:
    """The memory source a hosted session is stored under."""
    return f'conversation/{session_id[:8]}'


def document(path: Path, *, project: str, session_id: str) -> dict:
    """A conversation document shaped like :func:`conversation_source.prepare`,
    built from the hosted record's entries."""
    entries = load(path)
    parts = ['Imprint conversation — available readable events\n',
             f'# Hosted session {session_id}\n']
    events = []
    for entry in entries:
        kind = entry.get('kind')
        role, event_kind, text = _event(entry)
        if role is None or not text:
            continue
        meta = {'event': len(events), 'role': role, 'kind': event_kind, 'turn': 0}
        start = sum(len(p) for p in parts)
        parts.append(f"\n--- {json.dumps(meta, separators=(',', ':'))} ---\n")
        parts.append(text if text.endswith('\n') else text + '\n')
        end = sum(len(p) for p in parts)
        events.append({**meta, 'start': start + len(parts[-2]), 'end': end - (1 if parts[-1].endswith('\n') else 0),
                       'text': text.rstrip('\n')})
    text = ''.join(parts)
    return {
        'text': text, 'project': project, 'source': source_key(session_id), 'source_type': 'conversation',
        'event_count': len(events), 'omissions': {'opaque_reasoning': 0, 'binary_attachments': 0, 'zero_filled_lines': 0},
        'raw_transcript_exact': False, 'available_readable_events': True, 'events': events,
    }


def _event(entry: dict) -> tuple[str | None, str | None, str]:
    kind = entry.get('kind')
    text = entry.get('text') or ''
    if kind == 'prompt':
        return 'user', 'message', text
    if kind == 'reply':
        return 'assistant', 'message', text
    if kind == 'tool':
        detail = entry.get('detail') or entry.get('label') or 'tool'
        body = entry.get('input') or ''
        return 'assistant', 'tool_call', f'{detail}\n{body}'.strip()
    if kind == 'result':
        return 'tool', 'tool_output', text or 'No output.'
    if kind == 'permission':
        return 'user', 'message', text
    if kind == 'notice':
        return 'system', 'message', text
    if kind == 'turn':
        return 'system', 'message', f"Turn ended: {entry.get('status') or 'end'}"
    return None, None, ''


def index(session_id: str, project: str, path: Path, *, workspace: str | None = None) -> int:
    """Store the hosted record as ``conversation/<id[:8]>`` in ``project``.
    Returns how many chunks were written. Failures are logged and return 0:
    ending the session must not wait on learning."""
    if not path.is_file():
        return 0
    from .. import source_memory, tagger, vectorstore as vs
    from ..cli_conversations import LEARNER_VERSION, classify
    from ..long_events import chunk_spans
    from ..source_state import fingerprint
    from ..tag_backlog import marking
    prepared = document(path, project=project, session_id=session_id)
    source = prepared['source']
    try:
        before = fingerprint(path)
    except OSError:
        return 0
    pending = marking()
    records = source_memory.records(prepared, cuts=chunk_spans(prepared['text'], prepared.get('events', [])))
    for record in records:
        relevant = [event for event in prepared.get('events', [])
                    if event['end'] > record['source_start'] and event['start'] < record['source_end']]
        kinds = sorted({event['kind'] for event in relevant})
        roles = sorted({event['role'] for event in relevant})
        tags = tagger.build_payload_tags(record['content'], llm=False)
        tags.pop('_llm_type', None)
        tags.update(lang='conversation', layer='session', kind=kinds[0] if len(kinds) == 1 else 'conversation')
        mem_type, confidence = classify(record['content'])
        record.update(**{key: value for key, value in before.items() if key != 'source_mtime'},
                      project=project or 'unassigned', source=source, source_type='conversation', source_mtime=0.0,
                      type=mem_type if confidence >= 0.2 else 'finding', tags=tags, event_roles=roles,
                      event_kinds=kinds,
                      tag_pending=pending and any(event['kind'] == 'message' and event['role'] in ('user', 'assistant')
                                                  for event in relevant))
    if not records:
        return 0
    records[0]['_source_document'] = prepared
    try:
        stored, _ = vs.replace_source(records, source, project or 'unassigned', workspace=workspace)
        vs.complete_conversation(source, before['source_mtime'], LEARNER_VERSION)
        return stored
    except Exception as error:  # noqa: BLE001 - the session already ended; learning can wait for imprint learn
        import sys
        print(f'[imprint] hosted session {session_id} was not learned: {error}', file=sys.stderr, flush=True)
        return 0
