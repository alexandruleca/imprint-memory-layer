"""Work a linked device does for a satellite (ADR 0510).

Only the serving device imports the stores and the model. A request always
arrives here with a workspace chosen through the live pair.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import mimetypes
import secrets
import threading
import time
from typing import Callable

from .live_link import LinkError
from .redaction import redact

_recording = threading.Lock()


def record(op: str, workspace: str, remote_device: str) -> None:
    """Keep the same attribution as an agent action, without the person's text."""
    from . import config
    if workspace not in config.get_known_workspaces():
        raise LinkError('That workspace no longer exists')
    path = config.get_data_dir() / 'live-requests.jsonl'
    entry = {'at': time.time(), 'op': op, 'workspace': workspace, 'remote_device': remote_device}
    with _recording:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as log:
            log.write(json.dumps(entry) + '\n')


def _text(body: dict, key: str, limit: int | None = None) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value.strip() or (limit is not None and len(value) > limit):
        raise LinkError(f'Invalid {key}')
    return value


def search(body: dict) -> str:
    from . import read_api
    # Keep search_response's internal reader and session hooks off the wire.
    options = {key: body[key] for key in ('workspace', 'project', 'type', 'lang', 'layer', 'kind', 'domain',
                                          'limit', 'offset', 'mode', 'source', 'detail', 'max_chars') if key in body}
    return redact(read_api.search(_text(body, 'query', 4000), **options))


def recall(body: dict) -> str:
    from .recall import run
    budget = body.get('max_chars', 4000)
    if type(budget) is not int or not 1200 <= budget <= 12000:
        raise LinkError('Invalid max_chars')
    return redact(run(_text(body, 'question', 4000), body.get('plan'), budget, body.get('condense', True),
                      body['workspace'], linked=True))


def notes_assist(body: dict) -> dict:
    from . import person_notes as notes
    action = body.get('action')
    note = body.get('note')
    text = _text(note, 'body') if isinstance(note, dict) else _text(body, 'note')
    suggest = {'title': notes.suggest_title, 'summarize': notes.suggest_summary, 'tidy': notes.suggest_tidy}
    if not isinstance(action, str) or action not in suggest:
        raise LinkError('Unknown Note action')
    try:
        return {'suggestion': suggest[action](text)}
    except notes.NoteError as error:
        raise LinkError(str(error)) from error


def _file(file: dict) -> tuple[str, str]:
    """Extract bytes supplied by the satellite. A name is never a local path."""
    from . import extractors, source_state
    name = _text(file, 'name', 255)
    if any(c in name for c in '/\\:') or not name.isprintable() or source_state.secret_name(name):
        raise LinkError('Invalid shared file name')
    try:
        data = base64.b64decode(_text(file, 'base64'), validate=True)
        mime = _text(file, 'mime', 255).partition(';')[0].strip().lower() if file.get('mime') else ''
        if not mime or mime == 'application/octet-stream':
            mime = mimetypes.guess_type(name)[0] or 'text/plain'
        if mime in ('text/plain', 'text/markdown', 'application/json') or mime.startswith('text/x-'):
            text = data.decode('utf-8-sig')
        else:
            text = '\n\n'.join(doc.text for doc in extractors.dispatch_by_mime(mime, data))
    except (ValueError, extractors.ExtractionError, extractors.ExtractorUnavailable) as error:
        raise LinkError('Cannot read this shared file') from error
    return redact(name), text


def ingest(body: dict, check: Callable[[], None]) -> dict:
    from . import ingest_core, vectorstore
    check()
    workspace = body['workspace']
    if sum(key in body for key in ('url', 'text', 'file')) != 1:
        raise LinkError('Send one URL, text or file')
    project = redact(_text(body, 'project', 128)) if 'project' in body else ('urls' if 'url' in body else 'ingested')
    if 'url' in body:
        from .browser_capture import capture_url
        from .cli_ingest_url import ingest_one
        from .extractors import url as url_ext
        try:
            source = capture_url(body['url'])
        except ValueError as error:
            raise LinkError('Share an HTTP(S) URL without embedded credentials') from error
        if redact(source) != source:
            raise LinkError('Remove credentials from the URL before sharing it')
        with url_ext.public_only():  # the phone must not reach this device's networks
            count, status = ingest_one(source, project, vectorstore.get_url_sources(workspace=workspace),
                                       workspace=workspace, before_store=check)
    else:
        if 'file' in body:
            if not isinstance(body['file'], dict):
                raise LinkError('Invalid shared file')
            name, text = _file(body['file'])
        else:
            text = _text(body, 'text')
            name = (redact(_text(body, 'name', 255)) if 'name' in body
                    else hashlib.sha256(redact(text).encode('utf-8')).hexdigest())
        source = 'capture/' + name
        count, status = ingest_core.store_inline_content(text, source, project, workspace=workspace, before_store=check)
    if status not in ('stored', 'skipped-unchanged'):
        raise LinkError('Nothing stored: ' + redact(status)[:180])
    return {'status': status, 'chunks': count, 'source': source, 'project': project, 'workspace': workspace}


HISTORY = 200  # earlier messages a phone may send with one turn


def _history(body: dict) -> list[dict]:
    """The phone keeps the conversation and sends its earlier turns.
    Tool results are left out: they would come from the phone, not memory."""
    history = body.get('history', [])
    if not isinstance(history, list) or len(history) > HISTORY:
        raise LinkError('Invalid history')
    messages = []
    for message in history:
        if not isinstance(message, dict) or message.get('role') not in ('user', 'assistant') \
                or not isinstance(message.get('content'), str):
            raise LinkError('Invalid history')
        messages.append({'role': message['role'], 'content': redact(message['content'])})
    return messages


async def chat(body: dict):
    """Use Chat's writing slot and stop event. The phone owns the history."""
    from . import chat_replies
    message = _text(body, 'message')
    history = _history(body)

    def produce(cancel):
        try:
            from . import chat as model
            for event in model.stream_reply(history, redact(message), workspace=body['workspace'], linked=True,
                                            read_only=True, spoken=False, cancel_event=cancel):
                if cancel.is_set():
                    return
                kind = event['type']
                if kind in ('token', 'notice', 'analysis', 'fallback'):
                    yield json.dumps({'type': kind, 'text': event['text']})
                elif kind == 'tool_call':
                    # Progress only: its arguments may quote memory.
                    yield json.dumps({'type': kind, 'name': event['name']})
                elif kind in ('download_start', 'download_progress', 'load_start'):
                    yield json.dumps({'type': kind})
                elif kind == 'error':
                    yield json.dumps({'error': redact(event['error'])[:200]})
                    return
        except Exception:
            # A provider exception may contain a request, a key or a local path.
            yield json.dumps({'error': 'Chat could not finish this reply'})

    reply = chat_replies.start('live-' + secrets.token_hex(16), produce,
                               waiting=json.dumps({'type': 'analysis', 'text': 'Waiting for another reply to finish…'}))
    seen = 0
    try:
        while True:
            batch, finished = await asyncio.to_thread(reply.wait, seen, 1.0)
            for raw in batch:
                seen += 1
                event = json.loads(raw)
                if 'error' in event:
                    raise LinkError(event['error'])
                yield event
            if finished:
                return
    finally:
        if not reply.finished:
            reply.stop()
