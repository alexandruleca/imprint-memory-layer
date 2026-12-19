"""Deletions that reach paired devices (ADR 0176): what is recorded, what is
asked of the other device, what it deletes, and what it refuses to import."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from qdrant_client import QdrantClient, models

from imprint import config, imprint_graph as kg, sync_deletions, vectorstore as vs


class DeletionRecordTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(config, 'get_data_dir', return_value=Path(directory.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_deletions_are_kept_per_workspace_with_the_later_time_until_retention(self):
        sync_deletions.record('work', ['m1', 'm2'], at=100.0)
        sync_deletions.record('work', {'m1': 50.0, 'm3': time.time()})
        sync_deletions.record('home', ['m1'], at=time.time())
        held = sync_deletions.held('work')
        self.assertEqual(sorted(held), ['m3'])  # 100 and 50 are past retention
        sync_deletions.record('work', {'m1': time.time() - 10})
        sync_deletions.record('work', {'m1': time.time() - 100})  # an older time does not win
        self.assertGreater(sync_deletions.held('work')['m1'], time.time() - 20)
        self.assertEqual(set(sync_deletions.held('home')), {'m1'})

    def test_only_keys_the_other_device_holds_are_named_and_never_what_is_held_here_again(self):
        now = time.time()
        sync_deletions.record('work', {'gone': now, 'secret': now, 'again': now})
        local = {'memories': {'again': 0.0, 'mine': 0.0}}
        remote = {'memories': {'gone': 0.0, 'again': 0.0, 'theirs': 0.0}}
        asked = sync_deletions.doomed('work', local, remote)
        # "secret" was never on the other device: its ID is not sent there.
        self.assertEqual(asked, {'memories': {'gone': now}, 'recordings': {}, 'reminders': {}})

    def test_incoming_memories_older_than_a_deletion_are_refused(self):
        sync_deletions.record('work', {'old': time.time()})
        deleted = sync_deletions.held('work')['old']
        records = [{'id': 'old', 'recorded_at': deleted - 60}, {'id': 'old-again', 'recorded_at': deleted - 60},
                   {'id': 'old', 'recorded_at': deleted + 60}]
        self.assertEqual(sync_deletions.blocked('work', records[:2]), {'old'})
        # Made again after the deletion, it is welcome.
        self.assertEqual(sync_deletions.blocked('work', records[2:]), set())
        self.assertEqual(sync_deletions.blocked('home', records), set())


class ClockSkewTests(unittest.TestCase):
    """ADR 0353: a deletion also covers the copy it deleted, by the time its
    origin recorded it, so the deleting device's clock does not decide."""

    M = 'm' * 32

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dirs = {side: Path(directory.name) / side for side in 'ab'}
        self.now = time.time()

    def on(self, side, fn, *args, **kwargs):
        with patch.object(config, 'get_data_dir', return_value=self.dirs[side]):
            return fn(*args, **kwargs)

    def deleted_on_a(self, recorded_at, clock):
        """The person deletes on a the copy of M recorded at ``recorded_at``
        while a's clock reads ``clock``: what a asks b, with the copies."""
        with patch.object(sync_deletions.time, 'time', return_value=clock):
            self.on('a', vs._propagate, 'w', [{'_mid': self.M, 'recorded_at': recorded_at}], 'all')
        asked = self.on('a', sync_deletions.doomed, 'w', {'memories': {}}, {'memories': {self.M: 0.0}})
        return asked, self.on('a', sync_deletions.copies_of, 'w', asked)

    def applied_on_b(self, held_at, asked, copies):
        """b holds M recorded at ``held_at`` and applies a's request: what it deletes."""
        deleted = []
        held = {'_mid': self.M, 'recorded_at': held_at}
        with patch.object(vs, 'retrieve_payloads', return_value=[held]), \
                patch.object(vs, 'delete_memories', side_effect=lambda ids, ws: deleted.extend(ids)):
            gone = self.on('b', sync_deletions.apply, 'w', asked, {'memories': {self.M: 0.0}}, copies)
        self.assertEqual(gone.get('memories', []), deleted)
        return deleted

    def test_a_deletion_on_a_device_whose_clock_lags_deletes_the_copy_and_keeps_it_out(self):
        # M was stored on b a minute ago and synced to a; a's clock runs 5 minutes behind.
        asked, copies = self.deleted_on_a(self.now - 60, clock=self.now - 300)
        self.assertEqual(asked['memories'], {self.M: self.now - 300})
        self.assertEqual(copies, {'memories': {self.M: self.now - 60}})
        self.assertEqual(self.applied_on_b(self.now - 60, asked, copies), [self.M])
        # b passes the deletion on with the copy it deleted.
        self.assertEqual(self.on('b', sync_deletions.deleted_copies, 'w'), {self.M: self.now - 60})
        # Sent again by a device that still holds it, a refuses it.
        self.assertEqual(self.on('a', sync_deletions.blocked, 'w', [{'id': self.M, 'recorded_at': self.now - 60}]),
                         {self.M})
        self.assertEqual(self.on('b', sync_deletions.blocked, 'w', [{'id': self.M, 'recorded_at': self.now - 60}]),
                         {self.M})

    def test_a_copy_stored_again_after_the_deletion_stays_and_syncs(self):
        asked, copies = self.deleted_on_a(self.now - 60, clock=self.now - 300)
        # b stored M again ten seconds after the deletion, by its own clock.
        self.assertEqual(self.applied_on_b(self.now + 10, asked, copies), [])
        self.assertEqual(self.on('a', sync_deletions.blocked, 'w', [{'id': self.M, 'recorded_at': self.now + 10}]),
                         set())

    def test_a_copy_recorded_on_its_own_before_the_deletion_still_goes_by_the_deletions_time(self):
        # The same file indexed on both devices: b's copy was recorded after
        # a's, before the deletion. Clocks agree, so the deletion's time covers it.
        asked, copies = self.deleted_on_a(self.now - 3600, clock=self.now)
        self.assertEqual(self.applied_on_b(self.now - 600, asked, copies), [self.M])
        self.assertEqual(self.on('a', sync_deletions.blocked, 'w', [{'id': self.M, 'recorded_at': self.now - 600}]),
                         {self.M})

    def test_a_deletion_without_the_copys_time_compares_its_own_time_as_before(self):
        # An older release records and sends only the time of the deletion.
        self.on('a', sync_deletions.record, 'w', [self.M], at=self.now - 300)
        asked = self.on('a', sync_deletions.doomed, 'w', {'memories': {}}, {'memories': {self.M: 0.0}})
        self.assertFalse(any(self.on('a', sync_deletions.copies_of, 'w', asked).values()))
        self.assertEqual(self.applied_on_b(self.now - 60, asked, None), [])
        self.assertEqual(self.applied_on_b(self.now - 400, asked, None), [self.M])
        # What b deleted travels on with the time its own copy was recorded.
        self.assertEqual(self.on('b', sync_deletions.deleted_copies, 'w'), {self.M: self.now - 400})

    def test_the_later_copy_is_kept_and_odd_times_are_ignored(self):
        for value in (None, 0, -5, float('nan'), float('inf'), True, '123', self.now - 50):
            self.on('a', sync_deletions.record, 'w', [self.M], copies={self.M: value})
        self.on('a', sync_deletions.record, 'w', [self.M], copies={self.M: self.now - 500})
        self.assertEqual(self.on('a', sync_deletions.deleted_copies, 'w'), {self.M: self.now - 50})
        # A copy's time sent by the other device is checked the same way.
        asked = {'memories': {self.M: self.now - 300}}
        self.assertEqual(self.applied_on_b(self.now - 60, asked, {'memories': {self.M: 'soon'}}), [])
        # And kept no longer than the deletion.
        self.on('a', sync_deletions.record, 'w', {'old': 100.0}, copies={'old': 90.0})
        self.assertNotIn('old', self.on('a', sync_deletions.deleted_copies, 'w'))


