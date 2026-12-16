"""The person's Notes: the store, the searchable copy, titles and tidying by
the local model, where a Note belongs, and the dashboard's API."""
import json
import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from qdrant_client import QdrantClient, models

from imprint import cli_viz, config, dashboard_auth, imprint_graph as kg, organize, person_notes as notes, projects
from imprint import source_snapshots, vectorstore as vs
from dashboard_client import dashboard_client

SECRET = 'ghp_' + 'a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8'
TEXT = 'Call the plumber about the kitchen sink before the guests arrive on Friday.'


class Fixture(unittest.TestCase):
    """In-memory Qdrant in a temporary data directory, and no local model."""

    def setUp(self):
        self.data = tempfile.TemporaryDirectory()
        self.addCleanup(self.data.cleanup)
        self.client = QdrantClient(':memory:')
        self.addCleanup(self.client.close)
        for item in [patch.object(config, 'get_data_dir', return_value=Path(self.data.name)),
                     patch.object(vs, '_get_client', return_value=self.client),
                     patch.object(config, 'EMBEDDING_DIM', 3),
                     patch('imprint.embeddings.embed_documents_batch',
                           side_effect=lambda texts: [[1., 0., 0.] for _ in texts]),
                     patch('imprint.embeddings.embed_document', return_value=[1., 0., 0.]),
                     patch('imprint.tagger.derive_zero_shot', return_value=[]),
                     patch.object(self.client, 'create_payload_index'),
                     patch.object(organize, '_model_available', return_value=False),
                     patch.object(organize, '_model', return_value=None),
                     patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})]:
            item.start()
            self.addCleanup(item.stop)
        self.addCleanup(kg._close_all)
        for clear in (vs._collections_ready.clear, vs._id_caches.clear, cli_viz.reset_cache, notes._READY.clear):
            clear()
            self.addCleanup(clear)
        vs.store_batch([
            {'content': 'The checkout-service books orders through Nexus.', 'project': 'checkout-service',
             'source': 'docs/booking.md', 'type': 'architecture'},
            {'content': 'Render the voice avatar with WebGL.', 'project': 'echo-ui', 'source': 'src/avatar.ts',
             'type': 'architecture'}])

    def copies(self, note_id):
        """The searchable copy's text and projects."""
        client, coll = vs._ensure_collection()
        found = [p.payload for p in client.scroll(coll, limit=500, with_payload=True)[0]
                 if p.payload.get('source') == notes.source_of(note_id)]
        return '\n'.join(p['content'] for p in found), {p['project'] for p in found}

    def keep(self, *, after=3600.0):
        """Run a keeper as if ``after`` seconds had passed, until nothing is due."""
        keeper = notes.Keeper(clock=lambda: time.time() + after)
        for _ in range(6):
            if keeper.step() > 1:
                break
        return keeper

    def while_storing(self, action):
        """Do something once, while a searchable copy is being embedded."""
        waiting = [action]

        def embed(texts):
            if waiting:
                waiting.pop()()
            return [[1., 0., 0.] for _ in texts]
        return patch('imprint.embeddings.embed_documents_batch', side_effect=embed)

    def answering(self, *answers):
        """A local model that gives these answers; returns the prompts it read."""
        prompts, waiting = [], list(answers)

        def complete(llm, prompt, **options):
            prompts.append(prompt)
            answer = waiting.pop(0)
            return json.dumps(answer(prompt) if callable(answer) else answer)
        for item in (patch.object(organize, '_model_available', return_value=True),
                     patch.object(organize, '_model', return_value=object()),
                     patch('imprint.local_llm.fit_messages'), patch('imprint.local_llm.complete', side_effect=complete)):
            item.start()
            self.addCleanup(item.stop)
        return prompts


