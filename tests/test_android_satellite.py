"""The Android host's Python boundary with a disposable data folder."""

import asyncio
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import artifacts, config, live_link, sync_pairs, sync_ws, tasks

APP = Path(__file__).resolve().parents[1] / 'android/app/src/main/python'
with patch.object(sys, 'path', [str(APP), *sys.path]):
    import istaryo_satellite as app
    import satellite_http


class Assets:
    def read(self, path):
        return {'satellite/index.html': b'phone', '_next/static/a.js': b'code'}.get(path)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for setting in (patch.object(config, 'get_data_dir', return_value=self.root),
                        patch.dict(os.environ, IMPRINT_WORKSPACE='default', IMPRINT_SYNC_SATELLITE='true')):
            setting.start()
            self.addCleanup(setting.stop)
        self.server = app.open_dashboard(Assets())
        self.addCleanup(self.server.close)

    def request(self, path, body=None, **headers):
        client = http.client.HTTPConnection(self.server.host, timeout=5)
        try:
            auth = {'Origin': self.server.origin, 'X-Imprint-Dashboard': self.server.token}
            client.request('GET' if body is None else 'POST', path, None if body is None else json.dumps(body),
                           {**auth, **headers})
            response = client.getresponse()
            return response.status, response.read()
        finally:
            client.close()

    def api(self, path, **body):
        status, response = self.request('/api/satellite/' + path, body)
        self.assertEqual(status, 200, response)
        return json.loads(response)

    def test_only_the_phone_and_its_assets_are_served(self):
        self.assertEqual(self.request('/satellite/'), (200, b'phone'))
        self.assertEqual(self.request('/_next/static/a.js'), (200, b'code'))
        for path in ('/settings/', '/agents/', '/_next/static/../satellite/index.html', '/api/satellite/read/notes'):
            self.assertEqual(self.request(path)[0], 404)
        for headers in ({'Origin': 'http://example.org'}, {'Host': 'example.org'}, {'X-Imprint-Dashboard': ''}):
            self.assertEqual(self.request('/api/satellite/read/board', {}, **headers)[0], 403)
            self.assertEqual(self.request('/api/satellite/change/create', {'title': 'x', 'project': 'y'}, **headers)[0], 403)
        self.assertEqual(self.api('read/board'), [])
        other = app.open_dashboard(Assets())
        try:
            self.assertNotEqual(other.token, self.server.token)
        finally:
            other.close()

    def test_only_the_native_path_sends_confirmed_actions(self):
        with patch.object(live_link, 'call', return_value={'state': 'delivered'}) as send:
            for op in ('answer', 'message', 'stop'):
                payload = {'op': op, 'fingerprint': 'laptop', 'body': {'agent': 'a', 'prompt': 'p'}}
                self.assertEqual(self.request('/api/satellite/change/' + op, payload)[0], 400)
                send.assert_not_called()
                self.assertEqual(json.loads(app.confirmed_action(json.dumps(payload))), {'state': 'delivered'})
                send.assert_called_once_with('laptop', op, payload['body'])
                send.reset_mock()
            with self.assertRaises(ValueError):
                app.confirmed_action(json.dumps({'op': 'claim'}))
            send.assert_not_called()

    def test_board_comments_and_questions_work_from_the_local_store(self):
        self.api('change/create', title='Pick a title', project='field')
        task = self.api('read/board')[0]['id']
        agent = tasks.agent('s:test', name='Ada')
        tasks.comment(task, 'Need help', actor=agent, to=['user'])
        self.assertEqual(self.api('read/needs')[0]['task'], task)
        self.api('change/comment', id=task, text='Yes')
        self.assertEqual(self.api('read/needs'), [])
        self.assertEqual(self.api('read/task', id=task)['comments'], ['Need help', 'Yes'])
        tasks.block(task, 'Which title?', actor=agent, options=['Short', 'Long'], recommendation='Short',
                    category='decision')
        question = self.api('read/needs')[0]['question']
        self.api('change/question', id=task, question=question['id'], text='Long')
        self.assertIsNone(self.api('read/task', id=task)['blocked'])

    def test_local_editors_and_stale_note_rejection(self):
        self.api('change/save-note', title='Shopping', body='Oats')
        note = self.api('read/notes')['notes'][0]
        self.api('change/save-note', id=note['id'], revision=note['revision'], title='Shopping', body='Milk')
        status, _ = self.request('/api/satellite/change/save-note', {**note, 'body': 'Stale'})
        self.assertEqual(status, 400)
        self.assertEqual(self.api('read/note', id=note['id'])['body'], 'Milk')
        self.api('change/save-core', text='Write short sentences.')
        core = self.api('read/core')[0]
        self.api('change/save-core', id=core['id'], version=core['updated_at'], text='Write short paragraphs.')
        self.assertEqual(self.api('read/core')[0]['text'], 'Write short paragraphs.')
        self.api('change/save-skill', kind='persona', name='reader', description='A reader', text='Read carefully.')
        item = next(i for i in self.api('read/skills') if i['name'] == 'reader')
        self.assertIn('Read carefully.', self.api('read/skill', id=item['id'])['files']['PERSONA.md'])

    def test_artifact_comments_name_the_version_being_read(self):
        artifacts.create(title='Report', description='A short report. Read the draft.', files={'index.html': '<p>Draft</p>'},
                         entry='index.html')
        item = self.api('read/artifacts')[0]
        view = self.api('read/artifact', id=item['id'])
        self.assertIn('Draft', view['text'])
        self.api('change/artifact-comment', id=item['id'], version=view['version'], text='One more example')
        self.assertEqual(self.api('read/artifact', id=item['id'])['comments'], ['One more example'])

    def test_every_pair_write_uses_the_host_key_and_public_data_contains_neither_form(self):
        class Keys:
            def wrap(self, pair, secret):
                return 'wrapped-' + pair

            def unwrap(self, pair, wrapped):
                if wrapped != 'wrapped-' + pair:
                    raise ValueError('Wrong pair')
                return 'canary-secret'

        pair = sync_pairs.offer('default', {'fingerprint': 'abc', 'hostname': 'laptop'},
                                sync_ws.SyncPolicy.parse('both'), 'default', 'wss://example.org')
        pair['secret'] = 'canary-secret'
        with patch.object(sync_pairs, '_secret_store', Keys()):
            sync_pairs.save(pair)
            sync_pairs.request_exchange()
            self.assertEqual(sync_pairs.get(pair['id'])['secret'], 'canary-secret')
            with sqlite3.connect(self.root / 'sync-pairs.sqlite3') as db:
                row = db.execute('select body from pairs').fetchone()[0]
            db.close()
            self.assertNotIn('canary-secret', row)
            self.assertIn('wrapped_secret', row)
            for public in (self.api('read/status'), sync_pairs.pairs(public=True)):
                self.assertNotIn('secret', json.dumps(public))
                self.assertNotIn(pair['room'], json.dumps(public))
        with self.assertRaises(ValueError):
            sync_pairs.get(pair['id'])
        # A status poll can still read the public fields without the wrapping key.
        self.assertEqual(self.api('read/status')['pairs'][0]['name'], 'laptop')


