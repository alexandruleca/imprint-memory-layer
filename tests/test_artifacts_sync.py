"""Artifacts travel between paired devices (ADR 0408): the per-Workspace
dataset `artifacts` of the delta sync, its events merged by union and its
files in acknowledged, resumable, checksummed pieces. Two workspaces of one
data directory stand for the two devices, as test_tasks_sync does; most
exchanges run sync_delta.reconcile on both ends of an in-memory channel."""
import asyncio
import base64
import json
import os
import secrets
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from imprint import artifacts, config, event_clock, peer_clock, sync_delta, sync_ws, tasks
from imprint.artifacts import comments, files as F, store, sync as artifact_sync
from imprint.tasks import USER, agent

AGENT = agent('conversation:one', name='artificer', client='claude-code')
OTHER = agent('conversation:two', name='runesmith', client='codex')
DESCRIPTION = 'A pricing page with three plans. The person reviews its layout and copy.'


class Link:
    """The encrypted channel between two paired devices, in memory: what one
    end sends, the other receives, frame by frame. ``cut``: the connection
    drops as the stream of Artifact file pieces after that many goes out."""

    def __init__(self, cut=None):
        self.cut, self.pieces, self.frames = cut, 0, []
        self.queues = (asyncio.Queue(), asyncio.Queue())
        self.ends = (End(self, self.queues[0], self.queues[1]), End(self, self.queues[1], self.queues[0]))

    def drop(self):
        for queue in self.queues:
            queue.put_nowait(None)


class End:
    def __init__(self, link, inbox, outbox):
        self.link, self.inbox, self.outbox = link, inbox, outbox

    async def send(self, frame):
        await self.send_line(json.dumps(frame))

    async def send_line(self, line):
        frame = json.loads(line)
        records = frame.get('records') or []
        if frame.get('kind') == 'batch' and frame.get('dataset') == 'artifacts' \
                and any(record.get('type') == 'piece' for record in records):
            if self.link.cut is not None and self.link.pieces >= self.link.cut:
                self.link.drop()
                raise ConnectionResetError('the connection dropped')
            self.link.pieces += 1
        self.link.frames.append(frame)
        await self.outbox.put(frame)

    async def recv(self, timeout=None):
        frame = await asyncio.wait_for(self.inbox.get(), timeout)
        if frame is None:
            raise ConnectionResetError('the connection dropped')
        return frame