class StoreTests(Fixture):
    def test_a_note_is_created_read_edited_and_listed(self):
        note = notes.create(TEXT)
        self.assertEqual((note['title'], note['heading'], note['project'], note['revision']),
                         ('', TEXT, 'notes', 1))
        edited = notes.update(note['id'], revision=1, title='  Kitchen   sink ', body=TEXT + '\r\nBring tape.')
        self.assertEqual((edited['title'], edited['titled_by'], edited['revision']), ('Kitchen sink', 'person', 2))
        self.assertEqual(edited['body'], TEXT + '\nBring tape.')
        other = notes.create('Milk, eggs and bread for the week.')
        listed = notes.list_notes()
        self.assertEqual([n['id'] for n in listed['notes']], [other['id'], note['id']])
        self.assertEqual((listed['total'], listed['projects']), (2, {'notes': 2}))
        self.assertEqual([n['id'] for n in notes.list_notes(query='bring  TAPE')['notes']], [note['id']])

    def test_a_stale_revision_overwrites_nothing(self):
        note = notes.create(TEXT)
        notes.update(note['id'], revision=1, body='Written in the first window, and kept.')
        with self.assertRaises(notes.Changed):
            notes.update(note['id'], revision=1, body='Written in the second window.')
        self.assertEqual(notes.get(note['id'])['body'], 'Written in the first window, and kept.')

    def test_workspaces_are_apart(self):
        config.switch_workspace('work')
        config.switch_workspace('default')
        note = notes.create(TEXT, workspace='work')
        self.assertEqual(notes.list_notes()['total'], 0)
        self.assertEqual(notes.list_notes('work')['total'], 1)
        with self.assertRaises(notes.NotFound):
            notes.get(note['id'])

    def test_one_sitting_is_one_version_and_ten_are_kept(self):
        note = notes.create('Draft 0')
        for number in range(1, 4):
            note = notes.update(note['id'], revision=note['revision'], body=f'Draft {number}')
        self.assertEqual(notes.versions(note['id']), [])
        with patch.object(notes, 'SITTING_SECONDS', 0):
            for number in range(4, 16):
                note = notes.update(note['id'], revision=note['revision'], body=f'Draft {number}')
        kept = [v['body'] for v in notes.versions(note['id'])]
        self.assertEqual(kept, [f'Draft {n}' for n in range(14, 4, -1)])

    def test_restoring_a_version_keeps_the_text_it_replaces(self):
        note = notes.create('The first text of the note.')
        with patch.object(notes, 'SITTING_SECONDS', 0):
            note = notes.update(note['id'], revision=1, body='The second text of the note.')
        first = notes.versions(note['id'])[0]
        back = notes.restore_version(note['id'], first['number'], revision=note['revision'])
        self.assertEqual(back['body'], 'The first text of the note.')
        latest = notes.versions(note['id'])[0]
        self.assertEqual((latest['body'], latest['reason']), ('The second text of the note.', 'restored'))

    def test_a_title_brought_back_keeps_who_wrote_it(self):
        note = notes.create(TEXT)
        with notes._db('default') as conn:
            conn.execute("UPDATE notes SET title='Kitchen sink', titled_by='model'")
        with patch.object(notes, 'SITTING_SECONDS', 0):
            note = notes.update(note['id'], revision=1, title='Plumber', body=TEXT + ' Bring tape.')
        self.assertEqual(note['titled_by'], 'person')
        back = notes.restore_version(note['id'], notes.versions(note['id'])[0]['number'], revision=note['revision'])
        self.assertEqual((back['title'], back['titled_by']), ('Kitchen sink', 'model'))

    def test_a_search_finds_words_typed_without_their_accents(self):
        note = notes.create('Du mașina la service în Brașov.')
        for query in ('masina', 'MAȘINA', 'in brasov', 'mașina'):
            with self.subTest(query=query):
                self.assertEqual([n['id'] for n in notes.list_notes(query=query)['notes']], [note['id']])
        self.assertEqual(notes.list_notes(query='masinile')['notes'], [])

    def test_the_oldest_version_brought_back_outlives_the_next_save(self):
        note = notes.create('The very first text.')
        with patch.object(notes, 'SITTING_SECONDS', 0):
            for number in range(10):
                note = notes.update(note['id'], revision=note['revision'], body=f'Draft {number}')
        oldest = notes.versions(note['id'])[-1]
        self.assertEqual(oldest['body'], 'The very first text.')
        back = notes.restore_version(note['id'], oldest['number'], revision=note['revision'])
        notes.update(note['id'], revision=back['revision'], body='Written over it at once.')
        self.assertEqual(notes.versions(note['id'])[0]['body'], 'The very first text.')

    def test_a_save_that_takes_most_of_the_text_away_keeps_it(self):
        note = notes.create(TEXT)
        note = notes.update(note['id'], revision=1, body=TEXT + ' Bring tape.')
        self.assertEqual(notes.versions(note['id']), [])
        note = notes.update(note['id'], revision=2, body='v')
        self.assertEqual([v['body'] for v in notes.versions(note['id'])], [TEXT + ' Bring tape.'])
        other = notes.create(TEXT)
        notes.update(other['id'], revision=1, body='Pasted over all of it, and about as long as the text it replaced was.')
        self.assertEqual([v['body'] for v in notes.versions(other['id'])], [TEXT])

    def words(self, count, name='word'):
        return ' '.join(f'{name}{number}' for number in range(count))

    def test_the_longest_text_is_kept_however_many_saves_delete_it(self):
        full = self.words(400)
        for cuts in ([0.55, 0.30], [share / 60 for share in range(59, -1, -1)]):
            with self.subTest(saves=len(cuts)):
                note = notes.create('')
                for body in [full, *(full[:int(len(full) * cut)] for cut in cuts), 'x']:
                    note = notes.update(note['id'], revision=note['revision'], body=body)
                self.assertEqual([v['body'] for v in notes.versions(note['id'])], [full])

    def test_texts_that_replace_each_other_are_each_kept(self):
        drafts = [self.words(20, name) for name in ('first', 'second', 'third')]
        note = notes.create(drafts[0])
        for body in (drafts[1], drafts[2], ''):
            note = notes.update(note['id'], revision=note['revision'], body=body)
        self.assertEqual([v['body'] for v in notes.versions(note['id'])], drafts[::-1])

    def test_what_was_written_after_a_deletion_counts_too(self):
        start = self.words(100)
        note = notes.create(start)
        longer = start[:600] + ' ' + self.words(200, 'later')
        for body in (start[:600], longer, start[:600]):
            note = notes.update(note['id'], revision=note['revision'], body=body)
        self.assertEqual([v['body'] for v in notes.versions(note['id'])], [longer])

    def test_what_a_sitting_added_is_kept_when_all_of_it_goes(self):
        """The latest version has most of the text already, but not what is new in it."""
        bills = [f'Invoice {number}: {100 + number} EUR' for number in range(12)]
        guests = ['Ana', 'Bob', 'Cleo', 'Dan', 'Eva']
        dishes = ['salad', 'bread', 'wine', 'cake', 'tea']
        brought = lambda what: '\n'.join(f'{name} brings the {dish}' for name, dish in zip(guests, what))
        corrected = [*bills[:3], 'Invoice 3: 9150 EUR', *bills[4:7], 'Invoice 7: 8230 EUR', *bills[8:]]
        for name, old, changed, after in (
                ('a line', TEXT, TEXT + '\nDoor code 4417, ask for Dan.', 'oops, something else pasted over the whole note by accident'),
                ('numbers', '\n'.join(bills), '\n'.join(corrected), ''),
                ('the order', brought(dishes), brought(dishes[2:] + dishes[:2]), '')):
            with self.subTest(changed=name):
                note = notes.create(old)
                # A day later a new sitting starts, and the old text is a version.
                with patch.object(notes.time, 'time', return_value=time.time() + 86400):
                    for body in (changed, after):
                        note = notes.update(note['id'], revision=note['revision'], body=body)
                self.assertEqual([v['body'] for v in notes.versions(note['id'])], [changed, old])

    def test_unrelated_text_pasted_over_a_note_keeps_it(self):
        import pydoc_data.topics
        everyday = ('Call the bank about the card and ask when the new one will be sent. Then go to the shop for bread, milk and two '
                    'lamps for the hall. Ask Ana if she can be here on Friday to open the door for the people who look at the heating.')
        for name, first, pasted in (
                ('a long document', everyday, '\n'.join(pydoc_data.topics.topics.values())[:400_000]),
                ('Japanese', '明日の午後三時に歯医者の予約があります。その後で母に電話して、週末の旅行の荷物について相談すること。切符は机の引き出しに入っています。',
                 '会議の議事録です。来月の売上の目標について話し合いました。田中さんが資料を作って、金曜日までに全員に送ることになりました。次の会議は二週間後の月曜日に行います。場所はまだ決まっていません。' * 3),
                ('Thai', 'พรุ่งนี้บ่ายสามโมงมีนัดหมอฟันแล้วต้องโทรหาแม่เรื่องกระเป๋าเดินทางสำหรับวันหยุดสุดสัปดาห์ตั๋วอยู่ในลิ้นชักโต๊ะทำงานอย่าลืมบัตรประชาชน',
                 'บันทึกการประชุมเราคุยกันเรื่องเป้าหมายยอดขายเดือนหน้าสมชายจะเตรียมเอกสารและส่งให้ทุกคนภายในวันศุกร์การประชุมครั้งต่อไปจะมีขึ้นในวันจันทร์อีกสองสัปดาห์' * 3)):
            with self.subTest(pasted=name):
                note = notes.create(first)
                notes.update(note['id'], revision=1, body=pasted)
                self.assertEqual([v['body'] for v in notes.versions(note['id'])], [first])

    def test_text_from_another_window_is_kept_when_this_one_is_saved_over_it(self):
        note = notes.create('Milk and bread.')
        notes.update(note['id'], revision=1, body='Milk, bread and the eggs from the market.')
        saved = notes.update(note['id'], revision=2, body='Milk, bread and some tea.', keep=True)
        self.assertEqual(saved['body'], 'Milk, bread and some tea.')
        kept = notes.versions(note['id'])[0]
        self.assertEqual((kept['body'], kept['reason']), ('Milk, bread and the eggs from the market.', 'elsewhere'))

    def test_small_edits_anywhere_make_no_version(self):
        for body in (self.words(300), '\n'.join('春の庭に桜が咲いています。' * 4 for _ in range(5))):
            note = notes.create(body)
            for number in range(12):
                note = notes.update(note['id'], revision=note['revision'], body=f'{number} {body} {number}')
            self.assertEqual(notes.versions(note['id']), [])

    def test_a_sitting_ends_after_an_hour_however_busy(self):
        note, start = notes.create(TEXT), time.time()
        for minute in range(1, 130):
            with patch.object(notes.time, 'time', return_value=start + minute * 60):
                note = notes.update(note['id'], revision=note['revision'], body=f'{TEXT} {minute}')
        self.assertEqual([v['body'] for v in notes.versions(note['id'])], [f'{TEXT} {n}' for n in (119, 59)])

    def test_half_an_emoji_is_replaced_not_refused(self):
        note = notes.create('Call the plumber \ud83d today, and \ud83d\ude00 smile.', 'A title \ude00')
        self.assertEqual(note['body'], 'Call the plumber \ufffd today, and \U0001f600 smile.')
        self.assertEqual(note['title'], 'A title \ufffd')

    def test_a_note_that_cannot_be_placed_is_not_created(self):
        for project in (' echo-ui', 7):
            with self.assertRaises(notes.NoteError):
                notes.create(TEXT, project=project)
        with patch.object(projects, 'assign', side_effect=RuntimeError('database is locked')), self.assertRaises(RuntimeError):
            notes.create(TEXT, project='echo-ui')
        self.assertEqual(notes.list_notes()['total'], 0)

    def test_deleted_words_are_overwritten_in_the_file(self):
        note = notes.create(f'The deploy token is {SECRET} and it expires in March.')
        notes.trash(note['id'])
        self.assertIn(SECRET.encode(), config.person_notes_db_path('default').read_bytes())
        notes.remove(note['id'])
        self.assertNotIn(SECRET.encode(), config.person_notes_db_path('default').read_bytes())


