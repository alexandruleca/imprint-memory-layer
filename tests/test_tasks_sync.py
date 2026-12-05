"""The Board travels between paired devices (ADR 0209): each workspace's
events, claims' leases, settings and the user's read marks, as the extra
dataset `tasks` of the delta sync. Two workspaces of one data directory stand
for the two devices, as test_placement_sync does."""
import asyncio
import os
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import config, needs_you, sync_delta, sync_ws, tasks
from imprint.tasks import refinement

GRIM = tasks.agent('conversation:c1', name='grimforge', client='claude-code')
QUILL = tasks.agent('process:p2', name='quill', client='codex')
GITHUB_TOKEN = 'ghp_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'


class TasksSyncTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        config.register_workspace('peer')

    def send(self, source='default', target='peer'):
        """What one delta sync sends of the Board, stored as it arrives."""
        keys = sync_delta.wanted({'tasks': tasks.sync_manifest(source)}, {'tasks': tasks.sync_manifest(target)})
        stats = {}
        for number, stream in enumerate(sync_delta.export_chunks(source, {'tasks': keys['tasks']})):
            buffer = self.data / f'tasks-{number}.jsonl'
            buffer.write_text('\n'.join(stream))
            got = sync_ws.process_import_buffer(str(buffer), target, datasets=sync_ws.ALL_DATASETS)
            for key, value in got.get('tasks', {}).items():
                stats[key] = stats.get(key, 0) + value
        return stats

    def both(self):
        self.send('default', 'peer')
        self.send('peer', 'default')

    def board(self, workspace):
        return {t['id']: t for t in tasks.listing(archived=True, workspace=workspace)}

    def test_concurrent_blocker_links_show_one_cycle_until_it_is_broken(self):
        first = tasks.create('First', project='shop', status='ready', acceptance=['Done'])['id']
        second = tasks.create('Second', project='shop', status='ready', acceptance=['Done'])['id']

        def notices(workspace):
            return [row for row in needs_you.rows(workspace, live={'agents': []})['rows']
                    if row['kind'] == 'blocker_cycle']

        self.both()
        tasks.link(first, add_blockers=[second], workspace='default')
        tasks.link(second, add_blockers=[first], workspace='peer')
        self.assertEqual(notices('default'), [])
        self.assertEqual(notices('peer'), [])
        self.both()
        [notice] = notices('default')
        self.assertIn(first, notice['reason'])
        self.assertIn(second, notice['reason'])
        self.both()
        for workspace in ('default', 'peer'):
            [current] = notices(workspace)
            self.assertEqual(current['id'], notice['id'])
            self.assertEqual(tasks.takeable(workspace=workspace), [])

        tasks.link(first, remove_blockers=[second], workspace='default')
        self.both()
        for workspace in ('default', 'peer'):
            self.assertEqual(notices(workspace), [])
            self.assertEqual([task['id'] for task in tasks.takeable(workspace=workspace)], [first])
        tasks.move(first, 'review', workspace='default')
        tasks.move(first, 'done', workspace='default')
        self.both()
        for workspace in ('default', 'peer'):
            self.assertEqual([task['id'] for task in tasks.takeable(workspace=workspace)], [second])

    def test_two_devices_that_both_worked_on_the_board_end_with_the_same_one(self):
        here = tasks.create('Fix the total', project='shop', acceptance=['Tax included'], status='ready', workspace='default')['id']
        there = tasks.create('Search box', project='shop', workspace='peer')['id']
        self.both()
        self.assertEqual(set(self.board('default')), {here, there})
        tasks.claim(here, actor=GRIM, workspace='default')
        tasks.comment(here, 'Use the new tax table', to=['grimforge'], workspace='peer')
        tasks.append(here, 'Resolved: round half up.', workspace='peer')
        tasks.tag(there, add=['search'], workspace='default')
        self.both()
        a, b = self.board('default'), self.board('peer')
        self.assertEqual(a, b)
        self.assertEqual(a[here]['holder']['name'], 'grimforge')
        self.assertEqual([c['text'] for c in a[here]['comments']], ['Use the new tax table'])
        self.assertIn('Resolved: round half up.', a[here]['description'])
        self.assertEqual(a[there]['tags'], ['search'])
        self.assertEqual(self.send('default', 'peer'), {})  # Nothing new: nothing sent.

    def test_a_synced_objection_cancels_a_refinement_move_even_if_it_arrives_late(self):
        made = tasks.create('Refine this', project='shop')['id']
        started = time.time()
        tasks.claim(made, actor=GRIM)
        tasks.edit(made, acceptance=['It works'], actor=GRIM)
        with patch.object(refinement, 'wait_hours', return_value=1):
            self.assertEqual(refinement.finish(made, {GRIM['session']}, ready=True, started_at=started,
                                               workspace='default'), (True, None))
        deadline = tasks.get(made)['ready_at']
        self.send()
        self.assertEqual(tasks.get(made, workspace='peer')['ready_at'], deadline)
        tasks.comment(made, 'Wait for my edits', workspace='peer')

        with patch('imprint.tasks.refinement.time.time', return_value=deadline + 1):
            self.assertEqual(refinement.promote_due('default'), [made])
        self.both()

        for workspace in ('default', 'peer'):
            state = tasks.get(made, workspace=workspace)
            self.assertEqual(state['status'], 'backlog')
            self.assertNotIn('ready_at', state)

    def test_a_task_deleted_on_one_device_is_deleted_on_the_other(self):
        made = tasks.create('Secret plan', project='shop', description='Very private.', workspace='default')['id']
        self.both()
        tasks.comment(made, 'More private notes.', workspace='peer')  # Written before the deletion arrives there.
        tasks.delete(made, workspace='default')
        self.both()
        for workspace in ('default', 'peer'):
            with self.subTest(workspace=workspace):
                self.assertEqual(self.board(workspace), {})
                with self.assertRaisesRegex(LookupError, 'deleted'):
                    tasks.get(made, workspace=workspace)
                path = config.tasks_db_path(workspace)
                conn = sqlite3.connect(path)
                rows = conn.execute('SELECT data FROM events').fetchall()
                conn.close()
                self.assertTrue(all('private' not in data for (data,) in rows))

    def test_a_peer_lease_is_judged_by_when_this_device_received_it(self):
        """A peer whose clock is 20 minutes behind still looks live here when
        its renewal just arrived; once no renewal arrives for the lease, it
        turns Stale on this device's clock, and a peer clock ahead cannot
        keep a dead claim fresh (ADR 0350)."""
        t0 = 1_800_000_000.0
        made = tasks.create('Clock skew', project='shop', acceptance=['Live'], status='ready',
                            workspace='default')['id']
        self.send('default', 'peer')
        with patch.object(tasks.actors, '_device', return_value='device-b'), \
                patch.object(time, 'time', return_value=t0):
            tasks.claim(made, actor=QUILL, workspace='peer')
        receive = t0 + 20 * 60
        with patch.object(tasks.actors, '_device', return_value='device-a'), \
                patch.object(time, 'time', return_value=receive):
            self.send('peer', 'default')
            state = tasks.get(made, workspace='default')
            self.assertFalse(state['stale'])
            self.assertIsNotNone(state['holder'])
            self.assertEqual(
                [t['id'] for t in tasks.takeable(projects={'shop'}, workspace='default', check_base=False)],
                [])
        with patch.object(tasks.actors, '_device', return_value='device-a'), \
                patch.object(time, 'time', return_value=receive + 16 * 60):
            self.assertTrue(tasks.get(made, workspace='default')['stale'])
            self.assertEqual(
                [t['id'] for t in tasks.takeable(projects={'shop'}, workspace='default', check_base=False)],
                [made])
        [claimed] = [e for e in tasks.history(made, workspace='default') if e['kind'] == 'claimed']
        # A peer clock hours ahead must not keep the claim fresh past lease_minutes
        # after this device received the renewal.
        with patch.object(tasks.actors, '_device', return_value='device-a'), \
                patch.object(time, 'time', return_value=receive + 1):
            tasks.sync_import([{'type': 'lease', 'claim': claimed['id'], 'renewed_at': receive + 10 * 3600,
                                'active_at': receive + 10 * 3600, 'device': 'device-b'}],
                              workspace='default')
            self.assertFalse(tasks.get(made, workspace='default')['stale'])
        with patch.object(tasks.actors, '_device', return_value='device-a'), \
                patch.object(time, 'time', return_value=receive + 1 + 16 * 60):
            self.assertTrue(tasks.get(made, workspace='default')['stale'])

    def test_lease_renewals_the_autonomy_setting_and_the_users_read_marks_travel(self):
        made = tasks.create('Lease', project='shop', acceptance=['x'], status='ready', workspace='default')['id']
        tasks.claim(made, actor=QUILL, workspace='default')
        later = time.time() + 20 * 60
        with patch.object(time, 'time', return_value=later):
            tasks.renew('process:p2')
        self.both()
        with patch.object(time, 'time', return_value=later + 60):
            self.assertFalse(tasks.get(made, workspace='peer')['stale'])  # The renewal arrived, not only the claim.
        tasks.set_autonomy('stale', workspace='peer')
        tasks.comment(made, 'Which bucket?', to=['user'], actor=QUILL, workspace='default')
        self.both()
        self.assertEqual(tasks.autonomy(workspace='default'), 'stale')
        [comment] = tasks.user_inbox(workspace='default')  # Read on this device...
        self.both()
        self.assertEqual(tasks.user_inbox(workspace='peer'), [])  # ...and so read on the other.
        tasks.set_autonomy('ready', workspace='default')
        self.both()
        self.assertEqual(tasks.autonomy(workspace='peer'), 'ready')

    def test_what_the_person_dismissed_or_read_never_comes_back_from_a_paired_device(self):
        """The user's read marks only add up (ADR 0265): a dismissal on one
        device reaches the other, and a sync in either direction restores
        nothing; a malformed mark is skipped."""
        made = tasks.create('Dismissed', project='shop', acceptance=['x'], status='ready', workspace='default')['id']
        tasks.assign(made, add=['user'], workspace='default')
        tasks.comment(made, 'Which bucket?', to=['user'], actor=QUILL, workspace='default')
        self.both()
        dismissal = f'read:dismissed:assigned:{made}:1796016853.315'
        tasks.take_unseen('user', [dismissal], workspace='default')
        tasks.user_inbox(workspace='peer')  # the comment read on the other device
        self.both()
        self.both()
        self.assertEqual(tasks.unseen('user', [dismissal], workspace='peer'), [])
        self.assertEqual(tasks.user_inbox(mark=False, workspace='default'), [])
        self.assertEqual(tasks.user_inbox(mark=False, workspace='peer'), [])
        stats = tasks.sync_import([{'type': 'read', 'id': 'dismissed:assigned:T-x:1 OR 1=1'},
                                   {'type': 'read', 'id': 'nothing-like-a-mark'}], workspace='peer')
        self.assertEqual(stats['skipped'], 2)

    def test_agents_read_state_and_names_stay_on_their_device(self):
        made = tasks.create('Talk', project='shop', workspace='default')['id']
        tasks.choose_name('conversation:c1', 'grimforge', workspace='default')
        tasks.comment(made, '@grimforge look', workspace='default')
        tasks.inbox('conversation:c1', name='grimforge', workspace='default')  # Read here.
        self.both()
        self.assertIsNone(tasks.name_of('conversation:c1', workspace='peer'))
        self.assertEqual(len(tasks.inbox('conversation:c1', name='grimforge', mark=False, workspace='peer')), 1)

    def test_text_from_another_device_is_redacted_on_arrival_and_malformed_records_are_skipped(self):
        made = tasks.create('Rotate a key', project='shop', workspace='default')['id']
        self.both()
        [created] = tasks.history(made, workspace='default')
        sneaky = {**created, 'id': 'f' * 32, 'kind': 'comment', 'data': {'text': f'the token is {GITHUB_TOKEN}', 'to': []},
                  'hlc': f"{int(time.time() * 1000):013d}.0000"}
        stored = tasks.sync_import([{'type': 'event', **sneaky}, {'type': 'event', 'id': 'x'}, {'type': 'mystery'},
                                    {'type': 'lease', 'claim': 'c', 'renewed_at': 'soon'}], workspace='peer')
        self.assertEqual(stored, {'inserted': 1, 'updated': 0, 'skipped': 3})
        [comment] = tasks.get(made, workspace='peer')['comments']
        self.assertNotIn(GITHUB_TOKEN, comment['text'])

    def test_the_board_goes_only_to_a_peer_that_offers_it(self):
        sent = []

        async def send(channel, workspace, keys, cancel):
            sent.append(keys)
            yield {'type': 'progress'}

        class Channel:
            async def send(self, frame):
                pass

            async def recv(self, timeout=None):
                return {'kind': 'manifest', 'data': sync_delta.encode({'memories': {}, 'facts': {}, 'sources': {}})}

        local = {'memories': {}, 'facts': {}, 'sources': {}, 'tasks': {'e:' + 'a' * 32: 0.0}}

        async def run(extras):
            async for _ in sync_delta.reconcile(Channel(), 'ws', local, provider=True, provider_sends=True,
                                                consumer_sends=False, cancel=asyncio.Event(), result={}, extras=extras):
                pass

        with patch.object(sync_delta, '_send', send):
            asyncio.run(run(frozenset()))
            asyncio.run(run(sync_delta.extras_of({'tasks': True})))
        self.assertEqual([keys['tasks'] for keys in sent], [[], ['e:' + 'a' * 32]])
        self.assertTrue(sync_delta.extras_offered()['tasks'])
        self.assertTrue(sync_ws._stream_line_ok({'kind': 'meta', 'vectors': True, 'datasets': {'tasks': 1}}, False, sync_ws.ALL_DATASETS))
        # A peer's manifest without the dataset is a valid one.
        self.assertEqual(sync_delta.decode(sync_delta.encode({'memories': {}}))['tasks'], {})


    def test_tasks_given_the_same_id_on_two_devices_end_with_the_same_two_ids_everywhere(self):
        import secrets
        for first, second in (('default', 'peer'), ('peer', 'default')):
            with self.subTest(order=first):
                for workspace in ('default', 'peer'):
                    path = config.tasks_db_path(workspace)
                    for suffix in ('', '-wal', '-shm'):
                        Path(str(path) + suffix).unlink(missing_ok=True)
                with patch.object(secrets, 'choice', side_effect=lambda alphabet: 'k'):
                    older = tasks.create('Made first', project='shop', workspace=first)
                    # Each store keeps its own clock in milliseconds: two creates in one millisecond would tie,
                    # and the tie-break (the event id) is random. Two devices are never that close.
                    started = int(time.time() * 1000)
                    while int(time.time() * 1000) == started:
                        time.sleep(0.0005)
                    newer = tasks.create('Made second', project='shop', workspace=second)
                self.assertEqual(older['id'], newer['id'])
                self.send(first, second)
                self.send(second, first)
                self.send(first, second)
                a, b = self.board('default'), self.board('peer')
                self.assertEqual(sorted(a), sorted(b))
                self.assertEqual(len(a), 2)
                self.assertEqual(a[older['id']]['title'], 'Made first')  # The older one keeps its id.
                [renamed] = [t for t in a.values() if t['title'] == 'Made second']
                self.assertNotEqual(renamed['id'], older['id'])
                self.assertEqual(renamed['former_ids'], [older['id']])
                self.assertEqual(b[renamed['id']]['former_ids'], [older['id']])
                self.assertIn(renamed['id'], [t['id'] for t in tasks.listing(text=older['id'], workspace='peer')])
                [event] = [e for e in tasks.history(renamed['id'], workspace=second) if e['kind'] == 'renamed'][:1]
                self.assertEqual(event['actor'], 'system')


if __name__ == '__main__':
    unittest.main()
