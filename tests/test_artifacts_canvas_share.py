"""Canvas pins and the fallback served even by a viewer which predates canvases."""
import json

from imprint import artifacts, artifacts_tool
from imprint.artifacts import bundle, comments
from test_artifacts import ArtifactsTestCase
from test_artifacts_canvas import board, files, publish


class CanvasSharingTests(ArtifactsTestCase):
    def test_pins_move_with_a_screen_and_agents_get_the_id(self):
        state = self.make(kind='canvas', files=files())
        element = dict(type='element', path='button:nth-of-type(1)', screen='browse', x=.4, y=.7)
        point = dict(type='board', page='Storefront', x=-123, y=42)
        for pin in (element, point):
            comments.add(state['id'], state['latest'], 'Change this', pin)
        for pin in (dict(element, screen='gone'), dict(point, page='lost'), dict(point, x=True), dict(point, x=1e30)):
            with self.assertRaises(ValueError):
                comments.add(state['id'], state['latest'], 'No', pin)
        layout = board()
        layout['screens'][0]['x'] += 1000
        newer = publish(state, {'board.json': json.dumps(layout)})
        def positioned(version):
            return comments.placed(version, version['versions'][-1], lambda v: comments.surface_of('default', v))
        self.assertEqual([c['here'] for c in positioned(newer)], [element, point])
        details = artifacts_tool.read('get', artifact=state['id'], workspace='default')
        self.assertIn('screen browse · element button:nth-of-type(1)', details)
        self.assertIn('Raincoat', details)
        self.assertIn("board 'Storefront' at (-123, 42)", details)
        layout['screens'].pop(0)
        layout['start'] = 'basket'
        removed = publish(newer, {'board.json': json.dumps(layout)})
        self.assertEqual([c['where'] for c in positioned(removed)], ['elsewhere', 'carried'])

    def test_legacy_relay_entry_is_a_readable_list_of_screens_with_notes(self):
        layout = board()
        layout['screens'][0]['title'] = '<script>alert(1)</script>'
        state = self.make(kind='canvas', files=files(layout))
        header, contents = bundle.unpack(bundle.pack(state, state['latest'], 'default', 2_000_000_000))
        page = contents[header['entry']].decode()
        self.assertIn('href="views/browse.html"', page)
        self.assertIn('Your basket', page)
        self.assertIn('Verify shipping estimates', page)
        self.assertNotIn('<script>alert', page)
        self.assertIn('board.json', contents)