class SearchableCopyTests(Fixture):
    def test_each_save_replaces_the_copy(self):
        note = notes.create(TEXT)
        self.keep()
        self.assertIn('plumber', self.copies(note['id'])[0])
        self.assertTrue(notes.get(note['id'])['searchable'])
        notes.update(note['id'], revision=1, body='Order the new tiles for the bathroom floor instead.')
        self.assertFalse(notes.get(note['id'])['searchable'])
        self.keep()
        text, _ = self.copies(note['id'])
        self.assertIn('tiles', text)
        self.assertNotIn('plumber', text)

    def test_a_note_cut_to_almost_nothing_leaves_no_old_copy(self):
        note = notes.create(TEXT)
        self.keep()
        notes.update(note['id'], revision=1, body='ok')
        self.keep()
        self.assertEqual(self.copies(note['id'])[0], '')

    def test_a_secret_stays_in_the_note_and_out_of_the_copy(self):
        note = notes.create(f'The deploy token is {SECRET} and it expires in March.')
        self.keep()
        self.assertIn(SECRET, notes.get(note['id'])['body'])
        text, _ = self.copies(note['id'])
        self.assertIn('[REDACTED:', text)
        self.assertNotIn(SECRET, text)

    def test_the_copy_says_the_person_wrote_it(self):
        from imprint import origin
        note = notes.create(TEXT)
        self.keep()
        client, coll = vs._ensure_collection()
        copy = next(p.payload for p in client.scroll(coll, limit=500)[0] if p.payload['source'] == notes.source_of(note['id']))
        self.assertEqual((copy['origin'], origin.trust(copy)), ('note', 'T4'))

    def makers(self, note_id):
        """Who the searchable copy's chunks say made the Note."""
        client, coll = vs._ensure_collection()
        return {(p.payload.get('doc_metadata') or {}).get('made_by') for p in client.scroll(coll, limit=500, with_payload=True)[0]
                if p.payload['source'] == notes.source_of(note_id)}

    def test_the_copy_keeps_its_maker_through_every_change(self):
        echo, person = notes.create(TEXT, 'Sink', made_by='echo'), notes.create(TEXT + ' Mine.', 'Sink')
        self.keep()
        steps = (lambda i: None,
                 lambda i: notes.update(i, revision=notes.get(i)['revision'], title='Plumber', body=TEXT + ' Bring tape.'),
                 lambda i: notes.pick_project(i, 'checkout-service'),
                 lambda i: (notes.trash(i), notes.restore(i)))
        for number, step in enumerate(steps):
            for note_id, maker in ((echo['id'], 'echo'), (person['id'], 'person')):
                with self.subTest(step=number, maker=maker):
                    step(note_id)
                    self.keep()
                    self.assertEqual(self.makers(note_id), {maker})
                    self.assertEqual(notes.get(note_id)['made_by'], maker)

    def test_copies_stored_before_the_mark_gain_it_once_and_nothing_else_changes(self):
        echo = notes.create(f'{TEXT} The token is {SECRET}.', 'Sink', made_by='echo')
        binned = notes.create(TEXT + ' Old.', 'Old', made_by='echo')
        person = notes.create(TEXT + ' Mine.', 'Mine')
        self.keep()
        notes.trash(binned['id'])
        self.keep()
        self.unmarked()
        before = [(notes.get(n['id']), notes.versions(n['id'])) for n in (echo, binned, person)]
        with patch('imprint.embeddings.embed_documents_batch', side_effect=AssertionError('its text has not changed')):
            self.keep()
        self.assertEqual([(notes.get(n['id']), notes.versions(n['id'])) for n in (echo, binned, person)], before)
        self.assertEqual((self.makers(echo['id']), self.makers(binned['id']), self.makers(person['id'])), ({'echo'}, set(), {None}))
        self.assertNotIn(SECRET, self.copies(echo['id'])[0])
        with patch.object(notes, 'index', side_effect=AssertionError('once is enough')):
            self.keep()
        # Back from the Trash, it is stored with its maker like any other.
        notes.restore(binned['id'])
        self.keep()
        self.assertEqual(self.makers(binned['id']), {'echo'})

    def unmarked(self):
        """The store and the copies as the release before the mark left them."""
        client, coll = vs._ensure_collection()
        client.set_payload(coll, {'doc_metadata': {}}, points=models.Filter(must=[
            models.FieldCondition(key='source_type', match=models.MatchValue(value='note'))]))
        with notes._db('default') as conn:
            conn.execute('PRAGMA user_version=0')

    def test_trash_leaves_search_and_restoring_returns(self):
        note = notes.create(TEXT)
        self.keep()
        trashed = notes.trash(note['id'])
        self.keep()
        self.assertEqual(self.copies(note['id'])[0], '')
        self.assertEqual((notes.list_notes()['total'], notes.list_notes(view='trash')['total']), (0, 1))
        with self.assertRaises(notes.NoteError):
            notes.update(note['id'], revision=trashed['revision'], body='An edit in the Trash.')
        notes.restore(note['id'])
        self.keep()
        self.assertIn('plumber', self.copies(note['id'])[0])

    def test_thirty_days_in_the_trash_is_the_end(self):
        note, recent = notes.create(TEXT), notes.create('A second note that was only just deleted.')
        notes.trash(note['id'])
        notes.trash(recent['id'])
        with notes._db('default') as conn:
            conn.execute('UPDATE notes SET trashed_here=? WHERE id=?', (time.time() - 30 * 86400 - 60, note['id']))
        self.keep(after=0)
        with self.assertRaises(notes.NotFound):
            notes.get(note['id'])
        self.assertTrue(notes.get(recent['id'])['trashed_at'])

    def test_only_a_note_in_the_trash_is_deleted_for_good(self):
        note = notes.create(TEXT)
        with self.assertRaises(notes.NoteError):
            notes.remove(note['id'])
        self.assertEqual(notes.get(note['id'])['body'], TEXT)

    def test_a_failure_is_shown_and_tried_again_while_others_go_on(self):
        bad, good = notes.create(TEXT), notes.create('Order the new tiles for the bathroom floor.')
        real = notes.index

        def index(note_id, workspace):
            if note_id == bad['id']:
                raise RuntimeError('the vector store is away')
            return real(note_id, workspace)
        with patch.object(notes, 'index', side_effect=index):
            self.keep()
        self.assertIn('vector store is away', notes.get(bad['id'])['error'])
        self.assertTrue(notes.get(good['id'])['searchable'])
        self.keep()
        self.assertEqual((notes.get(bad['id'])['error'], notes.get(bad['id'])['searchable']), ('', True))


    def test_a_project_picked_while_the_copy_is_stored_loses_no_words(self):
        fresh = notes.create(TEXT)
        with self.while_storing(lambda: notes.pick_project(fresh['id'], 'echo-ui')):
            self.keep()
        self.assertEqual(self.copies(fresh['id'])[1], {'echo-ui'})
        self.assertIn('plumber', self.copies(fresh['id'])[0])
        notes.update(fresh['id'], revision=1, body='Order the new tiles for the bathroom floor instead.')
        with self.while_storing(lambda: notes.pick_project(fresh['id'], 'checkout-service')):
            self.keep()
        text, where = self.copies(fresh['id'])
        self.assertEqual(where, {'checkout-service'})
        self.assertIn('tiles', text)
        self.assertNotIn('plumber', text)

    def test_a_note_deleted_for_good_while_its_copy_is_stored_leaves_search(self):
        note = notes.create(TEXT)
        with self.while_storing(lambda: (notes.trash(note['id']), notes.remove(note['id']))):
            self.keep()
        self.assertEqual(self.copies(note['id'])[0], '')
        self.assertEqual(source_snapshots.heads_of(notes.source_of(note['id'])), [])

    def test_a_note_restored_while_it_is_deleted_for_good_stays(self):
        old = notes.create(TEXT)
        real = notes._unindex

        def restored_first(workspace, note_id):
            notes.restore(note_id)
            real(workspace, note_id)
        for delete in (lambda: notes.purge_trash('default'), lambda: notes.remove(old['id'])):
            notes.trash(old['id'])
            with notes._db('default') as conn:
                conn.execute('UPDATE notes SET trashed_at=?', (time.time() - 31 * 86400,))
            with patch.object(notes, '_unindex', side_effect=restored_first):
                try:
                    self.assertEqual(delete(), 0)
                except notes.Changed:
                    pass
            self.assertEqual(notes.get(old['id'])['body'], TEXT)
        self.keep()
        self.assertIn('plumber', self.copies(old['id'])[0])

    def test_a_note_restored_and_stored_again_before_its_old_copy_goes_stays_searchable(self):
        note = notes.create(TEXT)
        notes.trash(note['id'])
        self.keep()
        real, waiting = notes._unindex, [True]

        def restored_and_stored_first(workspace, note_id):
            if waiting:
                waiting.pop()
                notes.restore(note_id)
                self.keep()
            real(workspace, note_id)
        with patch.object(notes, '_unindex', side_effect=restored_and_stored_first), self.assertRaises(notes.Changed):
            notes.remove(note['id'])
        self.assertFalse(notes.get(note['id'])['searchable'])
        self.keep()
        self.assertIn('plumber', self.copies(note['id'])[0])

    def test_chunks_a_move_left_without_a_snapshot_go_with_the_next_save(self):
        note = notes.create(TEXT)
        self.keep()
        source = notes.source_of(note['id'])
        notes.pick_project(note['id'], 'echo-ui')
        # What a store that overlaps the move leaves behind: chunks in the old project, whose snapshot went along.
        client, coll = vs._ensure_collection()
        chunk = next(p.payload for p in client.scroll(coll, limit=500)[0] if p.payload['source'] == source)
        client.upsert(coll, [models.PointStruct(id=str(uuid.uuid4()), vector={config.QDRANT_VECTOR_NAME: [1., 0., 0.]},
                                                payload={**chunk, 'project': 'notes', '_mid': 'f' * 16})])
        self.assertEqual(self.copies(note['id'])[1], {'echo-ui', 'notes'})
        self.assertEqual([head['project'] for head in source_snapshots.heads_of(source, 'default')], ['echo-ui'])
        notes.update(note['id'], revision=1, body='Order the new tiles for the bathroom floor instead.')
        self.keep()
        text, where = self.copies(note['id'])
        self.assertEqual((where, 'plumber' in text), ({'echo-ui'}, False))

    def test_a_move_that_read_the_text_before_the_last_save_does_not_bring_it_back(self):
        for move in (lambda note_id: notes.pick_project(note_id, 'echo-ui'),
                     lambda note_id: projects.move('notes', 'echo-ui', [notes.source_of(note_id)], apply=True)):
            note = notes.create(TEXT)
            self.keep()
            notes.update(note['id'], revision=1, body='Order the new tiles for the bathroom floor instead.')
            real, waiting = vs._persist_points, [True]

            def stored_first(client, coll, points, workspace):
                if waiting and any('plumber' in point.payload['content'] for point in points):
                    waiting.pop()
                    self.keep()
                return real(client, coll, points, workspace)
            with patch.object(vs, '_persist_points', side_effect=stored_first):
                move(note['id'])
            self.assertEqual(waiting, [])
            self.keep()
            text, where = self.copies(note['id'])
            self.assertEqual((where, 'plumber' in text, 'tiles' in text), ({'echo-ui'}, False, True))

    def test_a_copy_asked_for_while_one_is_stored_is_still_due(self):
        note = notes.create(TEXT)
        real = notes._store_copy

        def moved_at_the_end(workspace, source, text, made_by):
            done = real(workspace, source, text, made_by)
            notes.renew(workspace, [source])
            return done
        with patch.object(notes, '_store_copy', side_effect=moved_at_the_end):
            notes.index(note['id'], 'default')
        self.assertFalse(notes.get(note['id'])['searchable'])
        self.keep()
        self.assertTrue(notes.get(note['id'])['searchable'])

    def test_a_store_that_failed_during_a_move_is_tried_again_at_once(self):
        note = notes.create(TEXT)
        now = [time.time() + 100]
        keeper = notes.Keeper(clock=lambda: now[0])
        with patch('imprint.embeddings.embed_documents_batch', side_effect=RuntimeError('the model is loading')):
            keeper.step()
        now[0] += 1
        keeper.step()
        self.assertFalse(notes.get(note['id'])['searchable'])
        notes.renew('default', [notes.source_of(note['id'])])
        keeper.step()
        self.assertTrue(notes.get(note['id'])['searchable'])

    def test_a_change_does_not_wait_for_the_retry_of_what_failed_before(self):
        note = notes.create(TEXT)
        self.keep()
        notes.update(note['id'], revision=1, body='Order the new tiles for the bathroom floor instead.')
        now = [time.time() + 100]
        keeper = notes.Keeper(clock=lambda: now[0])
        with patch('imprint.embeddings.embed_documents_batch', side_effect=RuntimeError('the model is away')):
            for _ in range(6):
                keeper.step()
                now[0] += 1000
            keeper.step()
        notes.trash(note['id'])
        keeper.step()
        self.assertEqual(self.copies(note['id'])[0], '')

    def test_an_error_goes_once_every_step_works_again(self):
        note = notes.create(TEXT)
        with patch.object(organize, 'check', side_effect=RuntimeError('database is locked')):
            self.keep()
        self.assertIn('locked', notes.get(note['id'])['error'])
        self.keep()
        self.assertEqual(notes.get(note['id'])['error'], '')