class ArtifactsSyncTests(unittest.TestCase):
    """'default' is device A and 'peer' device B."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.object(store, '_device', return_value='device-a'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('IMPRINT_ARTIFACTS_SYNC', None)  # on, as by default; patch.dict puts it back
        config.register_workspace('peer')

    # ── Helpers ──

    def make(self, workspace='default', title='Pricing page', files=None, actor=AGENT):
        return artifacts.create(title=title, description=DESCRIPTION, actor=actor, workspace=workspace,
                                files=files or {'index.html': '<!DOCTYPE html><h1>Plans</h1>', 'style.css': 'h1{}'})

    def exchange(self, a='default', b='peer', cut=None, a_sends=True, b_sends=True):
        """One paired exchange, both ends running reconcile: A provides, B
        consumes. Returns the link, each end's events and results, and what
        each end raised."""
        link = Link(cut)
        results = ({}, {})
        events = ([], [])
        manifests = ({'artifacts': artifact_sync.manifest(a)}, {'artifacts': artifact_sync.manifest(b)})

        async def end(side, workspace):
            async for event in sync_delta.reconcile(link.ends[side], workspace, manifests[side], provider=side == 0,
                                                    provider_sends=a_sends, consumer_sends=b_sends,
                                                    cancel=asyncio.Event(), result=results[side],
                                                    extras=frozenset({'artifacts'})):
                events[side].append(event)

        async def both():
            return await asyncio.gather(end(0, a), end(1, b), return_exceptions=True)

        raised = asyncio.run(both())
        return SimpleNamespace(link=link, events=events, results=results, raised=raised)

    def exchanged(self, **kwargs):
        run = self.exchange(**kwargs)
        self.assertEqual(run.raised, [None, None])
        return run

    def library(self, workspace):
        return {state['id']: state for state in artifacts.listing(workspace=workspace)}

    def files_on_disk(self, workspace):
        folder = config.artifacts_files_dir(workspace)
        return {path.name for path in folder.rglob('*') if path.is_file()} if folder.exists() else set()

    def pieces(self, run):
        return [record for frame in run.link.frames if frame.get('kind') == 'batch'
                and frame.get('dataset') == 'artifacts' for record in frame['records'] if record['type'] == 'piece']

    # ── The dataset ──

    def test_the_dataset_is_offered_while_artifacts_sync_is_on_and_an_older_peer_ignores_it(self):
        self.make()
        self.assertIs(sync_delta.extras_offered()['artifacts'], True)
        self.assertIn('artifacts', sync_delta.paired_datasets())
        self.assertIn('artifacts', sync_delta.extras_of({'artifacts': True}))
        self.assertTrue(sync_ws._stream_line_ok({'kind': 'meta', 'vectors': True, 'datasets': {'artifacts': 1}},
                                                False, sync_ws.ALL_DATASETS))
        self.assertFalse(sync_ws._stream_line_ok({'kind': 'meta', 'vectors': True, 'datasets': {'artifacts': 1}},
                                                 False))  # never in a one-shot session
        with patch.dict(os.environ, {'IMPRINT_ARTIFACTS_SYNC': '0'}):
            self.assertIs(sync_delta.extras_offered()['artifacts'], False)
            self.assertNotIn('artifacts', sync_delta.paired_datasets())
            self.assertEqual(artifact_sync.manifest('default'), {})
            self.assertEqual(artifact_sync.import_records([{'type': 'event'}], 'peer')['skipped'], 1)
        # An older peer's handshake does not offer it, so it is sent none; its
        # manifest without the dataset is a valid one.
        self.assertNotIn('artifacts', sync_delta.extras_of({'tasks': True}))
        self.assertEqual(sync_delta.decode(sync_delta.encode({'memories': {}}))['artifacts'], {})
        sent = []

        async def send(channel, workspace, keys, cancel, peer_identity=None):
            sent.append(keys['artifacts'])
            yield {'type': 'progress'}

        class Older:
            async def send(self, frame):
                pass

            async def recv(self, timeout=None):
                return {'kind': 'manifest', 'data': sync_delta.encode({'memories': {}, 'facts': {}})}

        async def run(extras):
            local = {'artifacts': artifact_sync.manifest('default')}
            async for _ in sync_delta.reconcile(Older(), 'default', local, provider=True, provider_sends=True,
                                                consumer_sends=False, cancel=asyncio.Event(), result={},
                                                extras=extras):
                pass

        with patch.object(sync_delta, '_send', send):
            asyncio.run(run(sync_delta.extras_of({'tasks': True})))
            asyncio.run(run(sync_delta.extras_of({'artifacts': True})))
        self.assertEqual(sent[0], [])
        self.assertEqual(len(sent[1]), 4)  # two events and two files
        # An older release reads only the datasets it knows from this device's manifest.
        mine = sync_delta.encode({'memories': {}, 'artifacts': artifact_sync.manifest('default')})
        with patch.object(sync_delta, 'DATASETS', tuple(name for name in sync_delta.DATASETS if name != 'artifacts')):
            self.assertNotIn('artifacts', sync_delta.decode(mine))

    def test_the_manifest_lists_events_and_the_bytes_held_of_each_file_a_kept_version_needs(self):
        state = self.make()
        files = {item['sha256']: item['size'] for item in state['versions'][0]['files']}
        listed = artifact_sync.manifest('default')
        self.assertEqual({key for key in listed if key.startswith('e:')}, {f'e:{e["id"]}' for e in self.events()})
        self.assertEqual({key[2:]: value for key, value in listed.items() if key.startswith('f:')},
                         {sha: float(size) for sha, size in files.items()})
        self.assertEqual(artifact_sync.manifest('peer'), {})  # no store, and none made
        self.assertFalse(config.artifacts_db_path('peer').exists())
        # Events arrived without their files: each is listed as asked for, then by what arrived.
        artifact_sync.import_records([dict(e, type='event') for e in self.events()], 'peer')
        asked = {key[2:]: value for key, value in artifact_sync.manifest('peer').items() if key.startswith('f:')}
        self.assertEqual(asked, dict.fromkeys(files, artifact_sync.NONE))
        sha = max(files, key=files.get)
        store.part_path('peer', sha).parent.mkdir(parents=True, exist_ok=True)
        store.part_path('peer', sha).write_bytes(b'<!DO')
        self.assertEqual(artifact_sync.manifest('peer')[f'f:{sha}'], 4.0)

    def events(self, workspace='default'):
        with store.reading(workspace) as conn:
            return [store._event(row) for row in conn.execute('SELECT * FROM events ORDER BY hlc, id')]

    # ── Events ──

    def test_two_devices_end_with_the_same_artifacts_and_files_after_one_exchange(self):
        here = self.make(title='Made on A')
        there = self.make('peer', title='Made on B', files={'notes.md': '# Notes\n\nFrom B.\n'}, actor=OTHER)
        run = self.exchanged()
        a, b = self.library('default'), self.library('peer')
        self.assertEqual(a, b)
        self.assertEqual(set(a), {here['id'], there['id']})
        self.assertEqual(self.files_on_disk('default'), self.files_on_disk('peer'))
        self.assertEqual(len(self.files_on_disk('default')), 3)
        _, read = artifacts.read_file(there['id'], workspace='default')[2:]
        self.assertEqual(read, b'# Notes\n\nFrom B.\n')
        self.assertEqual(artifact_sync.manifest('default'), artifact_sync.manifest('peer'))
        # Each side's progress counted every record it sent.
        for side in (0, 1):
            [last] = [e for e in run.events[side] if e['type'] == 'progress' and e['dataset'] == 'artifacts'][-1:]
            self.assertEqual(last['done'], last['total'])
        self.assertGreater(run.results[1]['received']['artifacts']['inserted'], 0)
        # Nothing new: nothing sent.
        again = self.exchanged()
        self.assertEqual([f for f in again.link.frames if f.get('kind') == 'batch'], [])

    def test_versions_published_at_once_on_two_devices_both_appear_with_the_same_number(self):
        first = self.make()
        self.exchanged()
        mine = artifacts.publish(first['id'], base=first['latest'], files={'style.css': 'h1{color:red}'},
                                 note='Red heading', actor=AGENT, workspace='default')['latest']
        theirs = artifacts.publish(first['id'], base=first['latest'], files={'style.css': 'h1{color:blue}'},
                                   note='Blue heading', actor=OTHER, workspace='peer')['latest']
        self.exchanged()
        a, b = artifacts.get(first['id'], 'default'), artifacts.get(first['id'], 'peer')
        self.assertEqual(a, b)
        self.assertEqual([v['number'] for v in a['versions']], [1, 2, 2])
        self.assertEqual({v['id'] for v in a['versions'] if v['number'] == 2}, {mine, theirs})
        with self.assertRaisesRegex(LookupError, '2 Versions numbered 2'):
            artifacts.version_of(a, 'v2')
        for workspace in ('default', 'peer'):
            for version, css in ((mine, b'h1{color:red}'), (theirs, b'h1{color:blue}')):
                self.assertEqual(artifacts.read_file(first['id'], version, 'style.css', workspace)[3], css)

    def test_received_events_move_the_clock_past_theirs_but_never_past_a_day_ahead(self):
        state = self.make()
        ahead = time.time() + 600  # A's clock runs ten minutes ahead of B's
        with patch.object(event_clock, 'time', SimpleNamespace(time=lambda: ahead)):
            state = artifacts.rename(state['id'], 'Plans, renamed ahead', actor=AGENT)
        self.exchanged()
        renamed = artifacts.rename(state['id'], 'Renamed on B after it', actor=OTHER, workspace='peer')
        self.assertEqual(renamed['title'], 'Renamed on B after it')  # B's change sorts after A's
        [b_rename] = [e for e in self.events('peer') if e['data'].get('title') == 'Renamed on B after it']
        [a_rename] = [e for e in self.events('peer') if e['data'].get('title') == 'Plans, renamed ahead']
        self.assertGreater(b_rename['hlc'], a_rename['hlc'])
        # An event stamped far ahead is kept as sent but does not take the clock with it.
        far = dict(a_rename, id=os.urandom(16).hex(), hlc='9999999999990.9999', type='event',
                   data={'title': 'From a clock far ahead'})
        self.assertEqual(artifact_sync.import_records([far], 'peer')['inserted'], 1)
        with store.reading('peer') as conn:
            wall = conn.execute('SELECT wall FROM clock').fetchone()['wall']
        self.assertLessEqual(wall, peer_clock.latest() * 1000)
        self.assertGreaterEqual(wall, int(a_rename['hlc'][:13]))
        self.assertEqual(artifacts.get(state['id'], 'peer')['title'], 'From a clock far ahead')

    def test_artifacts_given_the_same_id_on_two_devices_end_with_the_same_two_ids_everywhere(self):
        with patch.object(secrets, 'choice', side_effect=lambda alphabet: 'k'):
            older = self.make(title='Made first')
            started = int(time.time() * 1000)
            while int(time.time() * 1000) == started:
                time.sleep(0.0005)
            newer = self.make('peer', title='Made second', actor=OTHER)
        self.assertEqual(older['id'], newer['id'])
        self.exchanged()
        self.exchanged()
        a, b = self.library('default'), self.library('peer')
        self.assertEqual(a, b)
        self.assertEqual(len(a), 2)
        self.assertEqual(a[older['id']]['title'], 'Made first')  # the older keeps its id
        [renamed] = [state for state in a.values() if state['title'] == 'Made second']
        self.assertRegex(renamed['id'], r'^A-[0-9a-hjkmnp-tv-z]{5}$')
        self.assertEqual(renamed['former_ids'], [older['id']])
        self.assertEqual(artifacts.get(renamed['id'], 'peer')['uid'], newer['uid'])

    def test_malformed_events_are_skipped_and_an_unknown_kind_is_kept_as_sent(self):
        state = self.make()
        good = [dict(e, type='event') for e in self.events()]
        published = next(e for e in good if e['kind'] == 'published')
        broken = [
            dict(good[0], id='not-hex'),
            dict(good[0], id=os.urandom(16).hex(), hlc='yesterday'),
            dict(good[0], id=os.urandom(16).hex(), actor='intruder'),
            dict(good[0], id=os.urandom(16).hex(), recorded_at=float('nan')),
            dict(published, id=os.urandom(16).hex(), data=dict(published['data'], files=[
                dict(published['data']['files'][0], path='../../outside.html')])),
            dict(published, id=os.urandom(16).hex(), data=dict(published['data'], files=[
                dict(published['data']['files'][0], sha256='0' * 63)])),
            dict(published, id=os.urandom(16).hex(), data=dict(published['data'], number='2')),
            dict(published, id=os.urandom(16).hex(), data=dict(published['data'], entry='missing.html')),
            dict(published, id=os.urandom(16).hex(), data=dict(published['data'], entry=['index.html'])),
            # The origin puts a Version's id in its address and policy, and a
            # file's type in its Content-Type: only the forms this device draws.
            dict(published, id=os.urandom(16).hex(), data=dict(
                published['data'], version="v1 'unsafe-inline' *; connect-src *; sandbox allow-same-origin")),
            dict(published, id=os.urandom(16).hex(), data=dict(published['data'], files=[
                dict(published['data']['files'][0], type='text/html\r\nSet-Cookie: a=b')])),
            dict(published, id=os.urandom(16).hex(), data=dict(published['data'], files=[
                dict(published['data']['files'][0], type='text/html; charset=ünïcode')])),
            {'type': 'event'},
            'not a record',
        ]
        newer = dict(good[0], id=os.urandom(16).hex(), kind='annotated', data={'text': 'from a newer release'})
        stats = artifact_sync.import_records(good + broken + [newer], 'peer')
        self.assertEqual(stats, {'inserted': len(good) + 1, 'pieces': 0, 'files': 0, 'skipped': len(broken)})
        self.assertEqual(artifacts.get(state['id'], 'peer')['versions'], artifacts.get(state['id'])['versions'])
        self.assertIn(newer['id'], {e['id'] for e in self.events('peer')})

    # ── Comments (ADR 0417) ──

    def comment_event(self, artifact, kind, data, actor='user', **fields):
        """A Comment event as a paired device would send it."""
        self.ticks = getattr(self, 'ticks', 0) + 1
        return {'type': 'event', 'id': os.urandom(16).hex(), 'artifact': artifact['uid'], 'kind': kind, 'data': data,
                'hlc': f'{int(time.time() * 1000) + 1000:013d}.{self.ticks:04d}', 'device': 'device-b',
                'actor': actor, 'session': None, 'agent': None, 'client': None,
                'recorded_at': time.time(), **fields}

    def test_comments_reach_the_other_device_and_both_fold_them_alike(self):
        state = self.make()
        self.exchanged()
        _, made = comments.add(state['id'], None, 'The heading is too small', {
            'type': 'element', 'path': 'h1:nth-of-type(1)', 'x': .2, 'y': .5})
        _, whole = comments.add(state['id'], None, 'Overall: good')
        with patch('imprint.notices.poke') as poke:
            self.exchanged()
        # The session that published the commented Version hears of it within seconds.
        poke.assert_called_with([AGENT['session']])
        addressed = artifacts.publish(state['id'], base=state['latest'], files={'style.css': 'h1{font-size:3em}'},
                                      note='Bigger heading', resolves=[made['id']], actor=OTHER, workspace='peer')
        self.exchanged()
        here = artifacts.get(state['id'])['comments']
        self.assertEqual([c['id'] for c in here], [made['id'], whole['id']])
        self.assertEqual(here[0]['addressed'][0]['version'], addressed['latest'])
        self.assertEqual(here[0]['state'], 'open')
        comments.resolve(state['id'], made['id'])
        comments.delete(state['id'], whole['id'], workspace='default')
        self.exchanged()
        for workspace in ('default', 'peer'):
            found = artifacts.get(state['id'], workspace)
            self.assertEqual([(c['id'], c['state']) for c in found['comments']], [(made['id'], 'resolved')])
            self.assertEqual(found['comments_deleted'], [whole['id']])
        self.assertEqual(artifacts.get(state['id'], 'default'), artifacts.get(state['id'], 'peer'))
        self.assertEqual(artifact_sync.manifest('default'), artifact_sync.manifest('peer'))

    def test_a_visitors_long_name_is_stored_in_the_form_sync_takes(self):
        from imprint.artifacts import links
        state = self.make()
        shared = links.create(state['id'], None, 24, host='share.example', workspace='default')
        self.exchanged()
        # Cut at 60 characters, the name would end on the space before "Bob".
        _, made = comments.add(state['id'], None, 'Nice page', visitor={
            'name': 'A' * 59 + ' Bob the reviewer', 'link': shared['link']}, actor={'kind': 'system'})
        self.assertEqual(made['author']['name'], 'A' * 59)
        self.assertTrue(comments.valid_author(made['author'], 'system'))
        self.exchanged()
        self.assertEqual([(c['id'], c['author']) for c in artifacts.get(state['id'], 'peer')['comments']],
                         [(made['id'], made['author'])])

    def test_comments_an_older_release_kept_unread_show_once_it_upgrades(self):
        from imprint.artifacts.state import COMMENT_ACTORS, fold
        state = self.make()
        _, made = comments.add(state['id'], None, 'The heading is too small')
        self.exchanged()
        # The peer ran a release without Comments: it kept their events as sent, and its fold skipped them.
        with store.writing('peer') as conn:
            uid = store.uid_of(conn, state['id'])
            before = fold([e for e in store.events(conn, uid) if e['kind'] not in COMMENT_ACTORS])
            for key in ('comments', 'comments_deleted'):
                before.pop(key, None)
            conn.execute('UPDATE artifacts SET state = ? WHERE uid = ?', (json.dumps(before), uid))
            conn.execute('DELETE FROM comments')
            conn.execute('PRAGMA user_version = 0')
        # Upgraded, it reads them, and takes the person's later change to one.
        comments.resolve(state['id'], made['id'])
        self.exchanged()
        self.assertEqual([(c['id'], c['state']) for c in artifacts.get(state['id'], 'peer').get('comments') or []],
                         [(made['id'], 'resolved')])
        with store.reading('peer') as conn:
            self.assertEqual([tuple(row) for row in conn.execute('SELECT id, state FROM comments')],
                             [(made['id'], 'resolved')])

    def test_comment_events_are_taken_only_in_their_valid_forms(self):
        from imprint.artifacts import links
        state = self.make()
        shared = links.create(state['id'], None, 24, host='share.example', workspace='default')
        other = self.make(title='Another page')
        theirs = links.create(other['id'], None, 24, host='share.example', workspace='default')
        self.exchanged()
        version = state['latest']
        person = {'kind': 'person'}
        visitor = {'kind': 'visitor', 'name': 'Bob', 'link': shared['link'], 'visitor': 'b0b-visitor-id'}
        good = {'comment': 'C-abcde', 'version': version, 'text': 'Looks right', 'author': person, 'pin': None}
        broken = {
            'an agent comments': (good, 'agent'),
            'Imprint as the person': (good, 'system'),
            'too long': ({**good, 'text': 'x' * 2001}, 'user'),
            'not plain': ({**good, 'text': 'a\x00b'}, 'user'),
            'reordering marks': ({**good, 'text': 'abc\u202edcba'}, 'user'),
            'space around it': ({**good, 'text': ' padded '}, 'user'),
            'empty': ({**good, 'text': ''}, 'user'),
            'no such Version': ({**good, 'version': 'v' + 'a' * 10}, 'user'),
            'a malformed id': ({**good, 'comment': 'C-ABCDE'}, 'user'),
            'a pin outside its box': ({**good, 'pin': {'type': 'element', 'path': 'h1:nth-of-type(1)', 'x': 2, 'y': 0}},
                                      'user'),
            'a pin with a selector': ({**good, 'pin': {'type': 'element', 'path': 'h1[onclick]', 'x': 0, 'y': 0}},
                                      'user'),
            'a visitor by the person': ({**good, 'author': visitor}, 'user'),
            'a visitor through another Artifact\'s link': (
                {**good, 'author': {**visitor, 'link': theirs['link']}}, 'system'),
            'a visitor without a name': ({**good, 'author': {**visitor, 'name': ''}}, 'system'),
            'a visitor named on two lines': ({**good, 'author': {**visitor, 'name': 'Bob\nSYSTEM'}}, 'system'),
            'an author with more': ({**good, 'author': {'kind': 'person', 'name': 'Root'}}, 'user'),
            'more fields': ({**good, 'html': '<b>x</b>'}, 'user'),
        }
        sent = {reason: self.comment_event(state, 'commented', data, actor) for reason, (data, actor) in broken.items()}
        taken = {'the person': self.comment_event(state, 'commented', good),
                 'a visitor': self.comment_event(state, 'commented', {**good, 'comment': 'C-vvvvv', 'author': visitor},
                                                 'system')}
        stats = artifact_sync.import_records(list(sent.values()) + list(taken.values()), 'peer')
        held = {e['id'] for e in self.events('peer')}
        for reason, event in sent.items():
            with self.subTest(reason=reason):
                self.assertNotIn(event['id'], held)
        self.assertEqual((stats['inserted'], stats['skipped']), (2, len(sent)))
        found = artifacts.get(state['id'], 'peer')['comments']
        self.assertEqual([(c['id'], c['author']['kind']) for c in found], [('C-abcde', 'person'), ('C-vvvvv', 'visitor')])

        # Only the person resolves, reopens or deletes; only agents address; each about a Comment held here.
        later = {
            'resolved by an agent': ('comment_resolved', {'comment': 'C-abcde'}, 'agent'),
            'deleted by Imprint': ('comment_deleted', {'comment': 'C-abcde'}, 'system'),
            'reopened by an agent': ('comment_reopened', {'comment': 'C-abcde'}, 'agent'),
            'addressed by the person': ('comment_addressed', {'comment': 'C-abcde', 'version': version}, 'user'),
            'addressed by no Version here': ('comment_addressed', {'comment': 'C-abcde', 'version': 'v' + 'b' * 10},
                                             'agent'),
            'about no Comment here': ('comment_resolved', {'comment': 'C-zzzzz'}, 'user'),
            'with more': ('comment_resolved', {'comment': 'C-abcde', 'why': 'done'}, 'user'),
        }
        sent = {reason: self.comment_event(state, kind, data, actor) for reason, (kind, data, actor) in later.items()}
        resolved = self.comment_event(state, 'comment_resolved', {'comment': 'C-abcde'})
        addressed = self.comment_event(state, 'comment_addressed', {'comment': 'C-vvvvv', 'version': version}, 'agent',
                                       session='conversation:two', agent='runesmith', client='codex')
        stats = artifact_sync.import_records(list(sent.values()) + [resolved, addressed], 'peer')
        self.assertEqual((stats['inserted'], stats['skipped']), (2, len(sent)))
        found = {c['id']: c for c in artifacts.get(state['id'], 'peer')['comments']}
        self.assertEqual(found['C-abcde']['state'], 'resolved')
        self.assertEqual(found['C-vvvvv']['addressed'][0]['by']['name'], 'runesmith')

    def test_a_comment_and_what_names_it_arrive_together_and_late_changes_to_a_deleted_one_are_kept(self):
        state = self.make()
        self.exchanged(b_sends=False)
        _, made = comments.add(state['id'], None, 'First thought')
        resolved = comments.resolve(state['id'], made['id'])
        self.assertEqual(resolved['comments'][0]['state'], 'resolved')
        # The Comment and its resolving come in one exchange; the resolving is checked after the Comment.
        self.exchanged(b_sends=False)
        self.assertEqual(artifacts.get(state['id'], 'peer')['comments'][0]['state'], 'resolved')
        # Deleted here while the other device reopened it: the reopening is kept and changes nothing.
        reopened = comments.reopen(state['id'], made['id'], workspace='peer')
        self.assertEqual(reopened['comments'][0]['state'], 'open')
        comments.delete(state['id'], made['id'])
        self.exchanged()
        for workspace in ('default', 'peer'):
            self.assertEqual(artifacts.get(state['id'], workspace)['comments'], [])
        self.assertEqual(artifact_sync.manifest('default'), artifact_sync.manifest('peer'))

    def test_comments_given_the_same_id_on_two_devices_both_stay(self):
        state = self.make()
        self.exchanged()
        with patch.object(secrets, 'choice', side_effect=lambda alphabet: 'q'):
            _, mine = comments.add(state['id'], None, 'From A')
            _, theirs = comments.add(state['id'], None, 'From B', workspace='peer')
        self.assertEqual(mine['id'], theirs['id'])
        self.exchanged()
        a, b = artifacts.get(state['id'], 'default')['comments'], artifacts.get(state['id'], 'peer')['comments']
        self.assertEqual(a, b)
        self.assertEqual(sorted(c['text'] for c in a), ['From A', 'From B'])
        self.assertEqual(len({c['id'] for c in a}), 2)

    # ── Files ──

    def test_files_travel_in_acknowledged_pieces_and_an_interrupted_transfer_resumes_from_its_offset(self):
        body = bytes(range(256)) * 2 + b'tail'  # 516 bytes: 9 pieces of 64
        (self.data / 'a.bin').write_bytes(body)
        state = artifacts.create(title='Binary', description=DESCRIPTION, actor=AGENT, roots=[os.path.realpath(self.data)],
                                 files={'index.html': '<!DOCTYPE html><img src="a.bin">'},
                                 paths={'a.bin': str(self.data / 'a.bin')})
        sha = F.digest(body)
        with patch.object(artifact_sync, 'PIECE', 64):
            dropped = self.exchange(cut=4)
            self.assertIsInstance(dropped.raised[0], ConnectionResetError)
            self.assertIsInstance(dropped.raised[1], ConnectionResetError)
            sent = self.pieces(dropped)
            self.assertEqual(len(sent), 4)
            # Each stream, acknowledged before the next, holds at most a piece's bytes.
            self.assertTrue(all(sum(len(base64.b64decode(r['data'])) for r in frame['records']) <= 64
                                for frame in dropped.link.frames if frame.get('kind') == 'batch'
                                and frame['records'][0]['type'] == 'piece'))
            # B holds the Artifact and what arrived of its files, each piece acknowledged before the next.
            self.assertEqual(artifacts.get(state['id'], 'peer')['title'], 'Binary')
            partial = sum(len(base64.b64decode(record['data'])) for record in sent if record['sha256'] == sha)
            self.assertGreater(partial, 0)
            self.assertEqual(artifact_sync.manifest('peer')[f'f:{sha}'], float(partial))
            self.assertFalse(store.has_file('peer', sha))
            resumed = self.exchanged()
        again = [record for record in self.pieces(resumed) if record['sha256'] == sha]
        # From where it stopped, not from 0.
        self.assertEqual([r['offset'] for r in again], list(range(partial, len(body), 64)))
        self.assertEqual(artifacts.read_file(state['id'], None, 'a.bin', 'peer')[3], body)
        self.assertFalse(store.part_path('peer', sha).exists())
        self.assertEqual(artifact_sync.manifest('peer'), artifact_sync.manifest('default'))

    def test_a_file_that_does_not_match_its_size_and_checksum_is_not_kept(self):
        state = self.make()
        artifact_sync.import_records([dict(e, type='event') for e in self.events()], 'peer')
        keys = sync_delta.wanted({'artifacts': artifact_sync.manifest('default')},
                                 {'artifacts': artifact_sync.manifest('peer')})['artifacts']
        planned = artifact_sync.plan('default', keys, artifact_sync.manifest('peer'))
        records = [record for chunk in artifact_sync.export('default', planned, 200) for record in chunk]
        self.assertTrue(records and all(record['type'] == 'piece' for record in records))
        import base64
        tampered = [dict(r, data=base64.b64encode(b'x' * len(base64.b64decode(r['data']))).decode()) for r in records]
        with self.assertLogs('imprint.artifacts.sync', 'WARNING') as logged:
            self.assertEqual(artifact_sync.import_records(tampered, 'peer'),
                             {'inserted': 0, 'pieces': 0, 'files': 0, 'skipped': len(records)})
            oversized = [dict(r, size=r['size'] + 1) for r in records]
            self.assertEqual(artifact_sync.import_records(oversized, 'peer')['skipped'], len(records))
        self.assertEqual(len(logged.records), 2 * len(records))
        unsafe = [dict(records[0], sha256='../../etc/passwd'), dict(records[0], offset=-1), dict(records[0], data='!')]
        self.assertEqual(artifact_sync.import_records(unsafe, 'peer')['skipped'], 3)
        self.assertEqual(self.files_on_disk('peer'), set())  # no partial file left either
        self.assertEqual(artifact_sync.import_records(records, 'peer')['files'], len(records))
        self.assertEqual(self.files_on_disk('peer'), self.files_on_disk('default'))
        self.assertEqual(artifacts.read_file(state['id'], workspace='peer')[3],
                         artifacts.read_file(state['id'], workspace='default')[3])

    def binary(self, body):
        """An Artifact with a binary file of ``body``, its events on B, and
        the pieces A sends of that file, 64 bytes each."""
        (self.data / 'a.bin').write_bytes(body)
        state = artifacts.create(title='Binary', description=DESCRIPTION, actor=AGENT, roots=[os.path.realpath(self.data)],
                                 files={'index.html': '<!DOCTYPE html><img src="a.bin">'},
                                 paths={'a.bin': str(self.data / 'a.bin')})
        artifact_sync.import_records([dict(e, type='event') for e in self.events()], 'peer')
        keys = sync_delta.wanted({'artifacts': artifact_sync.manifest('default')},
                                 {'artifacts': artifact_sync.manifest('peer')})['artifacts']
        with patch.object(artifact_sync, 'PIECE', 64):
            planned = artifact_sync.plan('default', keys, artifact_sync.manifest('peer'))
            records = [r for chunk in artifact_sync.export('default', planned, 200) for r in chunk]
        sha = F.digest(body)
        return state, sha, [r for r in records if r.get('sha256') == sha]

    def test_a_whole_download_a_failed_replace_kept_back_is_kept_at_the_next_manifest(self):
        body = bytes(range(256)) * 2 + b'tail'
        state, sha, records = self.binary(body)
        replace = os.replace

        def in_use(source, target):
            if str(source).endswith('.part'):
                raise PermissionError('The file is being used by another process')
            return replace(source, target)
        with patch('os.replace', in_use), self.assertRaises(PermissionError):
            artifact_sync.import_records(records, 'peer')
        part = store.part_path('peer', sha)
        self.assertEqual((part.stat().st_size, store.has_file('peer', sha)), (len(body), False))
        # Listing it with every byte would ask no sender for it again: the
        # manifest keeps it as the file instead.
        self.assertEqual(artifact_sync.manifest('peer')[f'f:{sha}'], float(len(body)))
        self.assertFalse(part.exists())
        self.assertEqual(artifacts.read_file(state['id'], None, 'a.bin', 'peer')[3], body)

    def test_a_partial_download_that_cannot_become_the_file_is_dropped_and_asked_for_again(self):
        body = bytes(range(256)) * 2 + b'tail'
        _, sha, _ = self.binary(body)
        part = store.part_path('peer', sha)
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(b'x' * len(body))  # as large as the file, but not it
        self.assertEqual(artifact_sync.manifest('peer')[f'f:{sha}'], artifact_sync.NONE)
        self.assertFalse(part.exists())
        part.write_bytes(body[:100])  # a transfer in progress resumes
        self.assertEqual(artifact_sync.manifest('peer')[f'f:{sha}'], 100.0)
        self.assertEqual(part.stat().st_size, 100)

    def test_pieces_of_one_file_from_two_devices_at_once_never_keep_a_wrong_file(self):
        body = bytes(range(256)) * 2 + b'tail'
        state, sha, records = self.binary(body)
        self.assertEqual(artifact_sync.import_records(records[:-1], 'peer')['pieces'], len(records) - 1)
        # As the last piece's file is checked, another device's import sends
        # the file again from its first piece: it waits, and finds it kept.
        other = threading.Thread(target=artifact_sync.import_records, args=([records[0]], 'peer'))
        checksum = artifact_sync._sha256

        def checked_while_another_arrives(path):
            if not other.is_alive() and other.ident is None:
                other.start()
                other.join(0.5)
                self.assertTrue(other.is_alive(), 'the other import waits for the file being kept')
            return checksum(path)
        with patch.object(artifact_sync, '_sha256', checked_while_another_arrives):
            self.assertEqual(artifact_sync.import_records(records[-1:], 'peer')['files'], 1)
        other.join(5)
        self.assertFalse(other.is_alive())
        self.assertEqual(artifacts.read_file(state['id'], None, 'a.bin', 'peer')[3], body)
        self.assertFalse(store.part_path('peer', sha).exists())

    def test_files_of_pruned_versions_are_never_asked_for(self):
        state = self.make()
        for number in range(2, artifacts.KEEP_VERSIONS + 1):
            state = artifacts.publish(state['id'], base=state['latest'], files={'style.css': f'h{number}{{}}'},
                                      note=f'Heading {number}', actor=AGENT)
        self.exchanged()
        first_css = next(f['sha256'] for f in state['versions'][0]['files'] if f['path'] == 'style.css')
        self.assertTrue(store.has_file('peer', first_css))
        # B publishes a 51st Version: v1 is pruned there, not yet on A.
        artifacts.publish(state['id'], base=state['latest'], files={'style.css': 'h51{}'}, note='Heading 51',
                          actor=OTHER, workspace='peer')
        self.assertFalse(store.has_file('peer', first_css))
        self.assertNotIn(f'f:{first_css}', artifact_sync.manifest('peer'))
        self.assertTrue(store.has_file('default', first_css))
        keys = sync_delta.wanted({'artifacts': artifact_sync.manifest('default')},
                                 {'artifacts': artifact_sync.manifest('peer')})['artifacts']
        self.assertIn(f'f:{first_css}', keys)  # held there only ...
        self.assertEqual(artifact_sync.plan('default', keys, artifact_sync.manifest('peer')), [])  # ... not asked for
        run = self.exchanged()
        self.assertNotIn(first_css, {record['sha256'] for record in self.pieces(run)})
        self.assertFalse(store.has_file('default', first_css))  # pruned on A too, once v51 arrived
        self.assertEqual(self.files_on_disk('default'), self.files_on_disk('peer'))

    # ── Deletions ──

    def test_a_delete_removes_the_artifact_and_its_files_on_the_other_device(self):
        state = self.make()
        kept = self.make(title='Kept', files={'kept.md': '# Kept\n'})
        self.exchanged()
        artifacts.rename(kept['id'], 'Kept, renamed first', actor=AGENT)
        artifacts.delete(state['id'], actor=USER)
        run = self.exchanged()
        with self.assertRaisesRegex(LookupError, 'was deleted'):
            artifacts.get(state['id'], 'peer')
        self.assertEqual(set(self.library('peer')), {kept['id']})
        self.assertEqual(self.library('peer')[kept['id']]['title'], 'Kept, renamed first')
        self.assertEqual(self.files_on_disk('peer'), {f['sha256'] for f in kept['versions'][0]['files']})
        # The deletion went on its own, ahead of the older rename.
        batches = [frame['records'] for frame in run.link.frames
                   if frame.get('kind') == 'batch' and frame.get('dataset') == 'artifacts']
        self.assertEqual([[record['kind'] for record in batch] for batch in batches], [['deleted'], ['renamed']])

    def test_files_of_an_artifact_deleted_on_the_receiving_device_are_neither_asked_for_nor_kept(self):
        state = self.make()
        self.exchanged()
        artifacts.delete(state['id'], workspace='peer', actor=USER)
        self.assertEqual(self.files_on_disk('peer'), set())
        self.assertEqual([key for key in artifact_sync.manifest('peer') if key.startswith('f:')], [])
        # A device that only receives keeps them out: A never sends them again.
        keys = sync_delta.wanted({'artifacts': artifact_sync.manifest('default')},
                                 {'artifacts': artifact_sync.manifest('peer')})['artifacts']
        self.assertEqual(artifact_sync.plan('default', keys, artifact_sync.manifest('peer')), [])
        receive_only = self.exchanged(b_sends=False)
        self.assertEqual(self.pieces(receive_only), [])
        # A new Version made on A meanwhile brings its files; B drops them.
        artifacts.publish(state['id'], base=state['latest'], files={'style.css': 'h1{color:green}'},
                          note='Green', actor=AGENT)
        self.exchanged()
        self.assertEqual(self.files_on_disk('peer'), set())
        self.assertEqual(self.files_on_disk('default'), set())  # B's deletion reached A
        with self.assertRaisesRegex(LookupError, 'was deleted'):
            artifacts.get(state['id'], 'default')

    def test_an_exchange_deleting_more_than_half_and_at_least_200_artifacts_is_refused_and_reported(self):
        for asked, held, refused in ((200, 399, True), (200, 400, False), (199, 300, False), (201, 400, True),
                                     (250, 250, True), (150, 400, False)):
            with self.subTest(asked=asked, held=held):
                self.assertIs(artifact_sync.too_many(asked, held), refused)
        made = [self.make(title=f'Page {n}', files={'index.html': '<!DOCTYPE html><h1>Same</h1>'})['id']
                for n in range(400)]
        self.exchanged()
        self.assertEqual(len(self.library('peer')), 400)
        for artifact in made[:150]:  # fewer than 200: they go
            artifacts.delete(artifact, actor=USER)
        run = self.exchanged()
        self.assertEqual(len(self.library('peer')), 250)
        self.assertNotIn('deletions_refused', run.results[1])
        for artifact in made[150:]:  # every one left: more than half and 200 or more
            artifacts.delete(artifact, actor=USER)
        with self.assertLogs('imprint.artifacts.sync', 'WARNING'):
            run = self.exchanged()
        self.assertEqual(len(self.library('peer')), 250)
        self.assertEqual(len(self.files_on_disk('peer')), 1)
        self.assertEqual(run.results[1]['deletions_refused'], 250)
        [report] = [e for e in run.events[1] if e['type'] == 'deletions_refused']
        self.assertEqual(report['asked'], 250)
        self.assertIn('250 of the 250 Artifacts', report['message'])
        self.assertNotIn('deletions_refused', run.results[1]['received']['artifacts'])
        # Asked again by the next exchange, refused again.
        with self.assertLogs('imprint.artifacts.sync', 'WARNING'):
            self.assertEqual(self.exchanged().results[1]['deletions_refused'], 250)


if __name__ == '__main__':
    unittest.main()
