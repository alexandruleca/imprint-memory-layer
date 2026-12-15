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

    def cycle_notices(self, workspace):
        return [row for row in needs_you.rows(workspace, live={'agents': []})['rows']
                if row['kind'] == 'blocker_cycle']

    def test_concurrent_blocker_links_show_one_cycle_until_it_is_broken(self):
        first = tasks.create('First', project='shop', status='ready', acceptance=['Done'])['id']
        second = tasks.create('Second', project='shop', status='ready', acceptance=['Done'])['id']

        self.both()
        tasks.link(first, add_blockers=[second], workspace='default')
        tasks.link(second, add_blockers=[first], workspace='peer')
        self.assertEqual(self.cycle_notices('default'), [])
        self.assertEqual(self.cycle_notices('peer'), [])
        self.both()
        [notice] = self.cycle_notices('default')
        self.assertIn(f'{first} waits on {second}', notice['reason'])
        self.assertIn(f'{second} waits on {first}', notice['reason'])
        self.both()
        for workspace in ('default', 'peer'):
            [current] = self.cycle_notices(workspace)
            self.assertEqual(current['id'], notice['id'])
            self.assertEqual(tasks.takeable(workspace=workspace), [])

        tasks.link(first, remove_blockers=[second], workspace='default')
        self.both()
        for workspace in ('default', 'peer'):
            self.assertEqual(self.cycle_notices(workspace), [])
            self.assertEqual([task['id'] for task in tasks.takeable(workspace=workspace)], [first])
        tasks.move(first, 'review', workspace='default')
        tasks.move(first, 'done', workspace='default')
        self.both()
        for workspace in ('default', 'peer'):
            self.assertEqual([task['id'] for task in tasks.takeable(workspace=workspace)], [second])

    def test_an_unrelated_lower_id_link_does_not_restore_a_dismissed_cycle(self):
        outside, first, second = sorted(tasks.create(title, project='shop')['id']
                                        for title in ('First', 'Second', 'Outside'))
        self.both()
        tasks.link(first, add_blockers=[second], workspace='default')
        tasks.link(second, add_blockers=[first], workspace='peer')
        self.both()
        [notice] = self.cycle_notices('default')
        with patch.object(needs_you, '_answers', return_value=[]):
            self.assertTrue(needs_you.dismiss(notice['id'], 'default'))
        tasks.link(second, add_blockers=[outside], workspace='peer')
        self.both()
        for workspace in ('default', 'peer'):
            [row] = [row for row in needs_you._task_rows(workspace) if row['kind'] == 'blocker_cycle']
            self.assertEqual(row['id'], notice['id'])
            self.assertEqual(self.cycle_notices(workspace), [])

    def test_two_separate_cycles_can_be_dismissed_independently(self):
        first, second, third, fourth = [tasks.create(title, project='shop')['id']
                                        for title in ('First', 'Second', 'Third', 'Fourth')]
        self.both()
        tasks.link(first, add_blockers=[second], workspace='default')
        tasks.link(second, add_blockers=[first], workspace='peer')
        tasks.link(third, add_blockers=[fourth], workspace='default')
        tasks.link(fourth, add_blockers=[third], workspace='peer')
        self.both()
        self.assertEqual({row['task'] for row in self.cycle_notices('default')},
                         {min(first, second), min(third, fourth)})
        one, other = self.cycle_notices('default')
        with patch.object(needs_you, '_answers', return_value=[]):
            self.assertTrue(needs_you.dismiss(one['id'], 'default'))
        self.both()
        for workspace in ('default', 'peer'):
            self.assertEqual([row['id'] for row in self.cycle_notices(workspace)], [other['id']])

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
        keep a dead claim fresh (ADR 0360)."""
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

    def claim_on_b(self, at):
        """A Task the peer's device B claims for QUILL at ``at`` on B's clock."""
        made = tasks.create('Remote', project='shop', acceptance=['Live'], status='ready', workspace='default')['id']
        self.send('default', 'peer')
        with patch.object(tasks.actors, '_device', return_value='device-b'), patch.object(time, 'time', return_value=at):
            tasks.claim(made, actor=QUILL, workspace='peer')
        return made

    def renew_on_b(self, at, active_at):
        with patch.object(tasks.actors, '_device', return_value='device-b'), \
                patch.object(tasks.claims.config, 'get_known_workspaces', return_value=['peer']), \
                patch.object(time, 'time', return_value=at):
            self.assertGreaterEqual(tasks.renew(QUILL['session'], active_at=active_at), 1)

    def on(self, device, at, made, workspace):
        with patch.object(tasks.actors, '_device', return_value=device), patch.object(time, 'time', return_value=at):
            return tasks.get(made, workspace=workspace)

    def receive_on_a(self, at):
        with patch.object(tasks.actors, '_device', return_value='device-a'), patch.object(time, 'time', return_value=at):
            self.send('peer', 'default')

    def test_each_renewal_received_keeps_a_remote_claim_live(self):
        behind, t0 = 20 * 60, 1_800_000_000.0
        made = self.claim_on_b(t0 - behind)
        self.receive_on_a(t0)
        for minute in (10, 20, 30):
            self.renew_on_b(t0 + minute * 60 - behind, t0 + minute * 60 - behind)
            self.receive_on_a(t0 + minute * 60)
        state = self.on('device-a', t0 + 40 * 60, made, 'default')  # 25 minutes past the last renewal's lease
        self.assertFalse(self.on('device-a', t0 + 44 * 60, made, 'default')['stale'])
        self.assertTrue(self.on('device-a', t0 + 46 * 60, made, 'default')['stale'])
        self.assertFalse(state['stale'])

    def test_a_remote_idle_holder_turns_stalling_and_stale_here_as_on_its_device(self):
        # B's server renews every minute while its agent does nothing after claiming (ADR 0210).
        for behind in (0, 20 * 60, -3600):
            with self.subTest(behind=behind):
                t0 = 1_800_000_000.0 + 86400 * (behind // 60 + 100)
                made = self.claim_on_b(t0 - behind)
                self.receive_on_a(t0)
                for minute, expected in ((30, (False, False)), (70, (True, False)), (130, (False, True))):
                    at = t0 + minute * 60
                    self.renew_on_b(at - behind, t0 - behind)
                    self.receive_on_a(at)
                    on_b = self.on('device-b', at - behind, made, 'peer')
                    on_a = self.on('device-a', at, made, 'default')
                    self.assertEqual((on_b['stalling'], on_b['stale']), expected, minute)
                    self.assertEqual((on_a['stalling'], on_a['stale']), expected, minute)

    def test_renewals_after_the_holders_clock_is_set_back_still_arrive(self):
        real, ahead = 1_800_000_000.0, 10 * 3600
        made = self.claim_on_b(real + ahead)
        self.renew_on_b(real + 60 + ahead, real + 60 + ahead)
        self.receive_on_a(real + 60)
        for minute in range(2, 18):  # B's clock is set right, and B keeps renewing
            self.renew_on_b(real + minute * 60, real + minute * 60)
            self.receive_on_a(real + minute * 60)
        self.assertFalse(self.on('device-a', real + 17 * 60, made, 'default')['stale'])
        with patch.object(tasks.actors, '_device', return_value='device-a'), \
                patch.object(time, 'time', return_value=real + 17 * 60):
            self.assertEqual([t['id'] for t in tasks.takeable(projects={'shop'}, workspace='default',
                                                              check_base=False)], [])
        self.assertTrue(self.on('device-a', real + 33 * 60, made, 'default')['stale'])  # once B stops

    def test_a_remote_claim_without_a_lease_row_still_turns_stale(self):
        # A store from before ADR 0360 can hold a remote claim with no lease row.
        t0 = 1_800_000_000.0
        made = self.claim_on_b(t0)
        self.receive_on_a(t0)
        conn = sqlite3.connect(config.tasks_db_path('default'))
        conn.execute('DELETE FROM leases')
        conn.commit()
        conn.close()
        self.assertFalse(self.on('device-a', t0 + 60, made, 'default')['stale'])
        self.assertTrue(self.on('device-a', t0 + 30 * 86400, made, 'default')['stale'])

    def test_a_lease_from_an_earlier_release_has_no_stamp_and_its_renewal_is_its_clock(self):
        # An hour behind: progress moved by the renewal's own clock is 70 minutes
        # old here (Stalling); left on the holder's clock it would be 130 (Stale).
        behind = 60 * 60
        made = self.claim_on_b(1_800_000_000.0 - behind)
        self.receive_on_a(1_800_000_000.0)
        [claimed] = [e for e in tasks.history(made, workspace='default') if e['kind'] == 'claimed']
        exported = tasks.sync_export([f"l:{claimed['id']}"], workspace='peer')
        self.assertEqual(exported[0]['stamped_at'], 1_800_000_000.0 - behind)
        with patch.object(tasks.actors, '_device', return_value='device-a'), \
                patch.object(time, 'time', return_value=1_800_000_000.0 + 70 * 60):
            tasks.sync_import([{'type': 'lease', 'claim': claimed['id'], 'renewed_at': 1_800_000_000.0 + 70 * 60 - behind,
                                'active_at': 1_800_000_000.0 - behind, 'device': 'device-b'}], workspace='default')
            state = tasks.get(made, workspace='default')
        self.assertEqual((state['stalling'], state['stale']), (True, False))

    def test_the_stamp_a_renewal_carries_moves_the_holders_progress_onto_this_clock(self):
        # B ran ten hours ahead when it last versioned the lease, and its clock was
        # set right: the version stays ahead while the stamp is B's real clock.
        t0 = 1_800_000_000.0
        made = self.claim_on_b(t0)
        self.receive_on_a(t0)
        [claimed] = [e for e in tasks.history(made, workspace='default') if e['kind'] == 'claimed']
        lease = {'type': 'lease', 'claim': claimed['id'], 'renewed_at': t0 + 10 * 3600, 'stamped_at': t0 + 70 * 60,
                 'active_at': t0, 'device': 'device-b'}
        with patch.object(tasks.actors, '_device', return_value='device-a'), \
                patch.object(time, 'time', return_value=t0 + 70 * 60):
            self.assertEqual(tasks.sync_import([lease], workspace='default')['updated'], 1)
        state = self.on('device-a', t0 + 70 * 60, made, 'default')
        self.assertEqual((state['stalling'], state['stale']), (True, False))  # idle 70 minutes, not 130 or 10 hours

    def test_a_stamp_later_than_its_renewal_is_refused(self):
        t0 = 1_800_000_000.0
        made = self.claim_on_b(t0)
        self.receive_on_a(t0)
        [claimed] = [e for e in tasks.history(made, workspace='default') if e['kind'] == 'claimed']
        for stamped in (float('inf'), t0 + 120, -float('inf')):
            with self.subTest(stamped=stamped), patch.object(tasks.actors, '_device', return_value='device-a'), \
                    patch.object(time, 'time', return_value=t0 + 60):
                got = tasks.sync_import([{'type': 'lease', 'claim': claimed['id'], 'renewed_at': t0 + 60,
                                          'stamped_at': stamped, 'active_at': t0 + 60, 'device': 'device-b'}],
                                        workspace='default')
                self.assertEqual(got['skipped'], 1)
                self.assertFalse(self.on('device-a', t0 + 60, made, 'default')['stale'])

    def test_a_claim_that_arrives_before_its_lease_is_timed_from_its_arrival(self):
        behind, t0 = 20 * 60, 1_800_000_000.0
        made = self.claim_on_b(t0 - behind)
        events = [r for r in tasks.sync_export([f"e:{e['id']}" for e in tasks.history(made, workspace='peer')],
                                               workspace='peer') if r.get('type') == 'event']
        with patch.object(tasks.actors, '_device', return_value='device-a'), patch.object(time, 'time', return_value=t0):
            tasks.sync_import(events, workspace='default')
        self.assertFalse(self.on('device-a', t0, made, 'default')['stale'])
        self.assertTrue(self.on('device-a', t0 + 16 * 60, made, 'default')['stale'])

    def test_a_store_from_before_the_receive_time_judges_its_leases_as_before_until_one_arrives(self):
        behind, t0 = 20 * 60, 1_800_000_000.0
        made = self.claim_on_b(t0 - behind)
        self.receive_on_a(t0)
        conn = sqlite3.connect(config.tasks_db_path('default'))
        conn.execute('ALTER TABLE leases DROP COLUMN received_at')
        conn.execute('ALTER TABLE leases DROP COLUMN stamped_at')
        conn.commit()
        conn.close()
        self.assertTrue(self.on('device-a', t0 + 60, made, 'default')['stale'])  # the holder's clock, as before
        self.renew_on_b(t0 + 120 - behind, t0 + 120 - behind)
        self.receive_on_a(t0 + 120)
        self.assertFalse(self.on('device-a', t0 + 120, made, 'default')['stale'])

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

        async def send(channel, workspace, keys, cancel, peer_identity=None):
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


class PeerClockTests(unittest.TestCase):
    """The Board's clock never moves past a day ahead of this device's for
    an imported event, and every timestamp keeps the digits peers read
    (ADR 0384); what other devices send is kept as sent."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for patcher in (patch.object(config, 'get_data_dir', return_value=Path(directory.name)),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.task = tasks.create('Clock', project='shop', acceptance=['Bounded'], status='ready')

    def clock(self):
        from imprint.tasks import store
        with store._writing(None) as conn:
            return store._tick(conn)

    def event(self, hlc, kind='appended', data=None, recorded_at=None, device='device-b'):
        [created] = [e for e in tasks.history(self.task['id']) if e['kind'] == 'created']
        return {'id': os.urandom(16).hex(), 'task': created['task'], 'kind': kind, 'hlc': hlc, 'device': device,
                'actor': 'agent', 'session': 's', 'agent': 'quill', 'client': 'codex',
                'recorded_at': time.time() if recorded_at is None else recorded_at,
                'data': data if data is not None else {'text': 'from a clock far ahead'}}

    def test_an_event_from_a_clock_far_ahead_is_kept_but_never_moves_this_clock(self):
        from imprint import peer_clock
        from imprint.tasks import merge
        far = self.event('9999999999990.9999', recorded_at=4e9)
        self.assertEqual(tasks.import_events([far]), 1)
        stamp = self.clock()
        self.assertRegex(stamp, merge._HLC)
        self.assertLessEqual(int(stamp[:13]), peer_clock.latest() * 1000)
        [kept] = [e for e in tasks.history(self.task['id']) if e['id'] == far['id']]
        self.assertEqual((kept['hlc'], kept['recorded_at']), (far['hlc'], 4e9))  # kept as sent

    def test_a_clock_an_import_moved_far_ahead_before_the_bound_starts_again_after_what_it_holds(self):
        from imprint import peer_clock
        from imprint.tasks import merge, store
        near = f'{int((time.time() + 2 * 3600) * 1000):013d}.0007'  # a peer two hours ahead
        tasks.import_events([self.event(near)])
        with store._writing(None) as conn:  # as an earlier release left it after a far import
            conn.execute('UPDATE clock SET wall = 9999999999990, counter = 9999')
        stamp = self.clock()
        self.assertRegex(stamp, merge._HLC)
        self.assertLessEqual(int(stamp[:13]), peer_clock.latest() * 1000)
        self.assertGreater(stamp, near)  # still after every event held within the bound

    def test_a_clock_this_device_set_back_keeps_its_order_and_its_digits(self):
        from imprint.tasks import merge, store
        with store._writing(None) as conn:  # this device's own clock once read the format's end
            conn.execute("UPDATE events SET hlc = '9999999999999.9998', recorded_at = 9999999999.999 "
                         "WHERE kind = 'created'")
            conn.execute('UPDATE clock SET wall = 9999999999999, counter = 9998')
        self.assertEqual(self.clock(), '9999999999999.9999')  # its order kept while the digits last
        self.assertRegex(self.clock(), merge._HLC)  # never 14 digits

    def test_a_clock_an_import_moved_far_ahead_starts_again_even_after_this_device_wrote_past_it(self):
        from imprint import peer_clock
        from imprint.tasks import merge, store
        with store._writing(None) as conn:  # an earlier release followed an import, then wrote its own event there
            conn.execute("UPDATE events SET hlc = '4000000000000.0001' WHERE kind = 'created'")
            conn.execute('UPDATE clock SET wall = 4000000000000, counter = 1')
        stamp = self.clock()
        self.assertRegex(stamp, merge._HLC)
        self.assertLessEqual(int(stamp[:13]), peer_clock.latest() * 1000)

    def test_timestamps_peers_cannot_read_never_stop_the_clock(self):
        from imprint.tasks import merge, store
        with store._writing(None) as conn:  # as an earlier release could leave its own events
            conn.execute("UPDATE events SET hlc = '10000000000003.0000'")
            conn.execute('UPDATE clock SET wall = 10000000000003, counter = 0')
        self.assertRegex(self.clock(), merge._HLC)

    def test_a_lease_versioned_far_ahead_is_kept_as_sent_and_not_taken_again(self):
        from imprint.tasks import store
        claimed = self.event(f'{int(time.time() * 1000):013d}.0000', kind='claimed', data={'token_hash': 'x' * 64})
        tasks.import_events([claimed])
        now = time.time()
        lease = {'type': 'lease', 'claim': claimed['id'], 'renewed_at': now + 3 * 86400,
                 'stamped_at': now + 3 * 86400, 'active_at': now + 4 * 86400, 'device': 'device-b'}
        self.assertEqual(tasks.sync_import([lease])['updated'], 1)

        def held():
            with store._reading(None) as conn:
                return dict(conn.execute('SELECT * FROM leases WHERE claim = ?', (claimed['id'],)).fetchone())

        first = held()
        self.assertEqual(first['renewed_at'], lease['renewed_at'])  # the version both manifests carry
        self.assertLessEqual(first['active_at'], lease['stamped_at'])  # no progress past its own stamp
        # The same renewal offered again is not taken again, so it does not look freshly received.
        with patch.object(time, 'time', return_value=now + 3600):
            self.assertEqual(tasks.sync_import([lease])['skipped'], 1)
        self.assertEqual(held()['received_at'], first['received_at'])


if __name__ == '__main__':
    unittest.main()