class LocalModelTests(Fixture):
    def test_an_untitled_note_gets_a_title_that_is_searchable(self):
        prompts = self.answering({'title': '"Kitchen sink repair."'})
        note = notes.create(f'{TEXT} The token is {SECRET}.')
        self.keep()
        titled = notes.get(note['id'])
        self.assertEqual((titled['title'], titled['titled_by'], titled['revision']), ('Kitchen sink repair', 'model', 1))
        self.assertIn('Kitchen sink repair', self.copies(note['id'])[0])
        self.assertNotIn(SECRET, prompts[0])

    def test_a_title_that_failed_is_tried_again_then_left(self):
        def slow(prompt):
            raise TimeoutError('local model time limit reached')
        self.answering(slow, {'title': 'Kitchen sink repair'}, *[slow] * 5)
        note = notes.create(TEXT)
        now = [time.time() + 100]
        keeper = notes.Keeper(clock=lambda: now[0])
        keeper.step()
        self.assertIn('No title yet', notes.get(note['id'])['error'])
        now[0] += 20
        keeper.step()
        self.assertEqual((notes.get(note['id'])['title'], notes.get(note['id'])['error']), ('Kitchen sink repair', ''))
        other = notes.create(TEXT)
        for _ in range(5):
            now[0] += 1000
            keeper.step()
        self.assertEqual((notes.get(other['id'])['title'], notes.get(other['id'])['error']), ('', ''))
        now[0] += 1000
        keeper.step()  # No sixth question: the first line is its title.

    def test_a_note_without_a_title_still_finds_its_project(self):
        def slow(prompt):
            raise TimeoutError('local model time limit reached')
        self.answering(slow)
        note = notes.create(ProjectTests.STRONG)
        notes.Keeper(clock=lambda: time.time() + 100).step()
        self.assertEqual(notes.get(note['id'])['project'], 'checkout-service')

    def test_a_typed_title_is_never_replaced(self):
        prompts = self.answering()
        note = notes.create(TEXT, 'My own words')
        self.keep()
        self.assertEqual(notes.get(note['id'])['title'], 'My own words')
        self.assertEqual(prompts, [])

    def test_a_title_typed_while_the_model_thinks_wins(self):
        note = notes.create(TEXT)

        def answer(prompt):
            notes.update(note['id'], revision=1, title='Typed meanwhile')
            return {'title': 'Too late'}
        self.answering(answer)
        self.keep()
        self.assertEqual(notes.get(note['id'])['title'], 'Typed meanwhile')

    def test_without_a_model_the_first_line_is_the_title_and_nothing_downloads(self):
        with patch('imprint.tagger._download_tagger_model') as download:
            note = notes.create('# Groceries\nMilk, eggs and bread for the week.')
            self.keep()
        self.assertEqual((notes.get(note['id'])['title'], notes.get(note['id'])['heading']), ('', 'Groceries'))
        download.assert_not_called()

    def test_summarize_leaves_the_text_alone(self):
        prompts = self.answering({'summary': 'The plumber comes before Friday.'})
        note = notes.create(f'{TEXT} {TEXT} {SECRET}')
        after = notes.summarize(note['id'])
        self.assertEqual((after['summary'], after['summary_current'], after['body']),
                         ('The plumber comes before Friday.', True, note['body']))
        self.assertNotIn(SECRET, prompts[0])
        edited = notes.update(note['id'], revision=1, body=note['body'] + ' More.')
        self.assertFalse(edited['summary_current'])

    def test_tidy_up_puts_secrets_back_and_keeps_the_words_before(self):
        body = f'um so the token is {SECRET} and and it expires in march i think'
        prompts = self.answering(lambda prompt: {'text': prompt.split('NOTE:\n')[1]
                                                 .replace('um so the', 'The').replace('and and', 'and').replace('march', 'March')})
        note = notes.create(body)
        after = notes.tidy(note['id'], revision=1)
        self.assertEqual(after['body'], f'The token is {SECRET} and it expires in March i think')
        self.assertNotIn(SECRET, prompts[0])
        kept = notes.versions(note['id'])[0]
        self.assertEqual((kept['body'], kept['reason']), (body, 'tidied'))

    def test_tidy_up_marks_a_version_that_already_holds_the_words_before(self):
        self.answering(*[lambda prompt: {'text': prompt.split('NOTE:\n')[1].replace('um ', '')}] * 2)
        note = notes.tidy(notes.create('um so the fence is green')['id'], revision=1)
        body = 'um so the fence is blue and um the gate is red'
        note = notes.update(note['id'], revision=note['revision'], body=body)
        # Pasted over everything, and taken back.
        for text in ('Pasted.', body):
            note = notes.update(note['id'], revision=note['revision'], body=text)
        before = notes.versions(note['id'])
        self.assertEqual((before[0]['body'], before[0]['reason']), (body, 'edited'))
        notes.tidy(note['id'], revision=note['revision'])
        after = notes.versions(note['id'])
        self.assertEqual((after[0]['body'], after[0]['reason']), (body, 'tidied'))
        self.assertGreater(after[0]['kept_at'], before[0]['kept_at'])
        self.assertEqual(after[1:], before[1:])

    def test_tidy_up_changes_nothing_when_the_model_drops_a_secret_or_text(self):
        body = f'um so the token is {SECRET} and and it expires in march i think'
        self.answering({'text': 'The token is secret and it expires in March, I think. Remember to rotate it.'},
                       {'text': 'Ok.'})
        note = notes.create(body)
        for _ in range(2):
            with self.assertRaises(notes.ModelUnavailable):
                notes.tidy(note['id'], revision=1)
        self.assertEqual((notes.get(note['id'])['body'], notes.versions(note['id'])), (body, []))

    def test_tidy_up_that_is_stopped_leaves_the_note_as_it_was(self):
        body = '\n\n'.join('so um we talked about the garden fence with Dan. ' * 60 for _ in range(3)).strip()
        note = notes.create(body)

        def stopping(prompt):
            self.assertTrue(notes.stop_tidying(note['id']))
            return {'text': prompt.split('NOTE:\n')[1].replace('so um we', 'We')}
        prompts = self.answering(*[stopping] * 5)
        with self.assertRaises(notes.Stopped):
            notes.tidy(note['id'], revision=1)
        self.assertEqual(len(prompts), 1)
        self.assertEqual((notes.get(note['id'])['body'], notes.versions(note['id'])), (body, []))
        self.assertFalse(notes.stop_tidying(note['id']))

    def test_tidy_up_stopped_at_its_last_piece_saves_nothing(self):
        note = notes.create('so um we talked about the garden fence with Dan and Ana.')

        def stopping(prompt):
            notes.stop_tidying(note['id'])
            return {'text': 'We talked about the garden fence with Dan and Ana.'}
        self.answering(stopping, {'text': 'We talked about the garden fence with Dan and Ana.'})
        with self.assertRaises(notes.Stopped):
            notes.tidy(note['id'], revision=1)
        self.assertEqual(notes.get(note['id'])['revision'], 1)
        # Stopping one leaves the next alone.
        self.assertIn('We talked', notes.tidy(note['id'], revision=1)['body'])

    def test_a_note_is_tidied_once_at_a_time(self):
        note = notes.create('so um we talked about the garden fence with Dan and Ana.')
        refused = []

        def again(prompt):
            with self.assertRaises(notes.NoteError) as error:
                notes.tidy(note['id'], revision=1)
            refused.append(str(error.exception))
            return {'text': 'We talked about the garden fence with Dan and Ana.'}
        self.answering(again)
        self.assertIn('We talked', notes.tidy(note['id'], revision=1)['body'])
        self.assertEqual(refused, ['This note is being tidied up already'])

    def test_long_text_is_tidied_in_pieces_that_join_to_the_whole(self):
        text = '\n\n'.join(f'Paragraph {n}: ' + 'words of the note ' * 20 for n in range(30))
        pieces = notes._pieces(text)
        self.assertEqual(''.join(pieces), text)
        self.assertGreater(len(pieces), 3)
        self.assertLessEqual(max(map(len, pieces)), notes.TIDY_PIECE)
        solid = 'x' * (notes.TIDY_PIECE * 2 + 10)
        self.assertEqual(''.join(notes._pieces(solid)), solid)

    def test_a_long_dictated_paragraph_is_cut_between_sentences_and_stays_one(self):
        body = ('and then we talked about the garden fence with Dan and what it would cost. ' * 80).strip()
        prompts = self.answering(*[lambda prompt: {'text': prompt.split('NOTE:\n')[1]}] * 5)
        note = notes.create(body)
        self.assertEqual(notes.tidy(note['id'], revision=1)['body'], body)
        self.assertGreater(len(prompts), 2)
        self.assertTrue(all(prompt.rstrip().endswith('cost.') for prompt in prompts))

    def test_a_hidden_secret_is_never_cut_in_two(self):
        for before in range(notes.TIDY_PIECE - 30, notes.TIDY_PIECE + 2):
            text = 'x' * before + '[REDACTED:github-token:40]' + 'y' * 50
            pieces = notes._pieces(text)
            self.assertEqual(''.join(pieces), text)
            self.assertEqual(sum('[REDACTED:github-token:40]' in piece for piece in pieces), 1, before)

    def test_a_placeholder_the_person_typed_stands_for_itself(self):
        from imprint.redaction import redact
        body = f'See [REDACTED:token:4] and {SECRET} here.'
        self.assertEqual(notes._secrets(body, redact(body)), ['[REDACTED:token:4]', SECRET])


