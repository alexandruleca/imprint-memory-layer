"""Small loopback adapter for the dashboard's satellite route.

No desktop FastAPI, model or client setup dependencies. The exported assets
are public. All local data, including reads, needs this unlock's credential.
"""
from __future__ import annotations

import base64
import json
import logging
import mimetypes
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from imprint import (artifacts, core_memories, live_link, needs_you, person_notes, recordings, registry, schedule,
                     sync_pairs, tasks)
from imprint.page_reading import page_reading

# What the phone shows of a recording (ADR 0512); the audio stays a file.
RECORDING = ('id', 'title', 'status', 'started_at', 'duration', 'error', 'audio_bytes', 'transcript')


def devices():
    """Active paired devices by fingerprint, from the public pair fields:
    their name and whether they take recordings."""
    found = {}
    for pair in sync_pairs.pairs(public=True):
        peer = pair.get('peer') or {}
        if not (pair['enabled'] and pair['state'] == 'active' and peer.get('fingerprint')):
            continue
        device = found.setdefault(peer['fingerprint'], {'fingerprint': peer['fingerprint'],
                                                        'name': peer.get('hostname') or 'Paired device',
                                                        'recordings': False})
        device['recordings'] = device['recordings'] or pair.get('peer_recordings') is True
    return found


def recording_row(meta, known):
    """A recording with the device that transcribes it, and whether that
    device takes recordings, so the phone can say when it never will."""
    device = known.get(meta.get('transcribe_on') or '')
    return {**{key: meta.get(key) for key in RECORDING}, 'speakers': sorted((meta.get('speakers') or {}).values()),
            'transcriber': device['name'] if device else '', 'takes_recordings': bool(device and device['recordings'])}


def recording(recording_id):
    meta = recordings.get(recording_id)
    folder = recordings.root() / meta['id']
    names = meta.get('speakers') or {}
    parts = []
    if (folder / 'segments.json').exists():
        saved = json.loads((folder / 'segments.json').read_text(encoding='utf-8'))
        parts = [{'speaker': names.get(part['speaker'], part['speaker']), 'start': part['start'], 'text': part['text']}
                 for part in saved.get('entries', [])[:5000]]
    text = (folder / 'transcript.md').read_text(encoding='utf-8') if meta['transcript'] and not parts else ''
    return {**recording_row(meta, devices()), 'parts': parts, 'text': text}


def read(view, body, pairing):
    if view == 'status':
        pairs = [{'name': p['peer']['hostname'], 'workspace': p['remote_workspace'],
                  'last': p['last_sync'], 'error': p['last_error'], 'active': bool(p.get('activity'))}
                 for p in sync_pairs.pairs(public=True) if p['enabled'] and p['state'] == 'active']
        return {'pairs': pairs, 'pairing': pairing.state}
    if view == 'live':
        live_link.want()
        return live_link.peers()
    if view == 'board':
        return [{k: t[k] for k in ('id', 'project', 'title', 'status', 'priority')}
                for t in tasks.listing(workspace='default')]
    if view == 'needs':
        return needs_you.portable_rows('default')
    if view == 'task':
        task = tasks.get(body['id'])
        comments = [e['data']['text'] for e in tasks.history(task['id']) if e['kind'] == 'comment']
        return {**task, 'comments': comments, 'question': tasks.pending_question(task) or tasks.assumption(task)}
    if view == 'notes':
        return person_notes.list_notes(limit=100, offset=body.get('offset', 0), query=body.get('query', ''))
    if view == 'note':
        return person_notes.get(body['id'])
    if view == 'artifacts':
        return [{k: a[k] for k in ('id', 'kind', 'title', 'description')} for a in artifacts.listing()]
    if view == 'artifact':
        state, version, item, data = artifacts.read_file(body['id'], body.get('version'), body.get('path', ''))
        from imprint.artifacts.deck import every_file
        from imprint.artifacts.files import as_text
        image = item['type'].startswith('image/')
        return {'title': state['title'], 'version': version['id'], 'path': item['path'],
                'files': [f['path'] for f in every_file(version)], 'type': item['type'],
                'image': base64.b64encode(data).decode('ascii') if image else None,
                'text': None if image else as_text(data),
                'comments': [c['text'] for c in state['comments'] if c['version'] == version['id']]}
    if view == 'core':
        return core_memories.list_all()
    if view == 'skills':
        return registry.list_all()
    if view == 'skill':
        return registry.get(body['id'])
    if view == 'recordings':
        known = devices()
        return {'recordings': [recording_row(meta, known) for meta in recordings.list_all()[:100]],
                'devices': [device for device in known.values() if device['recordings']]}
    if view == 'recording':
        return recording(body['id'])
    if view == 'reminders':
        alerts = [{'entry': a['entry_id'], 'kind': a['kind'], 'title': a['title'], 'message': a['message'],
                   'when': a['when'], 'late': a['late']} for a in schedule.alerts()]
        upcoming = [{key: e[key] for key in ('id', 'kind', 'title', 'message', 'when', 'repeat')}
                    for e in schedule.list_entries('upcoming', 50)['entries']]
        return {'alerts': alerts, 'upcoming': upcoming}
    raise LookupError('Unknown view')


