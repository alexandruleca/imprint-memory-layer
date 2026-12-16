"""Decks (ADR 0457): what makes a slide, speaker notes kept apart from a
Version's files, the deck script on the entry, the slide a Comment names, and
what a paired device on v0.78.0 does with one. The script itself runs in the
dashboard's Playwright suite (artifact-deck.spec.ts)."""

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from imprint import artifacts, artifacts_api, artifacts_tool, cli_artifacts
from imprint.artifacts import bundle, comments, deck, demos, origin, search, store, sync as artifact_sync, thumbnails
from imprint.tasks import USER

import test_artifacts_sync
from test_artifacts import AGENT, DESCRIPTION, ArtifactsTestCase
from test_artifacts_demos import recording

ROOT = Path(__file__).resolve().parent.parent
SLIDES = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Plans</title></head>
<body>
<section id="intro"><h1>Welcome</h1><p>The room.</p></section>
<section id="pricing"><img src="plans.png"><br><h1>Three <em>plans</em></h1><section><p>Pro</p></section></section>
<section id="next"><p>Ship Monday.</p></section>
</body></html>
"""
SECRET = 'SPEAKER-NOTES-TOKEN-never-leave-qz9'
NOTES = json.dumps({'intro': f'Say hello. {SECRET}', 'pricing': 'Pause on Pro.'})


def make_deck(workspace=None, **overrides):
    given = dict(title='Pricing deck', description=DESCRIPTION, kind='deck', actor=AGENT, workspace=workspace,
                 files={'index.html': SLIDES, 'notes.json': NOTES, 'plans.svg': '<svg xmlns="http://www.w3.org/2000/svg"/>'})
    return artifacts.create(**{**given, **overrides})


def paths(version):
    return [item['path'] for item in version['files']]


class SlideTests(unittest.TestCase):
    def test_slides_are_the_sections_directly_under_the_body(self):
        # An <img> or <br> has no end tag, and a section inside a slide is part of it.
        self.assertEqual(deck.slides_of(SLIDES), [{'id': 'intro', 'title': 'Welcome'},
                                                  {'id': 'pricing', 'title': 'Three plans'},
                                                  {'id': 'next', 'title': 'next'}])
        self.assertEqual(deck.slides_of('<section id="one"></section><section id="two"></section>'),
                         [{'id': 'one', 'title': 'one'}, {'id': 'two', 'title': 'two'}])  # no <body> written

    def test_a_slide_is_named_by_its_label_before_its_heading(self):
        found = deck.slides_of('<section id="a" data-title="First" aria-label="No"><h2>No</h2></section>'
                               '<section id="b" aria-label=" The\n second "><h2>No</h2></section>'
                               '<section id="c"><div><h3>Third</h3></div><h1>No</h1></section>')
        self.assertEqual([slide['title'] for slide in found], ['First', 'The second', 'Third'])

    def test_what_is_not_a_deck_is_refused_with_what_to_change(self):
        for html, message in (
                ('<body><p>No sections</p></body>', 'at least one slide: a <section id='),
                ('<body><main><section id="a"></section></main></body>', 'directly under <body>'),
                ('<section id="a"></section><section></section>', 'Slide 2 needs an id'),
                ('<section id="2nd"></section>', 'Slide 1 needs an id: a letter'),
                ('<section id="a"></section><section id="a"></section>', "Two slides have the id 'a'"),
                ('<section id="a"><h1>A</h1><section id="b"><h1>B</h1></section>', 'close every slide')):
            with self.subTest(html=html), self.assertRaisesRegex(ValueError, message):
                deck.slides_of(html)

    def test_notes_are_an_object_from_slide_id_to_text(self):
        slides = deck.slides_of(SLIDES)
        self.assertEqual(deck.check_notes(NOTES.encode(), slides)['pricing'], 'Pause on Pro.')
        for notes, message in ((b'\xff', 'not UTF-8 JSON'), (b'{', 'not UTF-8 JSON'), (b'[]', 'an object from slide id'),
                               (b'{"outro": "x"}', "'outro', which is no slide of this deck: intro, pricing, next"),
                               (b'{"intro": 1}', 'are not text'),
                               (json.dumps({'intro': 'x' * 20_001}).encode(), '20,001 characters; at most 20,000')):
            with self.subTest(notes=notes[:20]), self.assertRaisesRegex(ValueError, message):
                deck.check_notes(notes, slides)


class DeckTests(ArtifactsTestCase):
    def serve(self, state, path='index.html', query='', dest='iframe', marker=''):
        return origin.respond('GET', f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/{marker}{path}', query,
                              '127.0.0.1:8421', '127.0.0.1', dest=dest)

    # ── Publishing, editing and reading ──

    def test_an_agent_publishes_edits_and_reads_a_deck_and_its_notes(self):
        state = make_deck()
        first = state['versions'][0]
        self.assertEqual((state['kind'], paths(first)), ('deck', ['index.html', 'plans.svg']))
        self.assertEqual(first['notes']['size'], len(NOTES))
        state = artifacts.edit(state['id'], base=state['latest'], note='Date', actor=AGENT,
                               edits=[{'old': 'Ship Monday.', 'new': 'Ship Tuesday.'}])
        self.assertEqual((state['kind'], state['versions'][1]['notes']), ('deck', first['notes']))
        state = artifacts.edit(state['id'], base=state['latest'], note='Notes', actor=AGENT, path='notes.json',
                               edits=[{'old': 'Pause on Pro.', 'new': 'Pause on Team.'}])
        self.assertIn(b'Ship Tuesday.', artifacts.read_file(state['id'])[3])
        self.assertIn(b'Pause on Team.', artifacts.read_file(state['id'], path='notes.json')[3])
        self.assertIn('notes.json', artifacts_tool.read('get', artifact=state['id'], workspace='default'))
        self.assertIn(SECRET, artifacts_tool.read('read', artifact=state['id'], path='notes.json', workspace='default'))
        # Without them, it is a deck still.
        state = artifacts.publish(state['id'], base=state['latest'], files={'notes.json': None}, note='No notes', actor=AGENT)
        self.assertEqual(state['kind'], 'deck')
        self.assertNotIn('notes', state['versions'][-1])
        # The person restores the first Version with its notes.
        state = artifacts.restore(state['id'], first['id'], actor=USER)
        self.assertEqual((state['kind'], state['versions'][-1]['notes']), ('deck', first['notes']))

    def test_a_deck_is_only_published_by_name_and_with_slides(self):
        self.assertEqual(self.make(files={'index.html': SLIDES})['kind'], 'page')
        with self.assertRaisesRegex(ValueError, 'at least one slide'):
            make_deck(files={'index.html': '<body><p>No sections</p></body>'})
        with self.assertRaisesRegex(ValueError, 'not HTML'):
            make_deck(files={'slides.md': '# One'})
        with self.assertRaisesRegex(ValueError, 'no slide of this deck'):
            make_deck(files={'index.html': SLIDES, 'notes.json': '{"outro": "x"}'})
        with self.assertRaisesRegex(ValueError, 'not available yet'):
            self.make(kind='canvas')

    def test_a_change_never_turns_a_deck_into_a_page_by_itself(self):
        state = make_deck()
        for edits, message in (([{'old': ' id="next"', 'new': ''}], 'Slide 3 needs an id'),
                               ([{'old': '<section id="intro">', 'new': '<section id="hello">'}], "notes for 'intro'")):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                artifacts.edit(state['id'], base=state['latest'], edits=edits, note='Break it', actor=AGENT)
        # Another entry does not change the Kind either.
        moved = artifacts.publish(state['id'], base=state['latest'], files={'deck.html': SLIDES}, entry='deck.html',
                                  note='Another entry', actor=AGENT)
        self.assertEqual((moved['kind'], moved['versions'][-1]['entry']), ('deck', 'deck.html'))

    def test_notes_never_become_an_ordinary_file_unasked(self):
        state = make_deck()
        with self.assertRaisesRegex(ValueError, 'Remove it in the same publish'):
            artifacts.publish(state['id'], base=state['latest'], kind='page', note='A page', actor=AGENT)
        page = artifacts.publish(state['id'], base=state['latest'], kind='page', files={'notes.json': None},
                                 note='A page', actor=AGENT)
        self.assertEqual((page['kind'], paths(page['versions'][-1])), ('page', ['index.html', 'plans.svg']))
        for name in ('Notes.json', 'slides/notes.json'):
            with self.subTest(name), self.assertRaisesRegex(ValueError, f'{name} would be an ordinary file'):
                make_deck(files={'index.html': SLIDES, name: NOTES})

    def test_a_page_keeps_a_file_called_notes_json_as_any_other(self):
        state = self.make(files={'index.html': '<h1>Data</h1>', 'notes.json': '[1]'})
        self.assertEqual(paths(state['versions'][0]), ['index.html', 'notes.json'])
        self.assertEqual(self.serve(state, 'notes.json', dest='empty')[0], 200)
        self.assertIn('notes.json', [f['path'] for f in bundle.unpack(bundle.pack(state, state['latest'], None, 0))[0]['files']])
        # Published as a deck, it is the speaker notes from then on.
        state = artifacts.publish(state['id'], base=state['latest'], files={'index.html': SLIDES, 'notes.json': NOTES},
                                  kind='deck', note='A deck', actor=AGENT)
        self.assertEqual(paths(state['versions'][-1]), ['index.html'])

    # ── Where the notes go, and where they do not ──

    def test_no_public_link_presentation_or_demo_holds_the_notes(self):
        state = make_deck()
        header, contents = bundle.unpack(bundle.pack(state, state['latest'], None, 0))
        self.assertEqual([f['path'] for f in header['files']], ['index.html', 'plans.svg'])
        self.assertNotIn(SECRET.encode(), b''.join([json.dumps(header).encode(), *contents.values()]))
        # The recording of a Presentation is what the page holds, and this is all the page can reach.
        for marker in ('', '.present-' + 'A' * 16 + '/'):
            with self.subTest(marker=marker):
                status, body, _ = self.serve(state, 'notes.json', dest='empty', marker=marker)
                self.assertEqual((status, SECRET.encode() in body), (404, False))
                status, body, _ = self.serve(state, marker=marker)
                self.assertEqual((status, SECRET.encode() in body), (200, False))
        demo = demos.save(state['id'], recording(state['latest']), title='Demo of the deck')['state']['versions'][-1]
        self.assertIn('presented/index.html', paths(demo))
        held = b''.join(store.get_file('default', item['sha256']) for item in demo['files'])
        self.assertNotIn(SECRET.encode(), held)
        self.assertNotIn('notes', demo)

    def test_saved_demo_lists_the_slides_shown_once_per_turn_even_after_a_late_join(self):
        state = make_deck()
        batches = recording(state['latest'])
        # The second key batch repeats the Chapter already on screen.
        slides = deck.slides_of(SLIDES)
        for batch, index in zip(batches, [0, 1, 1, 2]):
            event = next(e for e in batch['events'] if e['k'] == 'chapter')
            event.update(slide=slides[index]['id'], title=slides[index]['title'])
        saved = demos.save(state['id'], batches, title='Demo of the deck')['state']['versions'][-1]
        chapters = demos.manifest_of('default', saved)['chapters']
        self.assertEqual([c['title'] for c in chapters], ['Welcome', 'Three plans', 'next'])
        self.assertEqual([c['at'] for c in chapters], [0, 1100, 2800])

    def test_the_person_finds_the_notes_among_the_files(self):
        state = make_deck()
        shown = artifacts_api._version(state, state['versions'][0], 'default', {})
        self.assertEqual([f['path'] for f in shown['files']], ['index.html', 'plans.svg', 'notes.json'])
        self.assertEqual(shown['size'], sum(f['size'] for f in shown['files']))
        with zipfile.ZipFile(io.BytesIO(artifacts_api.download(state['id'], state['latest'], 'default').body)) as kept:
            self.assertEqual(kept.read('notes.json').decode(), NOTES)
        self.assertIn('notes.json', cli_artifacts._show_text(state, state['versions'][0], 'default'))
        self.assertIn(('notes.json', NOTES.encode()), cli_artifacts._read_version(state, state['versions'][0], 'default'))

    def test_search_holds_the_slides_and_not_the_notes(self):
        found = search.text(make_deck())
        self.assertIn('Ship Monday.', found)
        self.assertNotIn(SECRET, found)

    def test_a_deck_deleted_or_pruned_gives_up_its_notes(self):
        state = make_deck()
        notes = state['versions'][0]['notes']['sha256']
        self.assertIn(notes, self.files_on_disk())
        artifacts.delete(state['id'], actor=USER)
        self.assertNotIn(notes, self.files_on_disk())

    # ── Showing it ──

    def test_the_entry_shows_itself_with_the_deck_script_under_the_same_policy(self):
        state, page = make_deck(), self.make()
        status, body, headers = self.serve(state)
        self.assertEqual((status, body.count(b'<script data-imprint-deck>')), (200, 1))
        self.assertIn(origin.deck_script(), body)
        policy = dict(headers)['Content-Security-Policy']
        plain = dict(self.serve(page)[2])['Content-Security-Policy']
        self.assertEqual(policy.replace(state['id'], page['id']).replace(state['latest'], page['latest']), plain)
        self.assertTrue(origin.deck_script().isascii())
        self.assertNotIn(b'</script', origin.deck_script().lower())
        # The deck script runs before the pin tool and the recorder, and only on the opened entry.
        pinned = self.serve(state, query='pin')[1]
        self.assertLess(pinned.index(b'data-imprint-deck'), pinned.index(b'data-kind="deck"'))
        presented = self.serve(state, marker='.present-' + 'A' * 16 + '/')[1]
        self.assertLess(presented.index(b'data-imprint-deck'), presented.index(b'data-kind="deck"'))
        self.assertLess(presented.index(b'data-kind="deck"'), presented.index(b'data-imprint-present'))
        self.assertNotIn(b'data-imprint-deck', self.serve(state, dest='empty')[1])
        self.assertNotIn(b'data-imprint-deck', self.serve(page)[1])

    def test_the_dashboard_and_the_thumbnail_open_the_entry_itself(self):
        state = make_deck()
        with patch.dict(origin._state, server=object(), port=8421):
            shown = artifacts_api._version(state, state['versions'][0], 'default', {})['view']
            pictured = thumbnails.Job('default', state['uid'], state['id'], state['latest'], 1, 'deck', 'index.html', '',
                                      0, True).url()
        self.assertTrue(shown.endswith('/index.html'), shown)
        self.assertEqual(pictured, shown)

    def test_a_comment_on_a_slide_names_the_slide(self):
        state = make_deck()
        for path, expected in (('section:nth-of-type(2) > h1:nth-of-type(1)', 'slide pricing "Three plans": Three plans'),
                               ('section:nth-of-type(3)', 'slide next: Ship Monday.'), ('', 'Welcome')):
            with self.subTest(path=path):
                _, made = comments.add(state['id'], None, 'Check it', {'type': 'element', 'path': path, 'x': .5, 'y': .5})
                found = comments.hint('default', artifacts.get(state['id']), made)
                self.assertTrue(found.startswith(expected), found)
        self.assertIn('slide pricing', artifacts_tool.read('get', artifact=state['id'], workspace='default'))


class DeckSyncTests(unittest.TestCase):
    """Two devices on this release, then one on v0.78.0."""
    setUp = test_artifacts_sync.ArtifactsSyncTests.setUp
    exchange = test_artifacts_sync.ArtifactsSyncTests.exchange
    exchanged = test_artifacts_sync.ArtifactsSyncTests.exchanged

    def test_the_notes_reach_a_paired_device(self):
        state = make_deck('default')
        self.exchanged()
        peer = artifacts.get(state['id'], 'peer')
        self.assertEqual(peer['versions'], artifacts.get(state['id'], 'default')['versions'])
        self.assertEqual(artifacts.read_file(state['id'], path='notes.json', workspace='peer')[3].decode(), NOTES)

    def test_a_version_whose_notes_are_malformed_is_refused(self):
        state = make_deck('default')
        with store.reading('default') as conn:
            event = next(event for event in store.events(conn, state['uid']) if event['kind'] == 'published')
        self.assertIsNotNone(artifact_sync._checked(event))
        for notes in ('notes.json', {}, {'sha256': '../x', 'size': 1}, {'sha256': 'a' * 64, 'size': -1},
                      {'sha256': 'a' * 64, 'size': True}, {'sha256': 'a' * 64, 'size': 2 ** 40}):
            with self.subTest(notes=notes):
                self.assertIsNone(artifact_sync._checked({**event, 'data': {**event['data'], 'notes': notes}}))

    def test_a_store_an_older_release_projected_takes_up_the_notes(self):
        state = make_deck('default')
        with store.writing('default') as conn:
            old = {**state, 'versions': [{key: value for key, value in version.items() if key != 'notes'}
                                         for version in state['versions']]}
            conn.execute('UPDATE artifacts SET state = ?', (json.dumps(old),))
            conn.execute('DELETE FROM refs WHERE sha = ?', (state['versions'][0]['notes']['sha256'],))
            conn.execute('PRAGMA user_version = 2')
        self.assertEqual(artifacts.get(state['id'], 'default')['versions'], state['versions'])
        self.assertIn(f'f:{state["versions"][0]["notes"]["sha256"]}', artifact_sync.manifest('default'))

    def test_v0_78_0_keeps_the_deck_shows_its_source_and_never_shares_the_notes(self):
        """The released code itself, from the repository's history."""
        release = subprocess.run(['git', '-C', str(ROOT), 'archive', 'v0.78.0', 'imprint'], capture_output=True)
        if release.returncode:
            self.skipTest('the v0.78.0 tag is not in this checkout')
        state = make_deck('default')
        state = artifacts.edit(state['id'], base=state['latest'], note='Date', actor=AGENT, workspace='default',
                               edits=[{'old': 'Ship Monday.', 'new': 'Ship Tuesday.'}])
        wanted = artifact_sync.plan('default', list(artifact_sync.manifest('default')), {})
        sent = [record for batch in artifact_sync.export('default', wanted, 100) for record in batch]
        with tempfile.TemporaryDirectory() as folder:
            with tarfile.open(fileobj=io.BytesIO(release.stdout)) as archive:
                archive.extractall(folder, filter='data')
            env = {**os.environ, 'PYTHONPATH': folder, 'IMPRINT_DATA_DIR': str(Path(folder, 'data')), 'IMPRINT_WORKSPACE': ''}
            ran = subprocess.run([sys.executable, '-c', OLD_DEVICE], input=json.dumps(sent), env=env, cwd=folder,
                                 capture_output=True, encoding='utf-8', timeout=120)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        old = json.loads(ran.stdout)
        # Every Version with its files, and its source as what the person sees.
        self.assertEqual(old['versions'], [[version['id'], 'deck', paths(version)] for version in state['versions']])
        self.assertTrue(old['whole'])
        self.assertIn('Ship Tuesday.', old['shown'])
        self.assertIn('<pre', old['shown'])
        # A Public link that device answers, and the page its agents' edits make of the deck.
        self.assertNotIn(SECRET, old['bundled'])
        self.assertIn('Ship Tuesday.', old['bundled'])
        # Its edit comes back as a page, without the notes; the deck's own Versions keep them.
        artifact_sync.import_records(old['events'], 'default')
        back = artifacts.get(state['id'], 'default')
        self.assertEqual([version['kind'] for version in back['versions']], ['deck', 'deck', 'page'])
        self.assertEqual([bool(version.get('notes')) for version in back['versions']], [True, True, False])
        self.assertEqual(paths(back['versions'][-1]), ['index.html', 'plans.svg'])


OLD_DEVICE = '''
import json, sys
from imprint import artifacts
from imprint.artifacts import bundle, render, store, sync
sync.import_records(json.load(sys.stdin), 'default')
state = artifacts.listing(workspace='default')[0]
latest = state['versions'][-1]
data = artifacts.read_file(state['id'], workspace='default')[3]
found = {
    'versions': [[v['id'], v['kind'], [f['path'] for f in v['files']]] for v in state['versions']],
    'whole': all(store.has_file('default', f['sha256']) for v in state['versions'] for f in v['files']),
    'shown': render.view(latest['kind'], latest['entry'], data, state['title']),
    'bundled': bundle.pack(state, latest, 'default', 0).decode('latin-1')}
artifacts.edit(state['id'], base=state['latest'], edits=[{'old': 'Tuesday', 'new': 'Friday'}], note='Later',
               actor={'kind': 'agent', 'device': 'old', 'session': 's', 'name': 'olaf', 'client': 'codex'},
               workspace='default')
found['events'] = [record for batch in sync.export('default', sync.plan('default', list(sync.manifest('default')), {}), 100)
                   for record in batch]
print(json.dumps(found))
'''


if __name__ == '__main__':
    unittest.main()