class ProjectTests(Fixture):
    STRONG = 'The checkout-service must retry bookings. Ask Dan who owns checkout-service this quarter.'
    WEAK = 'Remember to ask Dan about the checkout-service budget.'

    def test_strong_evidence_moves_a_note_though_organize_is_off(self):
        note = notes.create(self.STRONG)
        self.keep()
        moved = notes.get(note['id'])
        self.assertEqual((moved['project'], moved['move']['state']), ('checkout-service', 'moved'))
        self.assertEqual(self.copies(note['id'])[1], {'checkout-service'})

    def test_a_move_quotes_a_title_without_its_heading_mark(self):
        note = notes.create('Ask Dan about the budget.', title='checkout-service budget')
        self.keep()
        self.assertIn('# checkout-service budget', self.copies(note['id'])[0])
        self.assertEqual(notes.get(note['id'])['move']['because'][:16], 'checkout-service')

    def test_undo_returns_it_and_it_is_not_tried_again(self):
        note = notes.create(self.STRONG)
        self.keep()
        back = notes.decide_move(note['id'], False)
        self.assertEqual((back['project'], back['move']), ('notes', None))
        self.assertEqual(self.copies(note['id'])[1], {'notes'})
        notes.update(note['id'], revision=back['revision'], body=self.STRONG + ' More about checkout-service.')
        self.keep()
        organize.propose_placements('default')
        self.assertEqual(notes.get(note['id'])['project'], 'notes')

    def test_weak_evidence_is_a_suggestion_the_person_takes_or_declines(self):
        taken, declined = notes.create(self.WEAK), notes.create(self.WEAK + ' Again.')
        self.keep()
        self.assertEqual(notes.get(taken['id'])['move']['state'], 'suggested')
        self.assertEqual(notes.get(taken['id'])['project'], 'notes')
        after = notes.decide_move(taken['id'], True)
        self.assertEqual((after['project'], after['picked'], after['move']), ('checkout-service', True, None))
        self.assertEqual(self.copies(taken['id'])[1], {'checkout-service'})
        self.assertEqual(notes.decide_move(declined['id'], False)['project'], 'notes')

    def test_editing_a_moved_note_leaves_it_there(self):
        note = notes.create(self.STRONG)
        self.keep()
        notes.update(note['id'], revision=1, body='Only about the weather and the garden now, nothing else.')
        self.keep()
        self.assertEqual(notes.get(note['id'])['project'], 'checkout-service')
        text, where = self.copies(note['id'])
        self.assertEqual(where, {'checkout-service'})
        self.assertNotIn('bookings', text)

    def test_a_picked_project_is_never_changed(self):
        for choice in ('echo-ui', 'notes'):
            note = notes.create(self.STRONG, project=choice)
            self.keep()
            organize.propose_placements('default')
            self.assertEqual((notes.get(note['id'])['project'], notes.get(note['id'])['move']), (choice, None))

    def test_a_project_picked_while_the_title_is_written_holds(self):
        note = notes.create(self.STRONG)

        def answer(prompt):
            notes.pick_project(note['id'], 'notes')
            return {'title': 'Retry the bookings'}
        self.answering(answer)
        self.keep()
        self.assertEqual((notes.get(note['id'])['project'], notes.get(note['id'])['picked']), ('notes', True))

    def test_what_the_person_decides_while_organize_runs_holds(self):
        from imprint import queue_lock
        picked, declined = notes.create(self.STRONG), notes.create(self.WEAK)
        for note in (picked, declined):
            notes.index(note['id'], 'default')
        notes.settle(declined['id'], 'default')
        vs.store_batch([{'content': 'A project nobody knew before.', 'project': 'garden-plan', 'source': 'plan.md'}])
        real, waiting = organize._deterministic, [lambda: notes.pick_project(picked['id'], 'echo-ui'),
                                                  lambda: notes.decide_move(declined['id'], False)]

        def look(snapshot, candidates):
            while waiting:
                waiting.pop()()
            return real(snapshot, candidates)
        held = queue_lock.acquire('organize', '', block=False)
        try:
            with patch.object(organize, '_deterministic', side_effect=look), patch('imprint.queue.submit'):
                organize.propose_placements('default')
        finally:
            queue_lock.release(held)
        self.assertEqual(notes.get(picked['id'])['project'], 'echo-ui')
        self.assertEqual((notes.get(declined['id'])['project'], notes.get(declined['id'])['move']), ('notes', None))

    def test_a_paired_device_leaves_a_picked_note_where_it_is(self):
        """The workspace ``peer`` stands for the paired device: memories, rules and decisions reach it, Notes do not."""
        from imprint import ingest_core, placement_sync
        config.register_workspace('peer')
        note = notes.create(self.STRONG, project='notes')
        self.keep()
        source = notes.source_of(note['id'])
        vs.store_batch([{'content': 'The checkout-service books orders through Nexus.', 'project': 'checkout-service',
                         'source': 'docs/booking.md', 'type': 'architecture'}], workspace='peer')
        ingest_core.store_inline_content(self.STRONG, source_key=source, project='notes', source_type='note',
                                         rel_path=source + '.md', workspace='peer')
        organize.import_records(organize.export('default', organize.manifest('default')), 'peer')
        self.assertEqual(organize.propose_placements('peer')['moved'], 0)
        self.assertEqual(placement_sync.manifest('peer'), {})

    def test_organize_forgets_words_that_are_gone(self):
        quoted = lambda: json.dumps(organize.review('default')['proposals'])
        moved, deleted = notes.create(self.STRONG), notes.create(self.WEAK)
        self.keep()
        self.assertIn('retry bookings', quoted())
        self.assertIn('budget', quoted())
        notes.update(moved['id'], revision=1, body='Only about the weather and the garden now, nothing else.')
        notes.trash(deleted['id'])
        self.keep()
        self.assertNotIn('bookings', quoted())
        self.assertNotIn('budget', quoted())
        self.assertEqual(notes.get(moved['id'])['project'], 'checkout-service')
        notes.trash(moved['id'])
        notes.remove(moved['id'])
        self.assertEqual(organize.review('default')['proposals'], [])

    def test_organize_keeps_its_quote_when_the_same_words_are_stored_again(self):
        note = notes.create(self.WEAK)
        self.keep()
        notes.renew('default', [notes.source_of(note['id'])])
        self.keep()
        self.assertIn('budget', notes.get(note['id'])['move']['because'])

    def test_words_that_are_gone_leave_organize_though_it_failed_once(self):
        note = notes.create('Dr. Weiss says the biopsy is on Monday. ' + self.STRONG)
        self.keep()
        notes.update(note['id'], revision=1, body=self.STRONG)
        with patch.object(organize, 'reword', side_effect=RuntimeError('database is locked')):
            self.keep()
        self.assertIn('locked', notes.get(note['id'])['error'])
        self.keep(after=90000)
        self.assertNotIn('biopsy', json.dumps(organize.review('default')['proposals']))
        self.assertIn('checkout-service', json.dumps(organize.review('default')['proposals']))

    def test_an_edit_does_not_make_a_decision_look_newer(self):
        note = notes.create(self.STRONG)
        self.keep()
        source = notes.source_of(note['id'])
        before = organize.proposal('default', 'notes', source)
        notes.update(note['id'], revision=1, body='checkout-service first. ' + self.STRONG[:40] + ' checkout-service.')
        self.keep()
        after = organize.proposal('default', 'notes', source)
        self.assertNotEqual(after['evidence'], before['evidence'])
        self.assertAlmostEqual(after['updated_at'], before['updated_at'], delta=0.01)
        self.assertGreater(after['updated_at'], before['updated_at'])

    def test_a_project_picked_just_as_a_move_by_itself_starts_holds(self):
        for target, wanted in (('echo-ui', 'echo-ui'), ('notes', 'notes')):
            note = notes.create(self.STRONG)
            real, waiting = organize._decided, [True]

            def picked_after(workspace, group):
                answer = real(workspace, group)
                if waiting:
                    waiting.pop()
                    notes.pick_project(note['id'], target)
                return answer
            with self.subTest(by='the keeper', target=target), patch.object(organize, '_decided', side_effect=picked_after):
                self.keep()
                self.assertEqual((waiting, notes.get(note['id'])['project']), ([], wanted))
                self.keep()
                self.assertEqual(self.copies(note['id'])[1], {wanted})
            note, waiting = notes.create(self.STRONG), [True]
            notes.index(note['id'], 'default')
            with self.subTest(by='Organize', target=target), patch.object(organize, '_decided', side_effect=picked_after):
                organize.propose_placements('default')
                self.assertEqual((waiting, notes.get(note['id'])['project']), ([], wanted))
                self.keep()
                self.assertEqual(self.copies(note['id'])[1], {wanted})

    def test_a_note_deleted_for_good_while_it_is_looked_at_leaves_no_words(self):
        private = 'Dr. Weiss says the biopsy is on Monday. '

        def delete(note_id):
            notes.trash(note_id)
            notes.remove(note_id)
        checked = notes.create(private + self.STRONG)
        real, waiting = organize._candidates, [True]

        def deleted_first(workspace):
            if waiting:
                waiting.pop()
                delete(checked['id'])
            return real(workspace)
        with patch.object(organize, '_candidates', side_effect=deleted_first):
            self.keep()
        self.assertEqual(waiting, [])
        read = notes.create(private + 'It concerns the booking retries that Dan looks after this quarter.')
        notes.index(read['id'], 'default')

        def place(llm, text, candidates, known):
            delete(read['id'])
            return 'checkout-service', 'local-model', private.strip()
        with patch.object(organize, '_model_placement', side_effect=place):
            organize.propose_placements('default', llm=object())
        self.assertEqual(organize.review('default')['proposals'], [])
        with organize._db() as conn:
            self.assertNotIn('biopsy', json.dumps([list(row) for row in conn.execute('SELECT * FROM proposals')]))

    def test_a_pick_that_could_not_be_saved_is_not_shown_as_picked(self):
        note = notes.create(TEXT)
        with patch.object(projects, 'assign', side_effect=RuntimeError('database is locked')), self.assertRaises(RuntimeError):
            notes.pick_project(note['id'], 'echo-ui')
        after = notes.get(note['id'])
        self.assertEqual((after['project'], after['picked']), ('notes', False))

    def test_a_decision_whose_move_fails_is_taken_back(self):
        """The Note is looked at again, or asks again, as if nothing had been decided."""
        fails = patch.object(projects, 'assign', side_effect=RuntimeError('database is locked'))
        fresh = notes.create(TEXT)
        with fails, self.assertRaises(RuntimeError):
            notes.pick_project(fresh['id'], 'echo-ui')
        self.assertEqual(organize.proposal('default', 'notes', notes.source_of(fresh['id']))['status'], 'none')
        weak = notes.create(self.WEAK)
        self.keep()
        before = notes.get(weak['id'])
        self.assertEqual(before['move']['state'], 'suggested')
        held = organize.proposal('default', 'notes', notes.source_of(weak['id']))
        for decide in (lambda: notes.decide_move(weak['id'], True), lambda: notes.pick_project(weak['id'], 'echo-ui')):
            with fails, self.assertRaises(RuntimeError):
                decide()
            after = notes.get(weak['id'])
            self.assertEqual((after['move'], after['project'], after['picked']), (before['move'], 'notes', False))
        # Stamped later than the decision, so a paired device takes it back too.
        self.assertGreater(organize.proposal('default', 'notes', notes.source_of(weak['id']))['updated_at'], held['updated_at'])
        self.assertEqual(notes.decide_move(weak['id'], True)['project'], before['move']['project'])

    def test_a_pick_reopened_on_the_organize_page_is_a_suggestion_again(self):
        note = notes.create(self.WEAK)
        self.keep()
        notes.decide_move(note['id'], True)
        organize.reopen('default', [{'origin': 'notes', 'source': notes.source_of(note['id'])}])
        after = notes.get(note['id'])
        self.assertEqual((after['project'], after['picked'], after['move']['state']), ('notes', False, 'suggested'))

    def test_a_suggestion_that_changed_since_it_was_shown_is_not_taken(self):
        note = notes.create(self.WEAK)
        self.keep()
        with self.assertRaises(notes.Changed):
            notes.decide_move(note['id'], True, project='echo-ui')
        self.assertEqual(notes.decide_move(note['id'], True, project='checkout-service')['project'], 'checkout-service')

    def test_a_move_the_vector_store_missed_waits_in_the_queue(self):
        note = notes.create(TEXT)
        self.keep()
        with patch.object(projects, '_apply_rules', side_effect=RuntimeError('timed out')), \
                patch('imprint.queue.submit') as submit:
            self.assertEqual(notes.pick_project(note['id'], 'echo-ui')['project'], 'echo-ui')
        submit.assert_called_once_with('apply-placements', {'workspace': 'default'})

    def test_the_page_follows_moves_made_elsewhere(self):
        note = notes.create(TEXT)
        self.keep()
        projects.move('notes', 'echo-ui', [notes.source_of(note['id'])], apply=True)
        self.assertEqual(notes.get(note['id'])['project'], 'echo-ui')
        self.assertEqual(notes.list_notes(project='echo-ui')['total'], 1)

    def test_a_move_waits_for_a_running_job_but_holds_at_once(self):
        from imprint import queue_lock
        note = notes.create(TEXT)
        self.keep()
        with patch.object(queue_lock, 'acquire', return_value=None), patch('imprint.queue.submit') as submit:
            self.assertEqual(notes.pick_project(note['id'], 'echo-ui')['project'], 'echo-ui')
        submit.assert_called_once_with('apply-placements', {'workspace': 'default'})
        # The next save already lands there, and takes the old copy with it.
        notes.update(note['id'], revision=1, body=TEXT + ' And bring some tape.')
        self.keep()
        self.assertEqual(self.copies(note['id'])[1], {'echo-ui'})
        self.assertEqual([h['project'] for h in source_snapshots.heads_of(notes.source_of(note['id']))], ['echo-ui'])

    def test_with_automatic_moves_off_strong_evidence_is_a_suggestion(self):
        with patch.object(organize, '_setting', return_value=False):
            note = notes.create(self.STRONG)
            self.keep()
        self.assertEqual((notes.get(note['id'])['project'], notes.get(note['id'])['move']['state']), ('notes', 'suggested'))

    def test_a_project_of_the_users_own_called_notes_is_left_alone(self):
        vs.store_batch([{'content': 'checkout-service retries: see checkout-service docs.', 'project': 'notes',
                         'source': 'notes/retries.md'}])
        self.assertEqual([g['source'] for g in organize.catch_all_sources('default')], [])
        organize.propose_placements('default')
        client, coll = vs._ensure_collection()
        mine = next(p.payload for p in client.scroll(coll, limit=500)[0] if p.payload['source'] == 'notes/retries.md')
        self.assertEqual(mine['project'], 'notes')
        self.assertIn('notes', organize._candidates('default'))

    def test_notes_alone_do_not_make_a_project_to_move_to(self):
        notes.create(TEXT)
        self.keep()
        self.assertNotIn('notes', organize._candidates('default'))