class OneWayTests(unittest.TestCase):
    """ADR 0365: a device that receives from another and never sends to it
    keeps refusing what it deleted while that device holds it, and that
    device stops offering it without deleting its own copy."""

    M = 'm' * 32

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(config, 'get_data_dir', return_value=Path(directory.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = time.time()
        self.old = [{'id': self.M, 'recorded_at': self.now - 3600}]
        # The pairings these refusals belong to; refuse() sweeps the rows of any other.
        from imprint import sync_pairs
        self.paired = {'b', 'c', 'd', 'b-w', 'b-v'}
        listed = patch.object(sync_pairs, 'pairs', side_effect=lambda **_: [{'id': pid} for pid in self.paired])
        listed.start()
        self.addCleanup(listed.stop)

    def later(self, days):
        return patch.object(sync_deletions, 'time', SimpleNamespace(time=lambda: self.now + days * 86400))

    def refused_from(self, pair, remote, workspace='w'):
        """What this device refuses of the manifest of ``pair``'s device, kept as a sync keeps it."""
        named = sync_deletions.doomed(workspace, {'memories': {}}, {'memories': remote}, refusals=True)
        copies = sync_deletions.copies_of(workspace, named, refusals=True)
        sync_deletions.refuse(workspace, pair, named, copies)
        return named['memories'], copies.get('memories', {})

    def test_a_refused_deletion_outlasts_its_retention_while_the_sender_holds_the_memory(self):
        sync_deletions.record('w', [self.M], at=self.now, copies={self.M: self.now - 3600})
        self.assertEqual(self.refused_from('b', {self.M: 0.0}), ({self.M: self.now}, {self.M: self.now - 3600}))
        with self.later(181):
            sync_deletions.record('w', ['other'])  # which drops expired deletions
            self.assertEqual(sync_deletions.blocked('w', self.old), {self.M})
            # Named to the sender again at the next sync, with the copy it deleted.
            self.assertEqual(self.refused_from('b', {self.M: 0.0}), ({self.M: self.now}, {self.M: self.now - 3600}))
            # A copy stored again later at its origin is welcome.
            self.assertEqual(sync_deletions.blocked('w', [{'id': self.M, 'recorded_at': self.now + 60}]), set())
            self.assertEqual(sync_deletions.blocked('v', self.old), set())  # another workspace
            # Once the sender no longer holds it, nothing keeps it.
            self.assertEqual(self.refused_from('b', {}), ({}, {}))
            self.assertEqual(sync_deletions.blocked('w', self.old), set())

    def test_a_kept_refusal_is_never_asked_of_another_device_as_a_deletion(self):
        # A device that applied it would record it already expired, keep
        # nothing and take the memory back from another sender (T-094b2 review).
        sync_deletions.record('w', [self.M], at=self.now, copies={self.M: self.now - 3600})
        self.refused_from('b', {self.M: 0.0})
        theirs = {'memories': {self.M: 0.0}}
        self.assertEqual(sync_deletions.doomed('w', {}, theirs)['memories'], {self.M: self.now})  # within 180 days
        with self.later(181):
            self.assertEqual(sync_deletions.doomed('w', {}, theirs)['memories'], {})
            self.assertEqual(sync_deletions.copies_of('w', {'memories': {self.M: self.now}}), {'memories': {}})
            self.assertEqual(sync_deletions.held('w'), {})
            # Still refused here, and named as refused.
            self.assertEqual(sync_deletions.blocked('w', self.old), {self.M})
            self.assertEqual(sync_deletions.doomed('w', {}, theirs, refusals=True)['memories'], {self.M: self.now})

    def test_removing_a_pairing_drops_what_was_kept_for_it(self):
        rid = 'r' * 32
        sync_deletions.record('w', [self.M], at=self.now)
        sync_deletions.record(None, [rid], dataset='recordings', at=self.now)
        named = sync_deletions.doomed('w', {}, {'memories': {self.M: 0.0}, 'recordings': {rid: 1.0}}, refusals=True)
        for pair in ('b', 'c', 'd'):
            sync_deletions.refuse('w', pair, named)
        sync_deletions.forget_pairs(['b', 'c'])
        with self.later(181):
            self.assertEqual(sync_deletions.held('w', refusals=True), {self.M: self.now})
            sync_deletions.forget_pairs(['d'])
            self.assertEqual(sync_deletions.held('w', refusals=True), {})
            self.assertEqual(sync_deletions.held(None, 'recordings', refusals=True), {})
            self.assertEqual(sync_deletions.blocked('w', self.old), set())
        sync_deletions.forget_pairs([])

    def test_each_pairing_keeps_what_its_device_still_holds(self):
        sync_deletions.record('w', [self.M], at=self.now)
        self.refused_from('b', {self.M: 0.0})
        self.refused_from('c', {self.M: 0.0})
        with self.later(181):
            self.refused_from('b', {})
            self.assertEqual(sync_deletions.blocked('w', self.old), {self.M})
            self.refused_from('c', {})
            self.assertEqual(sync_deletions.blocked('w', self.old), set())

    def test_a_deletion_no_sender_still_offers_expires_as_before(self):
        sync_deletions.record('w', [self.M], at=self.now)
        self.refused_from('b', {'other': 0.0})
        with self.later(181):
            self.assertEqual(sync_deletions.blocked('w', self.old), set())

    def test_refused_recordings_are_kept_for_every_workspace(self):
        rid = 'r' * 32
        sync_deletions.record(None, [rid], dataset='recordings', at=self.now, copies={rid: self.now - 60})
        named = sync_deletions.doomed('w', {}, {'recordings': {rid: 1.0, rid + '#audio': 9.0}}, refusals=True)
        self.assertEqual(named['recordings'], {rid: self.now})
        sync_deletions.refuse('w', 'b-w', named, sync_deletions.copies_of('w', named, refusals=True))
        # The same device paired in another workspace, both ways: nothing kept there.
        sync_deletions.refuse('v', 'b-v', {})
        with self.later(181):
            self.assertEqual(sync_deletions.held(None, 'recordings', refusals=True), {rid: self.now})
            self.assertEqual(sync_deletions.deleted_copies('v', 'recordings', refusals=True), {rid: self.now - 60})
            self.assertEqual(sync_deletions.held(None, 'recordings'), {})

    def test_a_refused_recording_stays_refused_while_the_sender_does_not_list_it(self):
        """ADR 0385: the recordings manifest lists finished recordings only,
        and none while recordings do not sync, so a recording missing from it
        may still be held there; its refusal lasts until this device holds
        it again or the pairing ends."""
        rid = 'r' * 32
        sync_deletions.record(None, [rid], dataset='recordings', at=self.now, copies={rid: self.now - 60})
        listed = {'recordings': {rid: 1.0}}
        named = sync_deletions.doomed('w', {}, listed, refusals=True)
        sync_deletions.refuse('w', 'b', named, sync_deletions.copies_of('w', named, refusals=True))
        # Transcribing there, so not listed; then recordings stop syncing between the two.
        sync_deletions.refuse('w', 'b', sync_deletions.doomed('w', {}, {'recordings': {}}, refusals=True))
        sync_deletions.refuse('w', 'b', {}, datasets=('memories',))
        with self.later(181):
            sync_deletions.record('w', ['other'])  # which drops expired deletions
            self.assertEqual(sync_deletions.held(None, 'recordings', refusals=True), {rid: self.now})
            # Listed again, it is still refused and named as refused.
            self.assertEqual(sync_deletions.doomed('w', {}, listed, refusals=True)['recordings'], {rid: self.now})
            # Held here again, it is refused no longer.
            sync_deletions.refuse('w', 'b', {}, held={'recordings': {rid: 1.0}})
            self.assertEqual(sync_deletions.held(None, 'recordings', refusals=True), {})

    def test_what_a_removed_pairing_kept_is_swept_by_a_two_way_sync_too(self):
        sync_deletions.record('w', [self.M], at=self.now)
        self.refused_from('gone', {self.M: 0.0})
        self.paired.discard('gone')
        with self.later(181):
            sync_deletions.stop_refusing('b')  # every sync of a pairing that also sends
            self.assertEqual(sync_deletions.blocked('w', self.old), set())

    def test_what_a_removed_pairing_kept_is_swept_by_the_next_refusal(self):
        sync_deletions.record('w', [self.M], at=self.now)
        self.refused_from('gone', {self.M: 0.0})
        self.paired.discard('gone')  # removed while its sync was still under way
        with self.later(181):
            self.assertEqual(sync_deletions.blocked('w', self.old), {self.M})
            self.refused_from('b', {})
            self.assertEqual(sync_deletions.blocked('w', self.old), set())

    def test_the_sender_withholds_only_the_copies_a_refusal_covers_and_deletes_nothing(self):
        from imprint import recordings
        old, newer, rid = 'o' * 32, 'n' * 32, 'r' * 32
        refused = {'memories': {old: self.now, newer: self.now, 'unknown': self.now}, 'recordings': {rid: self.now}}
        local = {'memories': {old: 0.0, newer: 0.0}, 'recordings': {rid: 1.0}}
        copies = {'memories': {old: self.now - 30, newer: 'soon'}}
        payloads = [{'_mid': old, 'recorded_at': self.now - 30}, {'_mid': newer, 'recorded_at': self.now + 30}]
        with patch.object(vs, 'retrieve_payloads', return_value=payloads), \
                patch.object(vs, 'delete_memories') as delete, \
                patch.object(recordings, 'get', return_value={'started_at': self.now - 10}):
            self.assertEqual(sync_deletions.withheld('w', refused, local, copies),
                             {'memories': {old}, 'recordings': {rid}})
            # The copy recorded after the deletion is offered.
            self.assertEqual(sync_deletions.withheld('w', {'memories': {newer: self.now}}, local, {}), {})
        delete.assert_not_called()
        self.assertEqual(sync_deletions.held('w'), {})
        self.assertEqual(sync_deletions.held(None, 'recordings'), {})


class StoreCase(unittest.TestCase):
    """A real (in-memory) Qdrant collection, as the storage tests use."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.client = QdrantClient(':memory:')
        patches = [patch.object(config, 'get_data_dir', return_value=Path(directory.name)),
                   patch.object(vs, '_get_client', return_value=self.client),
                   patch.object(vs, '_wal_log'), patch.object(config, 'EMBEDDING_DIM', 3),
                   patch('imprint.embeddings.embed_documents_batch', side_effect=lambda texts: [[1., 0., 0.] for _ in texts]),
                   patch('imprint.embeddings.embed_document', return_value=[1., 0., 0.]),
                   patch('imprint.embeddings.embed_query', return_value=[1., 0., 0.]),
                   patch('imprint.tagger.derive_zero_shot', return_value=[]),
                   patch.object(self.client, 'create_payload_index')]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        vs._collections_ready.clear()
        vs._id_caches.clear()
        self.addCleanup(vs._collections_ready.clear)
        self.addCleanup(vs._id_caches.clear)
        self.addCleanup(kg._close_all)  # Windows cannot delete an open database
        self.workspace = config.get_active_workspace()

    def store(self, texts, source='project/app.py', project='project'):
        records = [{'content': text, 'project': project, 'source': source, 'source_type': 'file', 'chunk_index': i}
                   for i, text in enumerate(texts)]
        vs.store_batch(records)
        return self.ids(source)

    def ids(self, source=None):
        client, coll = vs._ensure_collection()
        points, _ = client.scroll(coll, limit=100, with_payload=['_mid', 'source'])
        return sorted(p.payload['_mid'] for p in points if source is None or p.payload['source'] == source)

    def from_elsewhere(self, mids):
        client, coll = vs._ensure_collection()
        client.set_payload(coll, {'recorded_device': {'id': 'otherdevice', 'name': 'other', 'os': 'linux'}},
                           points=[vs._point_uuid(mid) for mid in mids])

    def recorded(self):
        return set(sync_deletions.held(self.workspace))


class LocalDeletionTests(StoreCase):
    def test_the_users_deletion_of_any_memory_is_recorded(self):
        first, second = self.store(['alpha chunk', 'beta chunk'])
        self.from_elsewhere([second])
        client, coll = vs._ensure_collection()
        client.set_payload(coll, {'recorded_at': 1234.5}, points=[vs._point_uuid(second)])
        self.assertTrue(vs.delete(first))
        self.assertTrue(vs.delete(second))
        self.assertEqual(self.recorded(), {first, second})
        # Each with the time its origin recorded it (ADR 0353).
        copies = sync_deletions.deleted_copies(self.workspace)
        self.assertEqual(copies[second], 1234.5)
        self.assertGreater(copies[first], time.time() - 60)

    def test_a_source_deletion_records_all_own_or_none_as_asked(self):
        mine, theirs = self.store(['first part', 'second part'], source='recording/r1')
        self.from_elsewhere([theirs])
        vs.delete_by_source('recording/r1', propagate='own')
        self.assertEqual(self.recorded(), {mine})
        kept = self.store(['a file that is gone'], source='project/gone.py')
        vs.delete_by_source('project/gone.py')  # A file gone from disk: nothing travels.
        self.assertTrue(kept and not set(kept) & self.recorded())
        everything = self.store(['meeting part one', 'meeting part two'], source='recording/r2')
        self.from_elsewhere(everything[:1])
        vs.delete_by_source('recording/r2', propagate='all')
        self.assertTrue(set(everything) <= self.recorded())
        with self.assertRaises(ValueError):
            vs._propagate(None, [], 'some')

    def test_a_purge_records_each_copys_time_so_a_lagging_clock_keeps_it(self):
        from imprint import purge
        now = time.time()
        mine, theirs = self.store(['purged first part', 'purged second part'], source='project/purged.py')
        self.from_elsewhere([theirs])
        client, coll = vs._ensure_collection()
        client.set_payload(coll, {'recorded_at': now - 60}, points=[vs._point_uuid(theirs)])
        with patch.object(sync_deletions.time, 'time', return_value=now - 300):  # This device's clock lags.
            purge.purge('project/purged.py', kind='source', apply=True)
        self.assertEqual(self.recorded(), {mine, theirs})
        self.assertEqual(sync_deletions.deleted_copies(self.workspace)[theirs], now - 60)
        # The other device's copy, recorded after this device's clock, is still refused.
        self.assertEqual(sync_deletions.blocked(self.workspace, [{'id': theirs, 'recorded_at': now - 60}]), {theirs})

    def test_a_new_version_of_a_source_records_only_the_replaced_chunks_this_device_recorded(self):
        old = self.store(['version one first', 'version one second'], source='project/app.py')
        self.from_elsewhere(old[1:])
        client, coll = vs._ensure_collection()
        client.set_payload(coll, {'recorded_at': 4321.0}, points=[vs._point_uuid(old[0])])
        vs.replace_source([{'content': 'version two', 'project': 'project', 'source': 'project/app.py',
                            'source_type': 'file', 'chunk_index': 0}], 'project/app.py', 'project')
        self.assertEqual(self.recorded(), {old[0]})
        self.assertEqual(sync_deletions.deleted_copies(self.workspace), {old[0]: 4321.0})


class ApplyTests(StoreCase):
    def test_copies_older_than_the_deletion_go_and_the_deletion_travels_on(self):
        old, newer = self.store(['deleted over there', 'made again here later'])
        client, coll = vs._ensure_collection()
        now = time.time()
        client.set_payload(coll, {'recorded_at': now - 3600}, points=[vs._point_uuid(old)])
        client.set_payload(coll, {'recorded_at': now + 60}, points=[vs._point_uuid(newer)])
        local = {'memories': {old: 0.0, newer: 0.0}}
        gone = sync_deletions.apply(self.workspace, {'memories': {old: now, newer: now, 'unknown': now}}, local)
        self.assertEqual(gone, {'memories': [old]})
        self.assertEqual(self.ids(), [newer])
        # Recorded with the other device's time, so it reaches devices beyond,
        # and with the time this copy was recorded (ADR 0353).
        self.assertEqual(sync_deletions.held(self.workspace), {old: now})
        self.assertEqual(sync_deletions.deleted_copies(self.workspace), {old: now - 3600})

    def test_a_request_to_delete_more_than_half_a_workspace_is_refused_whole(self):
        local = {'memories': {f'm{i}': 0.0 for i in range(500)}}
        asked = {'memories': {f'm{i}': time.time() for i in range(300)}}
        with patch.object(vs, 'delete_memories') as delete:
            with self.assertRaises(sync_deletions.MassDeletion) as refused:
                sync_deletions.apply(self.workspace, asked, local)
        delete.assert_not_called()
        self.assertEqual((refused.exception.asked, refused.exception.held), (300, 500))
        self.assertIn('kept', str(refused.exception))


class ImportGuardTests(StoreCase):
    def test_a_sync_import_skips_memories_this_device_deleted(self):
        from imprint import sync_ws
        sync_deletions.record(self.workspace, {'d' * 16: time.time()})
        record = lambda mid, at: {'id': mid, 'content': f'text {mid}', 'project': 'p', 'source': 'p/x.md',
                                  'vector': [1., 0., 0.], 'recorded_at': at}  # noqa: E731
        stream = Path(tempfile.mkdtemp()) / 'stream.jsonl'
        self.addCleanup(lambda: stream.unlink(missing_ok=True))
        stream.write_text('\n'.join(json.dumps(frame) for frame in [
            {'kind': 'meta', 'datasets': {'memories': 2}},
            {'kind': 'batch', 'dataset': 'memories', 'records': [record('d' * 16, 1.0), record('e' * 16, 1.0)]},
            {'kind': 'done'}]))
        with patch.object(vs, 'store_batch_precomputed', return_value=(1, 0, 0)) as store:
            stats = sync_ws.process_import_buffer(str(stream), self.workspace)
        self.assertEqual([p['id'] for p in store.call_args.args[0]], ['e' * 16])
        self.assertEqual(stats['memories'], {'inserted': 1, 'updated': 0, 'skipped': 1})

    def arrive(self, *records):
        """Memories as another device sends them, with its own paths marked as local to it."""
        from imprint import sync_ws
        stream = Path(tempfile.mkdtemp()) / 'stream.jsonl'
        self.addCleanup(lambda: stream.unlink(missing_ok=True))
        stream.write_text('\n'.join(json.dumps(frame) for frame in [
            {'kind': 'batch', 'dataset': 'memories', 'records': [
                {'id': vs._make_id(text, 'project', source), 'content': text, 'project': 'project', 'source': source, 'vector': [1., 0., 0.],
                 'recorded_at': time.time() + 60, 'source_path': path, 'source_path_local': True,
                 'source_device': {'id': 'otherdevice', 'name': 'other', 'os': 'linux'}}
                for source, text, path in records]},
            {'kind': 'done'}]))
        return sync_ws.process_import_buffer(str(stream), self.workspace)['memories']

    def sources(self):
        client, coll = vs._ensure_collection()
        return {p.payload['source'] for p in client.scroll(coll, limit=100, with_payload=['source'])[0]}

    def test_a_source_purged_here_and_changed_elsewhere_stays_out_and_the_rest_still_arrives(self):
        from imprint import purge
        self.store(['the plan as it was'], source='project/plan.md')
        purge.purge('project/plan.md', kind='source', apply=True)
        taken = self.arrive(('project/plan.md', 'the plan, changed over there', ''), ('project/later.md', 'a later document', ''))
        self.assertEqual(taken, {'inserted': 1, 'updated': 0, 'skipped': 1})
        self.assertEqual(self.sources(), {'project/later.md'})
        self.assertEqual(self.arrive(('project/plan.md', 'changed once more', '')), {'inserted': 0, 'updated': 0, 'skipped': 1})

    def test_a_fact_from_a_source_purged_here_stays_out_and_the_rest_still_arrives(self):
        from imprint import purge, sync_ws
        kg.add('gate', 'opens with', 'a key', source='project/plan.md')
        purge.purge('project/plan.md', kind='source', apply=True)
        self.assertEqual(kg.query('gate'), [])
        stream = Path(tempfile.mkdtemp()) / 'stream.jsonl'
        self.addCleanup(lambda: stream.unlink(missing_ok=True))
        stream.write_text('\n'.join(json.dumps(frame) for frame in [
            {'kind': 'batch', 'dataset': 'facts', 'records': [
                {'subject': subject, 'predicate': 'opens with', 'object': 'a key', 'valid_from': 1000.0 + n, 'source': source}
                for n, (subject, source) in enumerate((('gate', 'project/plan.md'), ('shed', 'project/later.md'), ('barn', '')))]},
            {'kind': 'done'}]))
        stats = sync_ws.process_import_buffer(str(stream), self.workspace)
        self.assertEqual(stats['facts'], {'inserted': 2, 'updated': 0, 'skipped': 1})
        self.assertEqual([len(kg.query(subject)) for subject in ('gate', 'shed', 'barn')], [0, 1, 1])

    def test_a_folder_purged_here_is_not_the_other_devices_folder_of_the_same_name(self):
        from imprint import purge
        with tempfile.TemporaryDirectory() as folder:
            purge.purge(folder, kind='path', apply=True)
            taken = self.arrive(('project/app.py', 'their own copy of the project', f'{folder}/app.py'))
        self.assertEqual((taken['inserted'], self.sources()), (1, {'project/app.py'}))


class PeerClockTests(StoreCase):
    """A deletion's time from another device is held to at most a day past
    this device's clock, and a copy counts as recorded at most a day after it
    was first stored here (ADR 0384); copies' own times stay as their origins
    recorded them, so a deletion still matches the copy it deleted."""

    FAR = 4e9  # a clock decades ahead

    def test_a_deletion_dated_far_ahead_is_kept_at_the_bound_and_expires(self):
        from imprint import peer_clock
        held, = self.store(['deleted over there with a clock far ahead'])
        now = time.time()
        gone = sync_deletions.apply(self.workspace, {'memories': {held: self.FAR}}, {'memories': {held: 0.0}})
        self.assertEqual(gone, {'memories': [held]})
        kept = sync_deletions.held(self.workspace)[held]
        self.assertLessEqual(kept, peer_clock.latest())
        self.assertGreaterEqual(kept, now + peer_clock.AHEAD - 5)
        later = kept + sync_deletions.RETENTION + 1
        with patch.object(time, 'time', return_value=later):
            self.assertEqual(sync_deletions.held(self.workspace), {})

    def test_a_deletion_kept_from_before_the_bound_is_held_to_it_once(self):
        from imprint import peer_clock
        sync_deletions.record(self.workspace, {'a' * 16: self.FAR}, copies={'a' * 16: self.FAR})
        sync_deletions._bounded.clear()
        self.assertLessEqual(sync_deletions.held(self.workspace)['a' * 16], peer_clock.latest() + 1)
        # The copy's own time is its origin's, and stays.
        self.assertEqual(sync_deletions.deleted_copies(self.workspace)['a' * 16], self.FAR)

    def test_a_refusal_dated_far_ahead_is_kept_at_the_bound(self):
        from imprint import peer_clock, sync_pairs
        with patch.object(sync_pairs, 'pairs', return_value=[{'id': 'pair-1'}]):
            sync_deletions.refuse(self.workspace, 'pair-1', {'memories': {'b' * 16: self.FAR}})
        self.assertLessEqual(sync_deletions.held(self.workspace, refusals=True)['b' * 16], peer_clock.latest())

    def test_a_copy_stored_far_ahead_of_its_arrival_is_reached_by_a_later_deletion(self):
        stored = {'recorded_at': self.FAR, 'timestamp': time.time()}
        two_days = time.time() + 2 * 86400
        self.assertTrue(sync_deletions.covers(two_days, None, sync_deletions.copy_time(stored),
                                              sync_deletions.copy_latest(stored)))
        # Without the bound it would count as recorded decades from now.
        self.assertFalse(sync_deletions.covers(two_days, None, sync_deletions.copy_time(stored)))

    def test_a_deletion_from_another_device_reaches_a_copy_stored_long_before_its_time(self):
        """A copy stored here three days ago whose origin dated it decades
        ahead counts as recorded a day after it arrived, so a deletion made
        now reaches it."""
        mid, = self.store(['stored three days ago, dated decades ahead'])
        client, coll = vs._ensure_collection()
        now = time.time()
        client.set_payload(coll, {'recorded_at': self.FAR, 'timestamp': now - 3 * 86400},
                           points=[vs._point_uuid(mid)])
        gone = sync_deletions.apply(self.workspace, {'memories': {mid: now}}, {'memories': {mid: 0.0}})
        self.assertEqual(gone, {'memories': [mid]})
        self.assertEqual(self.ids(), [])

    def test_a_copy_from_a_clock_days_ahead_is_deleted_on_its_origin_and_kept_out(self):
        """The person deletes here a memory a device whose clock ran three days
        ahead recorded: the deletion carries that copy's own time, so the origin
        deletes its copy and this device refuses it back."""
        ahead = time.time() + 3 * 86400
        mid, = self.store(['recorded on a clock three days ahead'])
        client, coll = vs._ensure_collection()
        client.set_payload(coll, {'recorded_at': ahead}, points=[vs._point_uuid(mid)])
        vs.delete(mid)
        deleted, copies = sync_deletions.held(self.workspace), sync_deletions.deleted_copies(self.workspace)
        self.assertEqual(copies[mid], ahead)
        # On the origin, whose copy carries the same time.
        self.assertTrue(sync_deletions.covers(deleted[mid], copies[mid], ahead))
        # And sent back from it, it stays out.
        self.assertEqual(sync_deletions.blocked(self.workspace, [{'id': mid, 'recorded_at': ahead}]), {mid})


if __name__ == '__main__':
    unittest.main()