class WorkerTests(unittest.TestCase):
    def test_periodic_and_foreground_share_one_watcher_until_both_finish(self):
        owner = app.Sync()
        runs = []

        async def watch():
            runs.append('start')
            try:
                await asyncio.Event().wait()
            finally:
                runs.append('stop')

        async def links(report):
            self.assertEqual(report(), {'agents': []})
            await asyncio.Event().wait()

        with patch.object(app, '_sync', owner), patch.object(sync_pairs, 'request_exchange', return_value=3), \
                patch.object(sync_pairs, 'run', watch), patch.object(live_link, 'run', links), \
                patch.object(sync_pairs, 'pairs', return_value=[]):
            app.foreground(True)
            try:
                thread = owner.thread
                app.periodic()
                self.assertIs(thread, owner.thread)
                self.assertTrue(thread.is_alive())
                self.assertEqual(owner.users, {'service'})
            finally:
                app.foreground(False)
            self.assertEqual(runs, ['start', 'stop'])
            self.assertFalse(thread.is_alive())


class PairTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_way_offer_stops_before_persistence(self):
        async def session(*args, **kwargs):
            yield {'type': 'plan', 'pull': True, 'push': False}
            self.fail('A one-way offer reached request_pair')

        with patch.object(sync_ws, 'receive_session', session):
            with self.assertRaisesRegex(ValueError, 'both directions'):
                await app.Pairing().join(('relay', 'room', 'pin'))

    async def test_explicit_approval_is_bound_to_the_session_before_a_two_way_pair(self):
        async def session(relay, room, pin, workspace, policy, remember):
            self.assertTrue(remember and policy.send and policy.receive)
            yield {'type': 'session', 'session_id': 'session'}
            yield {'type': 'confirm_push', 'hostname': 'laptop', 'fingerprint': 'peer'}
            approve.assert_called_once_with('session', 'accept')
            yield {'type': 'plan', 'pull': True, 'push': True}
            yield {'type': 'paired', 'pair_id': 'pair'}

        pairing = app.Pairing()
        with patch.object(sync_ws, 'receive_session', session), patch.object(sync_ws, 'submit_approval') as approve, \
                patch.object(sync_pairs, 'request_exchange') as exchange:
            job = asyncio.create_task(pairing.join(('relay', 'room', 'pin')))
            await asyncio.sleep(0)
            self.assertEqual(pairing.state['fingerprint'], 'peer')
            with self.assertRaises(ValueError):
                pairing.confirm('other')
            approve.assert_not_called()
            pairing.confirm('session')
            await asyncio.wait_for(job, 5)
            exchange.assert_called_once_with(['pair'])
