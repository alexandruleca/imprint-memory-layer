"""Notes travel between paired devices: the per-workspace dataset ``notes``.
Two workspaces of one data directory stand for the two devices, 'default' (A)
and 'peer' (B), as in test_artifacts_sync."""
import asyncio
import itertools
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import config, organize, person_notes as notes, person_notes_sync as sync, purge, sync_delta, sync_deletions, sync_ws, \
    vectorstore as vs, workspace_policy
from test_artifacts_sync import Link
from test_person_notes import Fixture

SECRET = 'ghp_' + 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8'
TEXT = 'Call the plumber about the kitchen sink before the guests arrive on Friday.'
A, B = 'default', 'peer'
DEVICES = {A: 'device-a', B: 'device-b'}


class SyncTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.device, self.now = 'device-a', time.time() - 40 * 86400
        self.ahead = {}  # How far a device's clock is off, in seconds.
        for item in (patch.object(config, 'get_data_dir', return_value=Path(directory.name)),
                     patch.object(notes, '_device', side_effect=lambda: self.device),
                     patch.object(notes.time, 'time', side_effect=lambda: self.now + self.ahead.get(self.device, 0)),
                     patch.object(notes, '_unindex'),
                     patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            item.start()
            self.addCleanup(item.stop)
        os.environ.pop('IMPRINT_SYNC_NOTES', None)
        notes._READY.clear()
        self.addCleanup(notes._READY.clear)
        config.register_workspace(B)

    def on(self, workspace, work, *args, minutes=1, **options):
        """The person does something on one device, a little later."""
        self.device, self.now = DEVICES[workspace], self.now + minutes * 60
        return work(*args, workspace=workspace, **options)

    def edit(self, workspace, note_id, minutes=1, **change):
        return self.on(workspace, notes.update, note_id, minutes=minutes,
                       revision=notes.get(note_id, workspace)['revision'], **change)

    def send(self, source, target):
        """What ``source`` sends ``target`` in one sync; returns the counts."""
        self.now += 1
        self.device = DEVICES[source]
        local, remote = sync.manifest(source), sync.manifest(target)
        keys = sync_delta.wanted({'notes': local}, {'notes': remote})['notes']
        stats = {'inserted': 0, 'updated': 0, 'skipped': 0}
        batches = list(sync.export(source, keys))
        self.device = DEVICES[target]
        for records in batches:
            for key, value in sync.import_records(json.loads(json.dumps(records)), target).items():
                stats[key] += value
        return stats

    def meet(self, first=A):
        """Sync both ways until nothing is left to send."""
        order = itertools.cycle(((first, B if first == A else A), (B if first == A else A, first)))
        quiet = 0
        for turn, (source, target) in enumerate(order):
            quiet = 0 if sum(self.send(source, target).values()) else quiet + 1
            if quiet == 2:
                return
            self.assertLess(turn, 8, 'the devices keep sending each other the same Notes')

    def same(self, note_id):
        """The Note as both devices show it, after checking they agree."""
        shown = []
        for workspace in (A, B):
            note = notes.get(note_id, workspace)
            shown.append(({key: note[key] for key in ('title', 'titled_by', 'body', 'summary', 'summary_current', 'picked',
                                                      'made_by', 'created_at', 'edited_at', 'trashed_at')},
                          [(v['body'], v['reason']) for v in notes.versions(note_id, workspace)]))
        self.assertEqual(shown[0], shown[1])
        self.assertEqual(sync.manifest(A), sync.manifest(B))
        return shown[0]

    def test_a_note_arrives_word_for_word_with_its_versions(self):
        note = self.on(A, notes.create, f'The token is {SECRET} until March.', 'Deploy')
        self.edit(A, note['id'], minutes=30, body=f'The new token is {SECRET} until April, says Dan.')
        self.meet()
        shown, versions = self.same(note['id'])
        self.assertIn(SECRET, shown['body'])
        self.assertEqual(versions, [(f'The token is {SECRET} until March.', 'edited')])
        self.edit(B, note['id'], minutes=2, body='Nothing secret any more, only the date in April.')
        self.meet()
        self.assertEqual(self.same(note['id'])[0]['body'], 'Nothing secret any more, only the date in April.')

    def test_a_final_save_from_an_old_window_syncs_as_a_version_only(self):
        note = self.on(A, notes.create, 'First draft', 'First title')
        self.edit(A, note['id'], body='New words')
        self.meet()
        with self.assertRaises(notes.Changed):
            self.on(A, notes.update, note['id'], revision=1, title='Last title', body='Last words', done=True)
        self.meet()
        shown, versions = self.same(note['id'])
        self.assertEqual((shown['body'], shown['title']), ('New words', 'First title'))
        self.assertEqual(versions, [('Last words', 'elsewhere')])
        self.assertEqual(notes.versions(note['id'], B)[0]['title'], 'Last title')

    def test_an_edit_that_saw_the_other_makes_no_version(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        for n in range(6):
            self.edit(A, note['id'], body=f'{TEXT} {n}')
            self.meet()
        self.assertEqual(self.same(note['id'])[1], [])

    def test_two_offline_edits_keep_both_texts_whichever_device_sends_first(self):
        for first in (A, B):
            note = self.on(A, notes.create, TEXT)
            self.meet()
            self.edit(B, note['id'], body=TEXT + ' Written on B.')
            self.edit(A, note['id'], body=TEXT + ' Written on A, later.')
            self.meet(first)
            shown, versions = self.same(note['id'])
            self.assertEqual(shown['body'], TEXT + ' Written on A, later.')
            self.assertIn((TEXT + ' Written on B.', 'elsewhere'), versions)
            for workspace in (A, B):
                kept = next(v for v in notes.versions(note['id'], workspace) if v['reason'] == 'elsewhere')
                back = self.on(workspace, notes.restore_version, note['id'], kept['number'],
                               revision=notes.get(note['id'], workspace)['revision'])
                self.assertEqual(back['body'], TEXT + ' Written on B.')

    def test_a_title_or_summary_written_later_does_not_beat_the_persons_words(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        self.edit(A, note['id'], body=TEXT + ' And pay by card.')
        self.now += 60
        with notes._db(B) as conn:
            conn.execute("UPDATE notes SET title='Sink', titled_by='model', summary='A plumber.', summary_of=revision, "
                         'summary_at=?, changed_at=? WHERE id=?', (self.now, self.now, note['id']))
        self.meet(B)
        shown, _ = self.same(note['id'])
        self.assertEqual(shown['body'], TEXT + ' And pay by card.')
        self.assertFalse(shown['summary_current'])

    def test_a_model_title_arrives_and_leaves_an_open_editor_alone(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        self.now += 60
        with notes._db(A) as conn:
            conn.execute("UPDATE notes SET title='Kitchen sink', titled_by='model', changed_at=?", (self.now,))
        before = notes.get(note['id'], B)['revision']
        self.meet()
        after = notes.get(note['id'], B)
        self.assertEqual((after['title'], after['titled_by'], after['revision']), ('Kitchen sink', 'model', before))
        self.assertFalse(after['searchable'])

    def test_an_open_editor_notices_words_from_the_other_device(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        self.edit(A, note['id'], body=TEXT + ' Bring tape.')
        self.meet()
        with self.assertRaises(notes.Changed):
            self.on(B, notes.update, note['id'], revision=1, body='Typed over the old text.')

    def test_trash_restore_and_a_picked_project_travel(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        self.on(A, notes.trash, note['id'])
        self.meet()
        self.assertTrue(self.same(note['id'])[0]['trashed_at'])
        self.on(B, notes.restore, note['id'])
        self.meet()
        self.assertIsNone(self.same(note['id'])[0]['trashed_at'])
        with patch('imprint.projects.assign'):
            self.on(B, notes.pick_project, note['id'], 'echo-ui')
        self.meet()
        self.assertTrue(self.same(note['id'])[0]['picked'])
        self.assertEqual(notes.picked_sources(A), {notes.source_of(note['id'])})

    def test_deleted_for_good_is_gone_everywhere_and_stays_gone(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        held_since = next(sync.export(B, [note['id']]))
        self.on(A, notes.trash, note['id'])
        self.on(A, notes.remove, note['id'])
        self.meet(B)
        for workspace in (A, B):
            with self.assertRaises(notes.NotFound):
                notes.get(note['id'], workspace)
            self.assertNotIn(b'plumber', config.person_notes_db_path(workspace).read_bytes())
        self.assertEqual(sync.manifest(A), sync.manifest(B))
        # Neither does a device that was away for months bring it back.
        self.now += 150 * 86400
        self.assertEqual(sync.import_records(held_since, A), {'inserted': 0, 'updated': 0, 'skipped': 1})

    def test_a_restore_elsewhere_beats_the_thirty_day_purge(self):
        note = self.on(A, notes.create, TEXT)
        self.on(A, notes.trash, note['id'])
        self.meet()
        self.on(B, notes.restore, note['id'], minutes=20 * 1440)
        self.now += 11 * 86400
        self.assertEqual(notes.purge_trash(A), 1)
        self.meet()
        self.assertIsNone(self.same(note['id'])[0]['trashed_at'])
        self.assertEqual(notes.get(note['id'], A)['body'], TEXT)

    def test_words_a_deletion_never_saw_go_to_the_trash_not_away(self):
        for first in (A, B):
            note = self.on(A, notes.create, TEXT)
            self.meet()
            self.edit(B, note['id'], body=TEXT + ' Only B has this.')
            self.on(A, notes.trash, note['id'])
            self.on(A, notes.remove, note['id'])
            self.meet(first)
            shown, _ = self.same(note['id'])
            self.assertEqual(shown['body'], TEXT + ' Only B has this.')
            self.assertTrue(shown['trashed_at'])

    def test_the_marker_of_a_deleted_note_ends_after_its_days(self):
        note = self.on(A, notes.create, TEXT)
        self.on(A, notes.trash, note['id'])
        self.on(A, notes.remove, note['id'])
        self.assertIn(note['id'], sync.manifest(A))
        self.now += (notes.REMOVED_DAYS - 1) * 86400
        notes.purge_trash(A)
        self.assertIn(note['id'], sync.manifest(A))
        self.now += 2 * 86400
        notes.purge_trash(A)
        self.assertEqual(sync.manifest(A), {})

    def test_an_ended_marker_is_not_handed_back_and_forth(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        self.on(A, notes.trash, note['id'])
        self.on(A, notes.remove, note['id'])
        self.now += 10 * 86400
        self.meet()
        late = next(sync.export(B, [note['id']]))
        self.now += (notes.REMOVED_DAYS - 10) * 86400
        self.assertEqual((sync.manifest(A), sync.manifest(B)), ({}, {}))
        notes.purge_trash(A)
        self.assertEqual(sync.import_records(late, A)['skipped'], 1)
        with notes._db(A) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM removed').fetchone()[0], 0)

    def test_the_days_in_the_trash_are_counted_by_this_devices_clock(self):
        for wrong in (-90 * 86400, 400 * 86400):
            with self.subTest(clock_off_by_days=wrong / 86400):
                self.now += wrong
                note = self.on(A, notes.create, TEXT)
                self.on(A, notes.trash, note['id'])
                self.now -= wrong
                self.send(A, B)
                self.assertTrue(notes.get(note['id'], B)['trashed_at'])
                self.now += 29 * 86400
                self.assertEqual(notes.purge_trash(B), 0)
                self.now += 86400
                self.assertEqual(notes.purge_trash(B), 1)

    def title_by_model(self, workspace, note_id, title='Kitchen sink'):
        with patch.object(notes, 'model_installed', return_value=True), patch.object(notes, '_ask', return_value={'title': title}):
            self.on(workspace, lambda **at: notes.write_title(note_id, at['workspace']))

    def test_a_note_from_a_clock_that_runs_ahead_still_keeps_what_is_replaced(self):
        self.ahead = {'device-a': 3 * 3600}
        note = self.on(A, notes.create, 'Draft: the very first words about the dinner.')
        for n in range(12):
            self.edit(A, note['id'], minutes=12, body=f'Draft {n}: wholly different words, number {n}, about the dinner.')
        self.meet()
        before = notes.get(note['id'], B)['body']
        self.edit(B, note['id'], minutes=5, body='The local model wrote all of it anew.', reason='tidied')
        self.assertEqual(notes.versions(note['id'], B)[0]['body'], before)
        self.meet()
        self.assertEqual(self.same(note['id'])[1][0], (before, 'tidied'))

    def test_sittings_are_counted_by_this_devices_clock(self):
        for ahead in (0, 5 * 3600, -5 * 3600):
            with self.subTest(hours=ahead / 3600):
                self.ahead = {'device-a': ahead}
                note = self.on(A, notes.create, TEXT)
                self.meet()
                for n in range(4):
                    self.edit(B, note['id'], minutes=40, body=f'{TEXT} Sitting {n}.')
                    self.edit(B, note['id'], minutes=2, body=f'{TEXT} Sitting {n}, a little more.')
                self.assertEqual([v['body'] for v in notes.versions(note['id'], B)],
                                 [f'{TEXT} Sitting {n}, a little more.' for n in (2, 1, 0)] + [TEXT])

    def test_the_searchable_copy_does_not_wait_for_another_devices_clock(self):
        self.ahead = {'device-a': 5 * 3600}
        note = self.on(A, notes.create, TEXT)
        self.meet()

        def due():
            with notes._db(B) as conn:
                row = conn.execute('SELECT index_at, settle_at FROM notes').fetchone()
            return row['index_at'] - self.now, row['settle_at'] - self.now
        self.edit(B, note['id'], body=TEXT + ' Bring tape.')
        self.assertEqual([round(wait) for wait in due()], [notes.INDEX_SECONDS, notes.SETTLE_SECONDS])
        self.edit(B, note['id'], body=TEXT + ' Bring more tape.', done=True)
        self.assertLessEqual(due()[1], 0)
        self.on(B, notes.trash, note['id'])
        self.assertLessEqual(due()[0], 0)

    def test_two_devices_behind_a_notes_stamp_still_exchange_their_edits(self):
        self.ahead = {'device-a': 5 * 3600}
        note = self.on(A, notes.create, TEXT)
        self.meet()
        self.ahead = {}
        self.edit(A, note['id'], body=TEXT + ' Written on A.')
        self.edit(B, note['id'], body=TEXT + ' Written on B.')
        self.meet()
        shown, versions = self.same(note['id'])
        self.assertEqual({shown['body'], *(body for body, _ in versions)} - {TEXT}, {TEXT + ' Written on A.', TEXT + ' Written on B.'})

    def test_a_title_by_the_model_does_not_bring_back_a_deleted_note(self):
        for first in (A, B):
            note = self.on(A, notes.create, TEXT)
            self.meet()
            self.on(A, notes.trash, note['id'])
            self.on(A, notes.remove, note['id'])
            self.title_by_model(B, note['id'])
            self.assertEqual(notes.get(note['id'], B)['title'], 'Kitchen sink')
            self.meet(first)
            for workspace in (A, B):
                with self.assertRaises(notes.NotFound):
                    notes.get(note['id'], workspace)
            self.assertEqual(sync.manifest(A), sync.manifest(B))

    def test_what_the_person_did_after_a_deletion_keeps_the_note(self):
        note = self.on(A, notes.create, TEXT)
        self.on(A, notes.trash, note['id'])
        self.meet()
        self.on(A, notes.remove, note['id'])
        marker = next(sync.export(A, [note['id']]))
        self.on(B, notes.restore, note['id'])
        # Whichever of the two has the newer stamp.
        marker[0]['changed_at'] = self.now + 60
        sync.import_records(marker, B)
        self.assertIsNone(notes.get(note['id'], B)['trashed_at'])
        self.meet()
        self.assertIsNone(self.same(note['id'])[0]['trashed_at'])

    def test_a_deletion_passed_on_says_all_it_had_seen(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        with notes._db(A) as conn:  # A third device's edit, which A saw and B did not.
            conn.execute('UPDATE notes SET edits=?, changed_at=changed_at+1',
                         (json.dumps({'device-a': self.now, 'device-c': self.now}),))
        self.on(A, notes.trash, note['id'])
        self.on(A, notes.remove, note['id'])
        self.meet()
        here, there = (next(sync.export(workspace, [note['id']]))[0] for workspace in (A, B))
        self.assertIn('device-c', there['edits'])
        self.assertEqual(here, there)

    def test_a_note_trashed_again_elsewhere_has_its_thirty_days_again(self):
        note = self.on(A, notes.create, TEXT)
        self.on(A, notes.trash, note['id'])
        self.meet()
        self.on(A, notes.restore, note['id'], minutes=20 * 1440)
        self.on(A, notes.trash, note['id'], minutes=5 * 1440)
        self.meet()
        self.now += 10 * 86400
        self.assertEqual(notes.purge_trash(B), 0)
        self.now += 20 * 86400
        self.assertEqual(notes.purge_trash(B), 1)

    def test_a_version_on_screen_can_be_restored_after_a_title_arrived(self):
        note = self.on(A, notes.create, TEXT)
        self.edit(A, note['id'], minutes=20, body='Other words about the bathroom tiles and their colour.')
        self.meet()
        shown = notes.get(note['id'], B), notes.versions(note['id'], B)
        self.title_by_model(A, note['id'])
        self.meet()
        self.assertEqual(notes.get(note['id'], B)['title'], 'Kitchen sink')
        back = self.on(B, notes.restore_version, note['id'], shown[1][0]['number'], revision=shown[0]['revision'])
        self.assertEqual(back['body'], TEXT)

    def test_any_mix_of_changes_ends_the_same_on_both(self):
        """Every order of three changes on each side, synced in between or not."""
        def edit(workspace, note_id):
            if not notes.get(note_id, workspace)['trashed_at']:
                self.edit(workspace, note_id, minutes=12, body=f'{TEXT} {workspace} {self.now}')

        def bin_it(workspace, note_id):
            self.on(workspace, notes.trash, note_id)

        def unbin(workspace, note_id):
            self.on(workspace, notes.restore, note_id)
        acts = (edit, bin_it, unbin)
        for one, two, three in itertools.product(acts, repeat=3):
            for between in (False, True):
                note = self.on(A, notes.create, TEXT)
                self.meet()
                one(A, note['id'])
                two(B, note['id'])
                if between:
                    self.send(A, B)
                three(A, note['id'])
                edit(B, note['id'])
                with self.subTest(order=(one.__name__, two.__name__, three.__name__), between=between):
                    self.meet(B)
                    self.same(note['id'])

    def test_a_long_note_goes_without_its_oldest_versions_and_settles(self):
        note = self.on(A, notes.create, 'A' * 3000)
        for letter in 'BCDEF':
            self.edit(A, note['id'], minutes=20, body=letter * 3000)
        with patch.object(sync, 'CHUNK_BYTES', 10_000):
            self.meet()
            self.assertEqual([v['body'][0] for v in notes.versions(note['id'], B)], ['E', 'D'])
            self.edit(B, note['id'], minutes=20, body='G' * 3000)
            self.meet()
        self.assertEqual(notes.get(note['id'], A)['body'][0], 'G')
        self.assertEqual([v['body'][0] for v in notes.versions(note['id'], A)], list('FEDCBA'))

    def test_what_is_not_a_note_is_skipped(self):
        self.on(A, notes.create, TEXT)
        record = next(sync.export(A, sync.manifest(A)))[0]
        for change in ({'id': '../etc'}, {'id': 7}, {'edits': []}, {'edits': {'bad device': 1}}, {'changed_at': float('nan')},
                       {'changed_at': -1}, {'body': None}, {'body': 'x' * (notes.MAX_BODY + 1)}, {'made_by': 'agent'},
                       {'titled_by': 'codex'}, {'versions': [{}]}, {'trashed_at': 'now'}, {'summary': 3},
                       {'changed_at': 10 ** 400}, {'edits': {'device-a': 10 ** 400}}, {'edited_at': 1e17},
                       {'removed': True, 'acted_at': 0, 'removed_at': 10 ** 400}):
            with self.subTest(change=str(change)[:60]):
                self.assertEqual(sync.import_records([{**record, **change}], B), {'inserted': 0, 'updated': 0, 'skipped': 1})
        self.assertEqual(sync.import_records(['text', None, {}], B)['skipped'], 3)
        self.assertEqual(notes.list_notes(B)['total'], 0)

    def test_off_means_neither_sent_nor_taken(self):
        self.on(A, notes.create, TEXT)
        with patch.dict(os.environ, {'IMPRINT_SYNC_NOTES': '0'}):
            self.assertEqual(sync.manifest(A), {})
            self.assertFalse(sync_delta.extras_offered()['notes'])
            self.assertNotIn('notes', sync_delta.paired_datasets())
        self.assertIn('notes', sync_delta.paired_datasets())

    def test_an_older_release_is_sent_none(self):
        self.assertNotIn('notes', sync_delta.extras_of({'core': True, 'core_tiers': True, 'registry': True, 'tasks': True}))
        self.assertIn('notes', sync_delta.extras_of({'notes': True}))
        self.assertNotIn('notes', sync_ws.ONE_SHOT_DATASETS)

    def test_a_note_goes_through_the_paired_exchange(self):
        note = self.on(A, notes.create, f'The token is {SECRET} until March.')
        with patch.object(organize, 'manifest', return_value={}):
            streams = list(sync_delta.export_chunks(A, {'notes': list(sync.manifest(A))}))
        self.assertEqual(len(streams), 1)
        path = Path(config.get_data_dir()) / 'stream.jsonl'
        path.write_text('\n'.join(streams[0]), encoding='utf-8')
        taken = sync_ws.process_import_buffer(str(path), B, datasets=frozenset(('memories', 'facts', 'notes')))
        self.assertEqual(taken['notes']['inserted'], 1)
        self.assertIn(SECRET, notes.get(note['id'], B)['body'])
        refused = sync_ws.process_import_buffer(str(path), B)
        self.assertEqual(refused['refused'], {'notes': 1})

    def test_an_open_page_notices_each_change_of_the_title_but_the_local_models_first(self):
        note = self.on(A, notes.create, TEXT)
        self.meet()
        revision = lambda: notes.get(note['id'], B)['revision']
        shown = revision()
        with notes._db(A) as conn:  # As `settle` does.
            conn.execute("UPDATE notes SET title='Plumber', titled_by='model', changed_at=?", (self.now,))
        self.meet()
        self.assertEqual((notes.get(note['id'], B)['title'], revision()), ('Plumber', shown))
        self.edit(A, note['id'], minutes=90, title='Kitchen sink')
        self.meet()
        self.assertEqual((notes.get(note['id'], B)['title'], revision()), ('Kitchen sink', shown + 1))
        before = notes.versions(note['id'], A)[0]
        self.assertEqual((before['title'], before['body']), ('Plumber', TEXT))
        self.on(A, notes.restore_version, note['id'], before['number'], revision=notes.get(note['id'], A)['revision'])
        self.meet()
        self.assertEqual((notes.get(note['id'], B)['title'], revision()), ('Plumber', shown + 2))

    def test_a_version_that_tidy_up_marks_says_so_on_both_devices(self):
        note = self.on(A, notes.create, TEXT)
        self.edit(A, note['id'], minutes=30, body='Pasted over everything, by accident.')
        self.edit(A, note['id'], body=TEXT)
        self.meet()
        self.assertIn((TEXT, 'edited'), self.same(note['id'])[1])
        self.edit(A, note['id'], body=TEXT + ' Tidied.', reason='tidied')
        self.meet()
        versions = self.same(note['id'])[1]
        self.assertEqual(versions[0], (TEXT, 'tidied'))
        self.assertNotIn((TEXT, 'edited'), versions)

    def test_one_exchange_brings_both_devices_to_the_same_notes(self):
        both = self.on(A, notes.create, TEXT)
        self.meet()
        here, there = self.on(A, notes.create, 'Only on A.'), self.on(B, notes.create, 'Only on B.')
        gone = self.on(A, notes.create, 'Deleted for good.')
        self.meet()
        self.on(B, notes.trash, gone['id'])
        self.on(B, notes.remove, gone['id'])
        self.edit(A, here['id'], body='Only on A, then edited there.')
        self.edit(A, both['id'], body=TEXT + ' Written on A.')
        self.edit(B, both['id'], body=TEXT + ' Written on B, later.')

        async def exchange():
            link, results = Link(None), ({}, {})

            async def end(side, workspace):
                async for _ in sync_delta.reconcile(
                        link.ends[side], workspace, {'notes': sync.manifest(workspace)}, provider=side == 0,
                        provider_sends=True, consumer_sends=True, cancel=asyncio.Event(), result=results[side],
                        extras=frozenset({'notes'})):
                    pass
            await asyncio.gather(end(0, A), end(1, B))
            return results
        with patch.object(organize, 'manifest', return_value={}):
            results = asyncio.run(exchange())
            self.assertEqual([result.get('refused') for result in results], [None, None])
            # Only the newer Note went; A merged its own words into it, and that goes back with the next exchange.
            for workspace in (A, B):
                self.assertEqual(notes.get(both['id'], workspace)['body'], TEXT + ' Written on B, later.')
            asyncio.run(exchange())
        self.assertEqual(sync.manifest(A), sync.manifest(B))
        for workspace in (A, B):
            self.assertEqual({note['id'] for note in notes.list_notes(workspace)['notes']}, {both['id'], here['id'], there['id']})
            self.assertEqual(notes.get(here['id'], workspace)['body'], 'Only on A, then edited there.')
            self.assertEqual(notes.get(both['id'], workspace)['body'], TEXT + ' Written on B, later.')
            self.assertIn((TEXT + ' Written on A.', 'elsewhere'),
                          [(v['body'], v['reason']) for v in notes.versions(both['id'], workspace)])


class CopiesTests(Fixture):
    """The searchable copy on the device a Note arrives at."""

    def found(self, workspace, note_id):
        client, coll = vs._ensure_collection(workspace)
        return '\n'.join(p.payload['content'] for p in client.scroll(coll, limit=500)[0]
                         if p.payload.get('source') == notes.source_of(note_id))

    def send(self):
        for records in sync.export(A, list(sync.manifest(A))):
            sync.import_records(json.loads(json.dumps(records)), B)

    def test_what_arrives_is_searchable_there_redacted_and_follows_each_change(self):
        config.register_workspace(B)
        note = notes.create(f'{TEXT} The token is {SECRET}.')
        self.send()
        self.keep()
        self.assertIn('plumber', self.found(B, note['id']))
        self.assertNotIn(SECRET, self.found(B, note['id']))
        self.assertTrue(notes.get(note['id'], B)['searchable'])
        note = notes.update(note['id'], revision=1, body='Order the new tiles for the bathroom floor instead.')
        self.send()
        self.keep()
        self.assertIn('tiles', self.found(B, note['id']))
        self.assertNotIn('plumber', self.found(B, note['id']))
        notes.trash(note['id'])
        self.send()
        self.keep()
        self.assertEqual(self.found(B, note['id']), '')
        notes.restore(note['id'])
        self.send()
        self.keep()
        self.assertIn('tiles', self.found(B, note['id']))
        notes.trash(note['id'])
        notes.remove(note['id'])
        self.send()
        self.assertEqual(self.found(B, note['id']), '')

    def test_a_note_echo_took_says_so_on_the_other_device_too(self):
        from imprint import device
        config.register_workspace(B)
        note = notes.create(TEXT, 'Sink', made_by='echo')
        self.keep()
        # Without Notes sync only the copy goes over, as a memory.
        client, coll = vs._ensure_collection(A)
        [copy] = [p.payload for p in client.scroll(coll, limit=500)[0] if p.payload.get('source') == notes.source_of(note['id'])]
        self.assertIn('doc_metadata', device.TRANSFER_FIELDS)
        record = {key: copy.get(key) for key in ('content', 'project', 'type', 'tags', 'source', 'chunk_index', 'timestamp',
                                                 *device.TRANSFER_FIELDS) if copy.get(key) is not None}
        vs.store_batch_precomputed([json.loads(json.dumps(record))], B)
        self.assertEqual(self.labels(B, note['id']), {('origin:note (taken by Echo)', 'T1')})
        # A copy from a release that says nothing is told apart once the Note is here.
        client.set_payload(vs._ensure_collection(B)[1], {'doc_metadata': {}}, points=[vs._point_uuid(copy['_mid'])])
        self.assertEqual(self.labels(B, note['id']), {('origin:note', 'T4')})
        self.send()
        self.keep()
        self.assertEqual(self.labels(B, note['id']), {('origin:note (taken by Echo)', 'T1')})
        self.assertEqual(notes.get(note['id'], B)['made_by'], 'echo')

    def labels(self, workspace, note_id):
        from imprint import origin
        client, coll = vs._ensure_collection(workspace)
        return {(origin.label(p.payload), origin.trust(p.payload)) for p in client.scroll(coll, limit=500)[0]
                if p.payload.get('source') == notes.source_of(note_id)}

    def hours(self):
        """A keeper, and what lets another hour pass for it."""
        clock = [time.time()]
        keeper = notes.Keeper(clock=lambda: clock[0])

        def hour():
            clock[0] += 3600
            for _ in range(3):
                keeper.step()
        hour()
        return hour

    def deleted_elsewhere(self, note_id):
        """A paired device that does not sync Notes deleted the memories of this Note's copy."""
        client, coll = vs._ensure_collection(A)
        local = {p.payload['_mid']: 0.0 for p in client.scroll(coll, limit=500)[0]
                 if p.payload.get('source') == notes.source_of(note_id)}
        gone = sync_deletions.apply(A, {'memories': {mid: time.time() + 60 for mid in local}}, {'memories': local})
        self.assertEqual(set(gone['memories']), set(local))
        self.assertEqual(self.found(A, note_id), '')

    def test_a_note_that_is_kept_here_is_searchable_again_after_its_copy_is_deleted_elsewhere(self):
        note, short = notes.create(TEXT), notes.create('Milk')
        binned, purged = notes.create(TEXT + ' Not any more.'), notes.create(TEXT + ' Out of search.')
        notes.trash(binned['id'])
        hour = self.hours()
        self.deleted_elsewhere(note['id'])
        self.deleted_elsewhere(purged['id'])
        workspace_policy.exclude(notes.source_of(purged['id']), 'source', False, A)
        for _ in range(3):
            hour()
        self.assertIn('plumber', self.found(A, note['id']))
        with notes._db(A) as conn:
            renewed = {row['id']: row['renewed'] for row in conn.execute('SELECT id, renewed FROM notes')}
        # Once; and what is to have no copy is left alone.
        self.assertEqual(renewed, {note['id']: 1, short['id']: 0, binned['id']: 0, purged['id']: 0})

    def test_a_missing_copy_is_renewed_after_an_hour_even_across_restarts(self):
        note = notes.create(TEXT)
        self.hours()
        self.deleted_elsewhere(note['id'])
        first = time.time() + 7200
        for elapsed in (0, 60, 3599, 3600):
            notes._READY.clear()
            keeper = notes.Keeper(clock=lambda: first + elapsed)
            keeper.step()
            if elapsed < 3600:
                self.assertEqual(self.found(A, note['id']), '')
        self.assertIn('plumber', self.found(A, note['id']))

    def test_a_copy_seen_again_starts_the_wait_over_if_it_disappears_again(self):
        note = notes.create(TEXT)
        hour = self.hours()
        self.deleted_elsewhere(note['id'])
        hour()
        notes._store_copy(A, notes.source_of(note['id']), TEXT, 'person')
        hour()
        self.deleted_elsewhere(note['id'])
        hour()
        self.assertEqual(self.found(A, note['id']), '')
        hour()
        self.assertIn('plumber', self.found(A, note['id']))

    def test_a_note_purged_from_search_on_one_device_does_not_stop_what_comes_after_it(self):
        config.register_workspace(B)
        note = notes.create(TEXT)
        self.send()
        hour = self.hours()
        purge.purge(notes.source_of(note['id']), workspace=B, kind='source', apply=True)
        self.deleted_elsewhere(note['id'])
        for _ in range(3):
            hour()
        self.assertIn('plumber', self.found(A, note['id']))  # Stored again, as the Note is still here.
        later = notes.create('Order the new tiles for the bathroom floor.')
        hour()
        client, coll = vs._ensure_collection(A)
        mids = [p.payload['_mid'] for p in client.scroll(coll, limit=500)[0] if p.payload['source'].startswith('note/')]
        self.assertEqual(len(mids), 2)
        path = Path(config.get_data_dir()) / 'stream.jsonl'
        for stream in sync_delta.export_chunks(A, {'memories': mids}):
            path.write_text('\n'.join(stream), encoding='utf-8')
            sync_ws.process_import_buffer(str(path), B)
        self.assertIn('tiles', self.found(B, later['id']))
        self.assertEqual(self.found(B, note['id']), '')
        self.assertIn('plumber', notes.get(note['id'], B)['body'])  # Out of search, not gone.

    def test_words_replaced_on_a_device_whose_notes_do_not_come_here_stay_replaced(self):
        # With sync.notes off here, that device's copy arrives as memories: first the old ones go, then the new ones come.
        note = notes.create(TEXT)
        hour = self.hours()
        self.deleted_elsewhere(note['id'])
        hour()
        self.assertEqual(self.found(A, note['id']), '')
        notes._store_copy(A, notes.source_of(note['id']), 'Order the new tiles for the bathroom floor instead.', 'person')
        for _ in range(3):
            hour()
        self.assertIn('tiles', self.found(A, note['id']))
        self.assertNotIn('plumber', self.found(A, note['id']))

    def test_a_device_gives_the_one_it_came_from_time_to_write_the_title(self):
        config.register_workspace(B)
        note = notes.create(TEXT)
        self.send()
        with notes._db(B) as conn:
            row = conn.execute('SELECT settle_at FROM notes').fetchone()
        self.assertGreater(row['settle_at'], time.time() + sync.TITLE_ELSEWHERE_SECONDS - 60)
        self.assertEqual(notes.get(note['id'], B)['title'], '')


if __name__ == '__main__':
    unittest.main()