def change(action, body, pairing):
    if action == 'pair':
        pairing.start(body['code'])
        return
    if action == 'confirm':
        pairing.confirm(body['session'])
        return
    if action == 'cancel':
        pairing.cancel()
        return
    if action == 'create':
        tasks.create(body['title'], project=body['project'], description=body.get('description', ''))
    elif action == 'comment':
        tasks.comment(body['id'], body['text'])
        tasks.mark_user_read([c['id'] for c in tasks.user_inbox(mark=False) if c['task'] == body['id']])
    elif action == 'move':
        tasks.move(body['id'], tasks.status_ref(body['status']))
    elif action == 'question':
        tasks.answer(body['id'], body['text'], question=body['question'])
    elif action == 'dismiss':
        needs_you.dismiss(body['id'])
    elif action == 'save-note':
        if body.get('id'):
            person_notes.update(body['id'], revision=body['revision'], title=body['title'], body=body['body'], done=True)
        else:
            person_notes.create(body['body'], body['title'])
    elif action == 'artifact-comment':
        from imprint.artifacts import comments
        comments.add(body['id'], body['version'], body['text'])
    elif action == 'save-core':
        if body.get('id'):
            core_memories.update(body['id'], text=body['text'], version=body['version'])
        else:
            core_memories.add(body['text'])
    elif action == 'save-skill':
        if body.get('id'):
            item = registry.get(body['id'])
            if not item or item['origin'] == 'builtin' or item['hash'] != body['hash']:
                raise ValueError('This item is read-only or has changed. Open it again.')
            registry.update(item['id'], files={**item['files'], registry.MAIN[item['kind']]: body['text']})
        else:
            kind = body['kind']
            registry.create(kind, registry.compose(kind, body['name'], body['description'], body['text']))
    elif action == 'transcriber':
        recordings.leave_waiting(body['id'], body['fingerprint'])
    elif action == 'reminder':
        if body.get('action') == 'done':
            schedule.done(body['id'])
        elif body.get('action') == 'snooze':
            schedule.snooze(body['id'], 10)
        else:
            raise LookupError('Unknown reminder action')
    elif action != 'sync':
        raise LookupError('Unknown action')
    sync_pairs.request_exchange()


class Dashboard(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, assets, pairing):
        super().__init__(('127.0.0.1', 0), Handler)
        self.assets = assets
        self.pairing = pairing
        self.token = secrets.token_hex(32)
        self.host = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.host
        threading.Thread(target=self.serve_forever, args=(.1,), daemon=True).start()

    def url(self):
        return f'{self.origin}/satellite/#dashboard={self.token}'

    def close(self):
        self.token = None
        self.pairing.closed = True
        self.pairing.cancel()
        self.shutdown()
        self.server_close()


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        pass  # No addresses, contents or credentials in logcat.

    def reply(self, status, data=b'', mime='application/json'):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; font-src 'self'; connect-src 'self'; "
                         "img-src 'self' data:; frame-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlsplit(self.path).path
        if self.headers.get('Host') != self.server.host:
            return self.reply(403)
        if path == '/satellite/':
            path += 'index.html'
        elif not re.fullmatch(r'/_next/static/[-a-zA-Z0-9._/]+', path) or '..' in path:
            return self.reply(404)
        data = self.server.assets.read(path[1:])
        if data is None:
            return self.reply(404)
        self.reply(200, bytes(data), mimetypes.guess_type(path)[0] or 'application/octet-stream')

    def do_POST(self):
        server = self.server
        token = self.headers.get('X-Imprint-Dashboard', '')
        if (self.headers.get('Host') != server.host or self.headers.get('Origin') != server.origin
                or not server.token or not secrets.compare_digest(token.encode(), server.token.encode())):
            return self.reply(403)
        route = re.fullmatch(r'/api/satellite/(read|change)/([a-z-]+)', self.path)
        if not route:
            return self.reply(404)
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 2 * 1024 * 1024:
                return self.reply(413)
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict) or not server.token:
                return self.reply(400)
            if route[1] == 'read':
                with page_reading():
                    value = read(route[2], body, server.pairing)
            else:
                value = change(route[2], body, server.pairing)
            response = json.dumps(value).encode()
        except (ValueError, LookupError, TypeError, PermissionError) as error:
            return self.reply(400, json.dumps({'error': str(error)}).encode())
        except Exception as error:
            logging.error('Satellite request failed (%s)', type(error).__name__)
            return self.reply(500, b'{"error":"Could not open the local data. Try again."}')
        self.reply(200, response)
