"""The person's Notes: the store, the searchable copy, titles and tidying by
the local model, where a Note belongs, and the dashboard's API."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from qdrant_client import QdrantClient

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
            conn.execute('UPDATE notes SET trashed_at=? WHERE id=?', (time.time() - 30 * 86400 - 60, note['id']))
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


class LocalModelTests(Fixture):
    def test_an_untitled_note_gets_a_title_that_is_searchable(self):
        prompts = self.answering({'title': '"Kitchen sink repair."'})
        note = notes.create(f'{TEXT} The token is {SECRET}.')
        self.keep()
        titled = notes.get(note['id'])
        self.assertEqual((titled['title'], titled['titled_by'], titled['revision']), ('Kitchen sink repair', 'model', 1))
        self.assertIn('Kitchen sink repair', self.copies(note['id'])[0])
        self.assertNotIn(SECRET, prompts[0])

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

    def test_tidy_up_changes_nothing_when_the_model_drops_a_secret_or_text(self):
        body = f'um so the token is {SECRET} and and it expires in march i think'
        self.answering({'text': 'The token is secret and it expires in March, I think. Remember to rotate it.'},
                       {'text': 'Ok.'})
        note = notes.create(body)
        for _ in range(2):
            with self.assertRaises(notes.ModelUnavailable):
                notes.tidy(note['id'], revision=1)
        self.assertEqual((notes.get(note['id'])['body'], notes.versions(note['id'])), (body, []))

    def test_long_text_is_tidied_in_pieces_that_join_to_the_whole(self):
        text = '\n\n'.join(f'Paragraph {n}: ' + 'words of the note ' * 20 for n in range(30))
        pieces = notes._pieces(text)
        self.assertEqual(''.join(pieces), text)
        self.assertGreater(len(pieces), 3)
        self.assertLessEqual(max(map(len, pieces)), notes.TIDY_PIECE)
        solid = 'x' * (notes.TIDY_PIECE * 2 + 10)
        self.assertEqual(''.join(notes._pieces(solid)), solid)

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


class ApiTests(Fixture):
    def setUp(self):
        super().setUp()
        from imprint import api
        self.app = api.app
        self.http = dashboard_client(self.app)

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

    def test_without_the_dashboards_secret_nothing_is_read_or_written(self):
        note = self.http.post('/api/notes', json={'body': f'The token is {SECRET} until March.'}).json()
        del self.http.headers[dashboard_auth.HEADER]
        for method, path in (('GET', ''), ('POST', ''), ('GET', f"/{note['id']}"), ('PATCH', f"/{note['id']}"),
                             ('DELETE', f"/{note['id']}"), ('GET', f"/{note['id']}/versions"),
                             ('POST', f"/{note['id']}/tidy")):
            with self.subTest(method=method, path=path):
                answer = self.http.request(method, '/api/notes' + path, json={} if method != 'GET' else None)
                self.assertEqual(answer.status_code, 403)
                self.assertNotIn(SECRET, answer.text)


if __name__ == '__main__':
    unittest.main()
