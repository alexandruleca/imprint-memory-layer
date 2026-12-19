"""The Android host's Python boundary with a disposable data folder."""

import asyncio
import http.client
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
import unittest.mock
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


class PhoneRecordingTests(unittest.TestCase):
    """The recorder's Python side and the upload of its audio to the laptop
    that transcribes it (ADRs 0512, 0518). ``phone`` and ``laptop`` are two
    data folders; the native recorder is replaced by writing to its path."""

    LAPTOP = 'laptopfingerprint1'

    def setUp(self):
        import contextvars
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.side = contextvars.ContextVar('device', default='phone')
        self.dirs = {side: Path(directory.name) / side for side in ('phone', 'laptop')}
        for patcher in (patch.object(config, 'get_data_dir', side_effect=lambda: self.dirs[self.side.get()]),
                        patch.dict(os.environ, IMPRINT_WORKSPACE='default', IMPRINT_SYNC_RECORDINGS='1'),
                        patch.object(sync_pairs, 'request_exchange', return_value=1.0)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.satellite = patch.dict(os.environ, IMPRINT_SYNC_SATELLITE='true')
        self.satellite.start()
        self.addCleanup(self.satellite.stop)

    def on_laptop(self, fn, *args):
        token = self.side.set('laptop')
        self.satellite.stop()
        try:
            return fn(*args)
        finally:
            self.satellite.start()
            self.side.reset(token)

    def pair(self, takes_recordings=True):
        sync_pairs.save({'id': 'pair-1', 'peer': {'fingerprint': self.LAPTOP, 'hostname': 'Laptop'},
                         'workspace': 'default', 'remote_workspace': 'team', 'state': 'active', 'enabled': True,
                         'last_seen': time.time(), 'peer_recordings': takes_recordings, 'direction': 'both',
                         'relay': 'wss://example.org', 'room': 'room', 'secret': 'secret', 'created_at': time.time()})

    def record(self, audio, title='Standup'):
        from imprint import recordings
        begun = json.loads(app.begin_recording(title, True))
        Path(begun['path']).write_bytes(audio)  # what MediaRecorder writes
        recordings.update(begun['id'], started_at=time.time() - 120)  # begun two minutes ago
        return begun

    def test_a_meeting_waits_for_the_laptop_and_its_audio_arrives_whole_after_the_network_drops(self):
        import hashlib
        from imprint import recording_sync, recordings
        self.pair()
        audio = os.urandom(5 * 1024 * 1024 + 123)
        begun = self.record(audio)
        self.assertEqual(recordings.get(begun['id'])['status'], 'recording')
        self.assertEqual(begun['limit'], 1024 * 1024 * 1024)
        # Nothing travels while it records.
        self.assertEqual(recording_sync.manifest(), {})
        ended = json.loads(app.end_recording(begun['id'], 61.5))
        self.assertEqual((ended['status'], ended['transcribe_on']), ('stopped', self.LAPTOP))
        sync_pairs.request_exchange.assert_called()
        rid = begun['id']

        def send(remote):
            planned = recording_sync.plan([rid, rid + '#audio'], remote)
            return planned, list(recording_sync.export(planned))

        planned, pieces = send({})
        self.assertEqual((planned, len(pieces)), ([f'{rid}@0'], 6))
        with patch.object(recordings, 'own_fingerprint', return_value=self.LAPTOP), \
                patch.object(recordings, '_transcription_queued', return_value=False), \
                patch('imprint.queue.submit', return_value={'job_id': 'j1', 'merged': False}) as submit:
            # The connection drops after two pieces: the laptop keeps them.
            self.assertEqual(self.on_laptop(recording_sync.import_records, pieces[:2]), {'completed': 0, 'skipped': 0})
            held = self.on_laptop(recording_sync.manifest)
            self.assertEqual(held, {rid + '#part': float(2 * recording_sync.PIECE)})
            planned, pieces = send(held)
            self.assertEqual((planned, len(pieces)), ([f'{rid}@{2 * recording_sync.PIECE}'], 4))
            self.assertEqual(self.on_laptop(recording_sync.import_records, pieces), {'completed': 1, 'skipped': 0})
        arrived = self.dirs['laptop'] / 'recordings' / rid / 'audio.webm'
        self.assertEqual(arrived.stat().st_size, len(audio))
        self.assertEqual(hashlib.sha256(arrived.read_bytes()).hexdigest(), hashlib.sha256(audio).hexdigest())
        # Named here, so the laptop transcribes it, in the workspace its pair calls it.
        submit.assert_called_once_with('transcribe-recording', {'id': rid})
        meta = self.on_laptop(recordings.get, rid)
        self.assertEqual((meta['status'], meta['transcribe_on'], meta['duration']), ('stopped', self.LAPTOP, 61.5))

    def test_a_recording_needs_consent_and_one_without_audio_is_removed(self):
        from imprint import recordings
        with self.assertRaises(ValueError):
            app.begin_recording('Standup', False)
        begun = self.record(b'')
        self.assertIn('Nothing was recorded', json.loads(app.end_recording(begun['id'], 3))['error'])
        self.assertEqual(recordings.list_all(), [])

    def test_recordings_left_by_a_stopped_process_keep_their_audio(self):
        from imprint import recordings
        self.pair()
        kept, empty = self.record(b'opus' * 100), self.record(b'')
        os.utime(kept['path'], (time.time(), recordings.get(kept['id'])['started_at'] + 42))
        app.finish_orphans()
        meta = recordings.get(kept['id'])
        self.assertEqual((meta['status'], meta['duration'], meta['transcribe_on']), ('stopped', 42.0, self.LAPTOP))
        self.assertEqual([m['id'] for m in recordings.list_all()], [kept['id']])

    def test_the_phone_says_who_transcribes_and_shows_the_transcript_by_speaker(self):
        from imprint import recordings
        self.pair(takes_recordings=False)
        begun = self.record(b'opus')
        app.end_recording(begun['id'], 3)
        server = app.open_dashboard(Assets())
        self.addCleanup(server.close)
        body = {'recordings': [], 'devices': []}
        body.update(satellite_http.read('recordings', {}, server.pairing))
        row = body['recordings'][0]
        # Named, but the laptop does not take recordings: the page says so.
        self.assertEqual((row['transcriber'], row['takes_recordings'], body['devices']), ('', False, []))
        recordings.leave_waiting(begun['id'], self.LAPTOP)
        self.pair()
        row = satellite_http.read('recordings', {}, server.pairing)['recordings'][0]
        self.assertEqual((row['transcriber'], row['takes_recordings']), ('Laptop', True))
        folder = recordings.root() / begun['id']
        (folder / 'segments.json').write_text(json.dumps({'entries': [
            {'speaker': 'mic-1', 'start': 0.5, 'end': 2.0, 'text': 'Morning.'},
            {'speaker': 'mic-2', 'start': 2.5, 'end': 4.0, 'text': 'Ship it today?'}]}), encoding='utf-8')
        (folder / 'transcript.md').write_text('# Standup\n', encoding='utf-8')
        recordings.update(begun['id'], status='ready', speakers={'mic-1': 'You', 'mic-2': 'Speaker 2'})
        detail = satellite_http.read('recording', {'id': begun['id']}, server.pairing)
        self.assertEqual(detail['speakers'], ['Speaker 2', 'You'])
        self.assertEqual([(p['speaker'], p['text']) for p in detail['parts']],
                         [('You', 'Morning.'), ('Speaker 2', 'Ship it today?')])
        with self.assertRaises(KeyError):
            satellite_http.read('recording', {'id': '../x'}, server.pairing)


class PhoneAlarmTests(unittest.TestCase):
    """Reminders from the laptop ring on the phone, and done or snoozed there
    reaches the other devices (ADRs 0513, 0519)."""

    def setUp(self):
        from imprint import schedule
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = 1_900_000_000.0
        for setting in (patch.object(config, 'get_data_dir', return_value=self.root),
                        patch.dict(os.environ, IMPRINT_WORKSPACE='default', IMPRINT_SYNC_SATELLITE='true'),
                        patch.object(schedule, '_now', lambda: self.now),
                        patch.object(schedule, '_device', return_value='phonefingerprint'),
                        patch.object(sync_pairs, 'request_exchange', return_value=1.0)):
            setting.start()
            self.addCleanup(setting.stop)
        self.addCleanup(schedule.attach, None)

    def from_laptop(self, kind='reminder', due=None, **fields):
        """An entry the laptop created, as its sync sends it."""
        import uuid
        from imprint import schedule
        entry = {'id': uuid.uuid4().hex, 'kind': kind, 'title': 'Call the bank', 'message': '',
                 'due_at': due or self.now + 600, 'timezone': 'UTC', 'recurrence': None, 'workspace': '',
                 'payload': {'command': 'refresh-urls'} if kind == 'job' else {}, 'status': 'scheduled',
                 'created_by': 'dashboard', 'created_at': self.now - 60, 'updated_at': self.now - 60,
                 'last_fired_at': None, 'snoozed_until': None, 'ended_at': None, 'changed_at': self.now - 60,
                 'created_on': 'laptopfingerprint', **fields}
        self.assertEqual(schedule.import_records([entry])['inserted'], 1)
        return entry

    def test_a_reminder_from_the_laptop_rings_once_and_done_on_the_phone_travels_as_done(self):
        from imprint import schedule
        host = unittest.mock.Mock()
        schedule.attach(app._Alarms(host))
        entry = self.from_laptop()
        host.changed.assert_called()  # the synced entry sets the alarm
        state = json.loads(app.alarms())
        self.assertEqual((state['next'], state['alerts']), (int((self.now + 600) * 1000), []))
        self.now += 601
        state = json.loads(app.alarms(fire=True))
        self.assertEqual([(a['entry'], a['title'], a['snooze'], a['new']) for a in state['alerts']],
                         [(entry['id'], 'Call the bank', True, True)])
        self.assertIsNone(state['next'])
        # Read again, say after the next exchange: it is not notified twice.
        self.assertFalse(json.loads(app.alarms(fire=True))['alerts'][0]['new'])
        state = json.loads(app.alert_action(entry['id'], 'done'))
        self.assertEqual(state['alerts'], [])
        sync_pairs.request_exchange.assert_called()
        done = [r for r in schedule.export(schedule.manifest()) if r.get('entry_id') == entry['id']]
        self.assertEqual([r['state'] for r in done], ['done'])
        self.assertEqual(schedule.get(entry['id'])['status'], 'done')
        # A second tap, or a laptop that marked it done first, changes nothing.
        self.assertEqual(json.loads(app.alert_action(entry['id'], 'done'))['alerts'], [])

    def test_a_snoozed_alert_sets_the_alarm_and_rings_again(self):
        entry = self.from_laptop(due=self.now - 5)
        state = json.loads(app.alarms(fire=True))
        self.assertTrue(state['alerts'][0]['new'])
        state = json.loads(app.alert_action(entry['id'], 'snooze'))
        self.assertEqual((state['alerts'], state['next']), ([], int((self.now + 600) * 1000)))
        self.now += 600
        state = json.loads(app.alarms(fire=True))
        self.assertEqual([(a['entry'], a['new']) for a in state['alerts']], [(entry['id'], True)])

    def test_a_reminder_that_came_due_while_the_phone_was_off_rings_late(self):
        self.from_laptop(due=self.now - 3600)
        state = json.loads(app.alarms())
        self.assertLessEqual(state['next'], self.now * 1000)  # the alarm fires at once
        self.assertTrue(json.loads(app.alarms(fire=True))['alerts'][0]['text'].startswith('Was due '))

    def test_a_job_another_device_runs_never_rings_here(self):
        self.from_laptop(kind='job', due=self.now - 5)
        self.assertIsNone(json.loads(app.alarms())['next'])
        self.assertEqual(json.loads(app.alarms(fire=True))['alerts'], [])

    def test_the_reminders_page_lists_alerts_and_marks_them_done(self):
        server = app.open_dashboard(Assets())
        self.addCleanup(server.close)
        entry = self.from_laptop(due=self.now - 5)
        app.alarms(fire=True)
        listed = satellite_http.read('reminders', {}, server.pairing)
        self.assertEqual([a['entry'] for a in listed['alerts']], [entry['id']])
        satellite_http.change('reminder', {'id': entry['id'], 'action': 'done'}, server.pairing)
        self.assertEqual(satellite_http.read('reminders', {}, server.pairing)['alerts'], [])
        with self.assertRaises(LookupError):
            satellite_http.change('reminder', {'id': entry['id'], 'action': 'later'}, server.pairing)
