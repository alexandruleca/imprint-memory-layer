"""Publish, edit, search and exchange multi-file canvas Versions."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from imprint import artifacts, artifacts_tool
from imprint.artifacts import origin, search, sync
from test_artifacts import AGENT, OTHER, DESCRIPTION, GITHUB_TOKEN, ArtifactsTestCase
import test_artifacts_search
import test_artifacts_sync


def screen(name, title, x):
    return dict(id=name, title=title, file=f'views/{name}.html', page='Storefront',
                x=x, y=-20, width=390, height=844)


def board():
    first = screen('browse', 'Summer collection', 0)
    first['links'] = [dict(selector='#buy', to='basket')]
    return dict(start='browse', screens=[first, screen('basket', 'Your basket', 430)],
                notes=[dict(id='memo', page='Storefront', x=35, y=900, text='Verify shipping estimates')])


def files(layout=None):
    return {'board.json': json.dumps(board() if layout is None else layout),
            'views/browse.html': '<link rel="stylesheet" href="../theme.css"><button id="buy">Raincoat</button>',
            'views/basket.html': '<p>Order summary</p><script>hiddenCopy()</script>',
            'theme.css': 'button { color: teal }'}


def publish(state, changes):
    return artifacts.publish(state['id'], base=state['latest'], files=changes, actor=AGENT, note='Update layout')


class CanvasTests(ArtifactsTestCase):
    def test_agent_lists_screens_and_changes_only_one_file(self):
        def change(action, **kw):
            return artifacts_tool.change(action, actor=AGENT, roots=[], workspace='default',
                                         session_project='shop', **kw)
        with patch.object(search, 'index_later'):
            reply = change('create', title='Shop preview', description=DESCRIPTION, kind='canvas', files=files())
            self.assertIn('Created A-', reply)
            state, = artifacts.listing(kind='canvas')
            reply = change('publish', artifact=state['id'], base=state['latest'], note='Shorten copy',
                           files={'views/basket.html': '<p>Continue to payment</p>'})
            self.assertIn('Published', reply)
        details = artifacts_tool.read('get', artifact=state['id'], workspace='default')
        self.assertIn('browse · "Summer collection" · page "Storefront" · 390 × 844 · views/browse.html', details)
        self.assertIn('basket · "Your basket"', details)
        first, second = artifacts.get(state['id'])['versions']
        self.assertEqual(second['entry'], 'board.json')
        self.assertEqual(second['kind'], 'canvas')
        self.assertEqual([f['path'] for f in second['files'] if f not in first['files']], ['views/basket.html'])

    def test_get_reports_a_removed_element_and_a_bad_selector_without_running_scripts(self):
        layout = board()
        state = self.make(kind='canvas', files=files(layout))

        def details():
            return artifacts_tool.read('get', artifact=state['id'], workspace='default')

        self.assertNotIn('Broken link', details())
        layout['screens'][0]['links'].append(dict(selector='[invalid', to='basket'))
        publish(state, {'views/browse.html': '<p>Sold out</p>', 'board.json': json.dumps(layout)})
        self.assertIn('Broken link on browse: "#buy" → basket', details())
        self.assertIn('Broken link on browse: "[invalid" → basket', details())

    def test_add_move_remove_and_an_edit_that_cannot_overwrite_a_newer_version(self):
        first = self.make(kind='canvas', files=files())
        layout = board()
        layout['screens'].append(screen('payment', 'Card details', 880))
        layout['screens'][1].update(x=512, page='Checkout')
        added = publish(first, {'board.json': json.dumps(layout), 'views/payment.html': '<p>Security code</p>'})
        with self.assertRaisesRegex(artifacts.Conflict, 'newer Version'):
            artifacts.publish(first['id'], base=first['latest'], files={'views/payment.html': 'stale'},
                              actor=OTHER, note='Other edit')
        self.assertEqual(artifacts.get(first['id'])['latest'], added['latest'])
        self.assertIn('Security code', search.text(added))
        self.assertIn('Checkout', search.text(added))
        layout['screens'].pop()
        removed = publish(added, {'board.json': json.dumps(layout), 'views/payment.html': None})
        self.assertNotIn('Security code', search.text(removed))
        self.assertEqual(artifacts.read_file(added['id'], added['latest'], 'views/payment.html')[3],
                         b'<p>Security code</p>')
        edited = artifacts.edit(removed['id'], base=removed['latest'], actor=AGENT, note='New page',
                                edits=[dict(old='Checkout', new='Receipts')])
        self.assertIn('Receipts', search.text(edited))

    def test_refusals_name_the_entry_and_leave_no_version_or_file(self):
        for update, error in [
            (lambda b: b['screens'][0].update(file='missing.html'), r'screens\[0\].*missing.html.*Add'),
            (lambda b: b['screens'][1].update(id='browse'), r'screens\[1\].*repeats id.*browse'),
            (lambda b: b['screens'][0]['links'][0].update(to='gone'), r'links\[0\].to.*unknown screen.*gone'),
            (lambda b: b['screens'][0].update(onload='run()'), r'screens\[0\].*unknown field.*onload'),
            (lambda b: b.update(widht=34), r'board.json.*unknown field.*widht'),
            (lambda b: b.update(start='memo'), r'start.*unknown screen'),
            (lambda b: b['notes'][0].update(text=42), r'notes\[0\].text'),
            (lambda b: b['screens'][1].update(file='views/browse.html'), 'own HTML file'),
            (lambda b: b['screens'][0].update(width=True), 'width'),
            (lambda b: b['screens'][0].update(x=float('inf')), 'screens.*x must'),
            (lambda b: b['screens'][1].update(id='../page'), 'id needs'),
            (lambda b: b['screens'][0]['links'][0].update(url='elsewhere'), 'unknown field.*url'),
        ]:
            layout = board()
            update(layout)
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.make(kind='canvas', files=files(layout))
        self.assertEqual(artifacts.listing(), [])
        self.assertEqual(self.files_on_disk(), set())

    def test_incomplete_edits_never_turn_the_canvas_into_a_page(self):
        state = self.make(kind='canvas', files=files())
        for change in ({'views/browse.html': None}, {'board.json': None}, {'board.json': '{'},
                       {'board.json': '{"screens":[],"screens":[]}'}, {'views/basket.html': 'x\x00y'}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                publish(state, change)
        self.assertEqual(artifacts.get(state['id'])['latest'], state['latest'])

    def test_search_reserves_text_for_later_screens_and_redacts_decoded_markup(self):
        given = files()
        given['views/browse.html'] = '<p>' + 'Coat ' * 500 + '</p>'
        given['views/basket.html'] = '<p>Order summary ' + GITHUB_TOKEN.replace('_', '&#95;') + '</p>'
        state = self.make(kind='canvas', files=given)
        with patch.object(search, 'TEXT_CHARS', 300):
            found = search.text(state)
        self.assertIn('Coat', found)
        self.assertIn('Order summary', found)
        self.assertNotIn(GITHUB_TOKEN, found)
        self.assertIn('REDACTED', found.upper())

    def test_credentials_in_notes_or_screens_refuse_the_whole_publication(self):
        for path in ('board.json', 'views/browse.html'):
            given = files()
            given[path] = given[path].replace('Verify shipping estimates', GITHUB_TOKEN).replace('Raincoat', GITHUB_TOKEN)
            if path == 'board.json':
                given[path] = given[path].replace('ghp_', r'\u0067hp_')
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'credential'):
                self.make(kind='canvas', files=given)
        self.assertEqual(self.files_on_disk(), set())


class CanvasIndexTests(test_artifacts_search.SearchStore):
    def test_only_the_current_screens_and_plain_notes_are_indexed(self):
        state = self.make(kind='canvas', files={**files(), 'unused.html': '<p>Unlisted</p>'})
        search.index('default', state['id'])
        found = self.held(state['id'])
        for word in ('Summer collection', 'Your basket', 'Verify shipping estimates', 'Raincoat', 'Order summary'):
            self.assertIn(word, found)
        for word in ('hiddenCopy', 'Unlisted', 'selector'):
            self.assertNotIn(word, found)
        layout = board()
        layout['screens'].pop()
        layout['screens'][0].pop('links')
        publish(state, {'board.json': json.dumps(layout)})
        search.index('default', state['id'])
        self.assertNotIn('Order summary', self.held(state['id']))


class CanvasSyncTests(unittest.TestCase):
    setUp = test_artifacts_sync.ArtifactsSyncTests.setUp
    exchange = test_artifacts_sync.ArtifactsSyncTests.exchange
    exchanged = test_artifacts_sync.ArtifactsSyncTests.exchanged

    def two_versions(self):
        state = artifacts.create(title='Shop preview', description=DESCRIPTION, kind='canvas',
                                 files=files(), actor=AGENT, workspace='default')
        return publish(state, {'views/basket.html': '<p>Continue to payment</p>'})

    def test_two_devices_keep_all_versions_and_their_files(self):
        state = self.two_versions()
        self.exchanged()
        peer = artifacts.get(state['id'], 'peer')
        self.assertEqual(state['versions'], peer['versions'])
        self.assertIn('Continue to payment', search.text(peer, 'peer'))
        self.assertIn('Your basket', artifacts_tool.read('get', artifact=state['id'], workspace='peer'))

    def test_released_device_preserves_each_version_and_every_blob(self):
        root = Path(__file__).resolve().parents[1]
        release = subprocess.run(['git', '-C', str(root), 'archive', 'v0.78.0', 'imprint'], capture_output=True)
        if release.returncode:
            self.skipTest('the v0.78.0 tag is not in this checkout')
        state = self.two_versions()
        wanted = sync.plan('default', list(sync.manifest('default')), {})
        sent = [record for batch in sync.export('default', wanted, 100) for record in batch]
        with tempfile.TemporaryDirectory() as folder:
            with tarfile.open(fileobj=io.BytesIO(release.stdout)) as archive:
                archive.extractall(folder, filter='data')
            env = {**os.environ, 'PYTHONPATH': folder, 'IMPRINT_DATA_DIR': str(Path(folder, 'data')), 'IMPRINT_WORKSPACE': ''}
            ran = subprocess.run([sys.executable, '-c', OLD_DEVICE], input=json.dumps(sent), env=env, cwd=folder,
                                 capture_output=True, encoding='utf-8', timeout=120)
        self.assertEqual(ran.returncode, 0, ran.stderr)
        self.assertEqual(json.loads(ran.stdout), [[v['id'], 'canvas', v['files']] for v in state['versions']])


class StillTests(ArtifactsTestCase):
    """The board's still (its first page, for thumbnails) and the screens the dashboard frames."""
    ANCESTORS = ('http://127.0.0.1:8420',)

    def get(self, state, path, query=''):
        with patch.dict(origin._state, ancestors=self.ANCESTORS):
            status, body, headers = origin.respond('GET', f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/{path}', query,
                                                   '127.0.0.1:8421', '127.0.0.1', 'iframe')
        headers = dict(headers)
        return status, body.decode(), dict(part.split(' ', 1) for part in headers['Content-Security-Policy'].split('; '))

    def canvas(self, layout, **extra):
        return self.make(title='Shop preview', kind='canvas', files={**files(layout), **extra})

    def test_the_still_frames_the_first_page_alone_and_runs_no_script(self):
        layout = board()
        layout['screens'].insert(1, {**screen('mail', 'Receipt "<b>"', 0), 'page': 'Emails'})
        layout['notes'][0]['text'] = '<script>alert(1)</script>'
        state = self.canvas(layout, **{'views/mail.html': '<p>Thanks</p>'})
        status, page, policy = self.get(state, 'board.json', 'view')
        self.assertEqual(status, 200)
        self.assertEqual(page.count('<iframe'), 2)
        self.assertIn('src="views/browse.html"', page)
        self.assertNotIn('mail.html', page)
        self.assertIn('&lt;script&gt;alert(1)', page)
        self.assertNotIn('<script', page)
        self.assertNotIn('script-src', policy)
        self.assertEqual(policy['default-src'], "'none'")
        self.assertEqual(policy['frame-src'], f'http://127.0.0.1:8421/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/')

    def test_a_screen_keeps_the_sandbox_and_only_the_dashboard_and_the_still_frame_it(self):
        state = self.canvas(board())
        _, page, policy = self.get(state, 'views/browse.html')
        self.assertEqual(page, files()['views/browse.html'])
        _, prototype, rules = self.get(state, 'views/browse.html', 'prototype')
        self.assertIn('data-imprint-canvas', prototype)
        self.assertEqual(rules, policy)
        self.assertNotIn('data-imprint-canvas', self.get(state, 'board.json', 'view&prototype')[1])
        self.assertEqual(policy['sandbox'], origin.SANDBOX)
        self.assertEqual(policy['frame-ancestors'], 'http://127.0.0.1:8420 http://127.0.0.1:8421')
        ordinary = self.make(files={'index.html': '<p>Page</p>'})
        self.assertEqual(self.get(ordinary, 'index.html')[2]['frame-ancestors'], 'http://127.0.0.1:8420')

    def test_a_board_this_device_cannot_read_shows_its_source(self):
        state = self.canvas(board())
        with patch.object(origin, 'get_file', return_value=b'{"screens": []}'):
            status, page, policy = self.get(state, 'board.json', 'view')
        self.assertEqual(status, 200)
        self.assertIn('screens', page)
        self.assertNotIn('<iframe', page)
        self.assertEqual(policy['sandbox'], origin.SANDBOX)


OLD_DEVICE = '''
import json, sys
from imprint import artifacts
from imprint.artifacts import store, sync
sync.import_records(json.load(sys.stdin), 'default')
state = artifacts.listing(workspace='default')[0]
assert all(store.has_file('default', f['sha256']) for v in state['versions'] for f in v['files'])
print(json.dumps([[v['id'], v['kind'], v['files']] for v in state['versions']]))
'''
