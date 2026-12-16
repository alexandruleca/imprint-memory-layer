"""The deck Kind (ADR 0448): publish and validate slides, strip speaker notes
from outbound channels, inject the deck script, and keep Versions on an older
paired device."""

from __future__ import annotations

import json
import unittest

from imprint import artifacts, artifacts_tool
from imprint.artifacts import bundle, comments, deck as D, demos, origin, render, store

from test_artifacts import AGENT, DESCRIPTION, ArtifactsTestCase
from test_artifacts_demos import recording
from test_artifacts_sync import ArtifactsSyncTests


DECK_HTML = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Plans</title></head>
<body>
<section id="intro"><h1>Welcome</h1><p>The room.</p></section>
<section id="pricing"><h1>Pricing</h1><p>Three plans.</p></section>
<section id="next"><h1>Next</h1><p>Ship Monday.</p></section>
</body></html>
"""
NOTES_SECRET = 'SPEAKER-NOTES-TOKEN-never-leave-qz9'
NOTES = json.dumps({'intro': f'Say hello. {NOTES_SECRET}', 'pricing': 'Pause on Pro.'}, ensure_ascii=False)


def deck_files(notes: str | None = NOTES) -> dict:
    files = {'index.html': DECK_HTML}
    if notes is not None:
        files[D.NOTES] = notes
    return files


class DeckPublishTests(ArtifactsTestCase):
    def make_deck(self, **overrides):
        given = dict(title='Pricing deck', description=DESCRIPTION, kind='deck',
                     files=deck_files(), actor=AGENT)
        given.update(overrides)
        return artifacts.create(**given)

    def test_an_agent_publishes_edits_and_reads_a_deck(self):
        state = self.make_deck()
        self.assertEqual(state['kind'], 'deck')
        version = artifacts.version_of(state, None)
        self.assertEqual(version['entry'], 'index.html')
        self.assertEqual({f['path'] for f in version['files']}, {'index.html', D.NOTES})
        state = artifacts.edit(state['id'], base=state['latest'],
                               edits=[{'old': 'Ship Monday.', 'new': 'Ship Tuesday.'}],
                               note='Date', actor=AGENT)
        self.assertEqual(state['kind'], 'deck')
        _, _, _, data = artifacts.read_file(state['id'])
        self.assertIn(b'Ship Tuesday.', data)
        text = artifacts_tool.read('get', artifact=state['id'], workspace='default')
        self.assertIn('deck', text.lower())
        self.assertIn(state['id'], text)

    def test_a_deck_without_slides_or_with_slides_istaryo_cannot_tell_apart_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'at least one slide'):
            self.make_deck(files={'index.html': '<!DOCTYPE html><body><p>No sections</p></body>'})
        with self.assertRaisesRegex(ValueError, 'needs an id'):
            self.make_deck(files={'index.html': '<body><section><h1>A</h1></section></body>'})
        with self.assertRaisesRegex(ValueError, 'share the id'):
            self.make_deck(files={'index.html': '<body><section id="a"></section><section id="a"></section></body>'})
        with self.assertRaisesRegex(ValueError, 'not a slide id'):
            self.make_deck(files={'index.html': DECK_HTML, D.NOTES: json.dumps({'missing': 'x'})})
        # An HTML entry without kind=deck stays a page.
        self.assertEqual(self.make(files={'index.html': DECK_HTML})['kind'], 'page')
        with self.assertRaisesRegex(ValueError, 'not available yet'):
            self.make(kind='canvas')

    def test_slides_of_reads_sections_without_an_explicit_body(self):
        slides = D.slides_of('<section id="one"><h1>One</h1></section><section id="two"></section>')
        self.assertEqual([s['id'] for s in slides], ['one', 'two'])
        self.assertEqual(slides[0]['title'], 'One')


class DeckOutboundTests(ArtifactsTestCase):
    def make_deck(self):
        return artifacts.create(title='Pricing deck', description=DESCRIPTION, kind='deck',
                                files=deck_files(), actor=AGENT)

    def test_speaker_notes_are_absent_from_bundle_presentation_and_demo(self):
        state = self.make_deck()
        packed = bundle.pack(state, state['latest'], None, 0)
        self.assertNotIn(NOTES_SECRET.encode(), packed)
        header, contents = bundle.unpack(packed)
        self.assertNotIn(D.NOTES, [f['path'] for f in header['files']])
        self.assertTrue(all(NOTES_SECRET.encode() not in data for data in contents.values()))

        # Under a Presentation folder the origin refuses notes, so the stream
        # cannot fetch them; the served entry does not hold their text either.
        marker = '.present-' + 'A' * 16
        path = f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/{marker}/{D.NOTES}'
        status, body, _ = origin.respond('GET', path, '', '127.0.0.1:8421', '127.0.0.1')
        self.assertEqual(status, 404)
        self.assertNotIn(NOTES_SECRET.encode(), body)
        entry = f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/{marker}/index.html'
        status, page, headers = origin.respond('GET', entry, '', '127.0.0.1:8421', '127.0.0.1',
                                               dest='iframe')
        self.assertEqual(status, 200)
        self.assertNotIn(NOTES_SECRET.encode(), page)
        self.assertIn(b'data-imprint-deck', page)
        self.assertIn(b'data-imprint-present', page)
        policy = dict(part.split(' ', 1) for part in dict(headers)['Content-Security-Policy'].split('; '))
        self.assertEqual(policy['sandbox'], origin.SANDBOX)

        # A Demo of the deck carries the slides, not the notes.
        saved = demos.save(state['id'], recording(state['latest']), title='Demo of Pricing deck')
        demo = saved['state']
        demo_version = artifacts.version_of(demo, None)
        paths = [f['path'] for f in demo_version['files']]
        self.assertTrue(any(p.startswith('presented/') for p in paths))
        self.assertNotIn(f'presented/{D.NOTES}', paths)
        blob = b''.join(store.get_file('default', item['sha256']) for item in demo_version['files'])
        self.assertNotIn(NOTES_SECRET.encode(), blob)

        # The Version on this device still holds the notes.
        _, _, _, notes = artifacts.read_file(state['id'], path=D.NOTES)
        self.assertIn(NOTES_SECRET.encode(), notes)


class DeckOriginAndCommentTests(ArtifactsTestCase):
    def make_deck(self):
        return artifacts.create(title='Pricing deck', description=DESCRIPTION, kind='deck',
                                files=deck_files(), actor=AGENT)

    def test_the_deck_script_is_added_and_the_policy_stays(self):
        state = self.make_deck()
        path = f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/index.html'
        plain = origin.respond('GET', path, '', '127.0.0.1:8421', '127.0.0.1', dest='iframe')
        self.assertEqual(plain[0], 200)
        self.assertIn(b'<script data-imprint-deck>', plain[1])
        self.assertIn(origin.deck_script(), plain[1])
        policy = dict(part.split(' ', 1) for part in dict(plain[2])['Content-Security-Policy'].split('; '))
        self.assertEqual(policy['sandbox'], origin.SANDBOX)
        self.assertNotIn('allow-same-origin', policy['sandbox'])
        # A fetch of the HTML as data gets no script (Sec-Fetch-Dest empty of navigations).
        data = origin.respond('GET', path, '', '127.0.0.1:8421', '127.0.0.1', dest='empty')
        self.assertNotIn(b'data-imprint-deck', data[1])
        pinned = origin.respond('GET', path, 'pin', '127.0.0.1:8421', '127.0.0.1', dest='iframe')
        self.assertIn(b'data-imprint-deck', pinned[1])
        self.assertIn(b'data-kind="deck"', pinned[1])
        script = origin.deck_script()
        self.assertTrue(script.isascii())
        self.assertNotIn(b'</script', script.lower())
        # Thumbnails and the API treat a deck like a page: no ?view.
        self.assertTrue(D.shows_itself('deck'))
        self.assertIsNone(render.view('deck', 'index.html', DECK_HTML.encode(), 'Pricing deck'))

    def test_a_comment_on_a_slide_names_that_slide(self):
        state = self.make_deck()
        pin = {'type': 'element', 'path': 'section:nth-of-type(2) > h1:nth-of-type(1)', 'x': 0.5, 'y': 0.5}
        _, made = comments.add(state['id'], None, 'Check the price', pin)
        hint = comments.hint('default', artifacts.get(state['id']), made)
        self.assertIn('slide pricing', hint)
        text = artifacts_tool.read('get', artifact=state['id'], workspace='default')
        self.assertIn('slide pricing', text)
        # Opening the Comment: the deck script shows the slide whose section
        # holds the focused pin (covered by the script's focus handler).
        self.assertIn("data.type === 'focus'", origin.deck_script().decode())
        self.assertIn('sectionOf', origin.deck_script().decode())


class DeckSyncCompatTests(ArtifactsSyncTests):
    def test_a_paired_device_on_v0_78_keeps_deck_versions_and_shows_them_as_code(self):
        state = artifacts.create(title='Pricing deck', description=DESCRIPTION, kind='deck',
                                 files=deck_files(), actor=AGENT, workspace='default')
        self.exchanged()
        peer = artifacts.get(state['id'], 'peer')
        self.assertEqual(peer['kind'], 'deck')
        self.assertEqual(len(peer['versions']), 1)
        self.assertEqual({f['path'] for f in peer['versions'][0]['files']}, {'index.html', D.NOTES})
        for item in peer['versions'][0]['files']:
            self.assertTrue(store.has_file('peer', item['sha256']))
        # v0.78.0: view URL for every Kind other than page, and render.view
        # fell through to highlighted source for an unknown Kind.
        old_uses_view = peer['kind'] != 'page'
        self.assertTrue(old_uses_view)
        shown = render.code(DECK_HTML, 'index.html', peer['title'])
        self.assertIn('<pre', shown)
        self.assertIn('Welcome', shown)
        self.assertNotIn('data-imprint-deck', shown)


if __name__ == '__main__':
    unittest.main()