class ApiTests(Fixture):
    def setUp(self):
        super().setUp()
        from imprint import api
        self.app = api.app
        self.http = dashboard_client(self.app)

    def test_a_stale_last_save_keeps_the_refused_words_without_replacing_the_newer_ones(self):
        note = self.http.post('/api/notes', json={'body': 'First draft', 'title': 'Kitchen'}).json()
        path = f"/api/notes/{note['id']}"
        current = self.http.patch(path, json={'revision': 1, 'body': 'The other window'}).json()
        last = {'revision': 1, 'body': 'One last word'}
        self.assertEqual(self.http.patch(path, json=last).status_code, 409)
        self.assertEqual(self.http.patch(path, json={'revision': 1, 'done': True}).status_code, 409)
        self.assertEqual(notes.versions(note['id']), [])
        for _ in range(2):
            stale = self.http.patch(path, json={**last, 'done': True})
            self.assertEqual((stale.status_code, stale.json()['code']), (409, 'changed'))
        self.assertEqual(self.http.get(path).json(), current)
        [version] = self.http.get(path + '/versions').json()['versions']
        self.assertEqual((version['title'], version['body'], version['reason']), ('Kitchen', 'One last word', 'elsewhere'))
        restored = self.http.post(f"{path}/versions/{version['number']}/restore", json={'revision': current['revision']})
        self.assertEqual(restored.json()['body'], last['body'])

    def test_repeating_the_first_save_returns_the_same_note_even_after_changes(self):
        first = {'id': uuid.uuid4().hex, 'body': TEXT, 'project': 'echo-ui'}
        note = self.http.post('/api/notes', json=first)
        self.assertEqual(note.status_code, 200)
        self.assertEqual(note.json()['id'], first['id'])
        self.assertEqual(self.http.post('/api/notes', json=first).json(), note.json())
        notes.update(first['id'], revision=1, title='New title')
        changed = notes.pick_project(first['id'], 'checkout-service')
        self.assertEqual(self.http.post('/api/notes', json=first).json(), changed)
        self.assertEqual(notes.list_notes()['total'], 1)
        notes.trash(first['id'])
        notes.remove(first['id'])
        self.assertEqual(self.http.post('/api/notes', json=first).status_code, 404)
        self.assertEqual(notes.list_notes()['total'], 0)
        for bad in ('', 'invalid', 'a' * 33, 42):
            self.assertEqual(self.http.post('/api/notes', json={**first, 'id': bad}).status_code, 400)

    def test_the_page_writes_reads_and_restores(self):
        note = self.http.post('/api/notes', json={'body': TEXT}).json()
        path = f"/api/notes/{note['id']}"
        saved = self.http.patch(path, json={'revision': 1, 'title': 'Sink'})
        self.assertEqual((saved.status_code, saved.json()['title']), (200, 'Sink'))
        stale = self.http.patch(path, json={'revision': 1, 'title': 'Old'})
        self.assertEqual((stale.status_code, stale.json()['code']), (409, 'changed'))
        self.assertEqual(self.http.patch(path, json={'project': 'echo-ui'}).json()['project'], 'echo-ui')
        self.assertEqual(self.http.get('/api/notes').json()['total'], 1)
        self.assertEqual(self.http.delete(path, params={'forever': True}).status_code, 400)
        self.assertTrue(self.http.delete(path).json()['trashed_at'])
        back = self.http.post(path + '/restore').json()
        self.assertIsNone(back['trashed_at'])
        self.assertEqual(self.http.get(path + '/versions').json()['kept'], 10)
        self.assertEqual(self.http.post(path + '/summarize').status_code, 400)
        self.assertEqual(self.http.post(path + '/tidy', json={'revision': back['revision']}).json()['code'], 'model')
        self.assertEqual(self.http.get('/api/notes/' + '0' * 32).status_code, 404)
        self.assertEqual(self.http.patch(path, json={'revision': 2, 'made_by': 'echo'}).status_code, 400)

    def test_each_refusal_says_which_it_is(self):
        self.assertEqual(self.http.get('/api/notes/' + '0' * 32).json()['code'], 'missing')
        note = self.http.post('/api/notes', json={'body': TEXT}).json()
        path = f"/api/notes/{note['id']}"
        self.assertEqual(self.http.post(path + '/tidy/stop').json(), {'stopping': False})

        def stopping(prompt):
            self.assertEqual(self.http.post(path + '/tidy/stop').json(), {'stopping': True})
            return {'text': prompt.split('NOTE:\n')[1]}
        self.answering(stopping)
        stopped = self.http.post(path + '/tidy', json={'revision': 1})
        self.assertEqual((stopped.status_code, stopped.json()['code']), (409, 'stopped'))

        other = self.http.patch(path, json={'revision': 1, 'body': 'Written over it.', 'keep': True}).json()
        self.assertEqual(self.http.get(path + '/versions').json()['versions'][0]['reason'], 'elsewhere')
        self.http.delete(path)
        trashed = self.http.patch(path, json={'revision': other['revision'] + 1, 'title': 'Sink'})
        self.assertEqual((trashed.status_code, trashed.json()['code']), (400, 'trashed'))

    def test_a_search_in_notes_stays_out_of_the_servers_log(self):
        import logging
        from imprint import api
        api.DashboardServer(port=0)
        with self.assertLogs('uvicorn.access', 'INFO') as seen:
            for path in (f'/api/notes?query={SECRET}&limit=5', '/api/search?q=sink'):
                logging.getLogger('uvicorn.access').info('%s - "%s %s HTTP/%s" %d', '127.0.0.1:5', 'GET', path, '1.1', 200)
        self.assertNotIn(SECRET, ' '.join(seen.output))
        self.assertIn('/api/notes HTTP', seen.output[0])
        self.assertIn('/api/search?q=sink', seen.output[1])

    def test_without_the_dashboards_secret_nothing_is_read_or_written(self):
        note = self.http.post('/api/notes', json={'body': f'The token is {SECRET} until March.'}).json()
        del self.http.headers[dashboard_auth.HEADER]
        for method, path in (('GET', ''), ('POST', ''), ('GET', f"/{note['id']}"), ('PATCH', f"/{note['id']}"),
                             ('DELETE', f"/{note['id']}"), ('GET', f"/{note['id']}/versions"),
                             ('POST', f"/{note['id']}/tidy"), ('POST', f"/{note['id']}/tidy/stop")):
            with self.subTest(method=method, path=path):
                answer = self.http.request(method, '/api/notes' + path, json={} if method != 'GET' else None)
                self.assertEqual(answer.status_code, 403)
                self.assertNotIn(SECRET, answer.text)


if __name__ == '__main__':
    unittest.main()
