"""The Artifact origin and the library's API (ADR 0407): Artifacts' files are
served on a second loopback port under a policy that confines each page to
its own Version and a sandbox, the dashboard API answers nothing an
Artifact page asks, and only the person changes Artifacts there."""

import io
import json
import socket
import urllib.error
import urllib.request
import zipfile
import threading
from unittest.mock import DEFAULT, patch

from fastapi.testclient import TestClient

from imprint import artifacts
from imprint.artifacts import origin, render

from dashboard_client import dashboard_client
from test_artifacts import AGENT, DESCRIPTION, PNG, ArtifactsTestCase

HOST = '127.0.0.1:8421'


def get(path, *, host=HOST, peer='127.0.0.1', method='GET', query=''):
    status, body, headers = origin.respond(method, path, query, host, peer)
    return status, body, dict(headers)


class OriginTests(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        self.state = self.make(files={'index.html': '<!DOCTYPE html><h1>Plans</h1><script>fetch("data.json")</script>',
                                      'data.json': '{"plans": 3}'})
        self.version = self.state['latest']
        self.path = f'/{origin.TOKEN}/default/{self.state["id"]}/{self.version}/'

    def test_a_page_is_served_confined_to_its_own_version(self):
        with patch.dict(origin._state, ancestors=('http://127.0.0.1:8420', 'http://localhost:8420')):
            status, body, headers = get(self.path + 'index.html')
        self.assertEqual(status, 200)
        self.assertIn(b'<h1>Plans</h1>', body)
        self.assertEqual(headers['Content-Type'], 'text/html; charset=utf-8')
        policy = dict(part.split(' ', 1) for part in headers['Content-Security-Policy'].split('; '))
        own = f'http://{HOST}{self.path}'
        self.assertEqual(policy['default-src'], "'none'")
        self.assertEqual(policy['connect-src'], own)  # fetch reaches only this Version's files
        for directive in ('script-src', 'style-src', 'img-src', 'font-src'):
            self.assertTrue(policy[directive].startswith(own), directive)
            for cdn in artifacts.CDNS:
                self.assertIn(cdn, policy[directive], directive)
        self.assertEqual(policy['form-action'], "'none'")
        self.assertEqual(policy['base-uri'], "'none'")
        self.assertEqual(policy['frame-ancestors'], 'http://127.0.0.1:8420 http://localhost:8420')
        self.assertEqual(policy['sandbox'], 'allow-scripts allow-popups allow-popups-to-escape-sandbox')
        self.assertNotIn('allow-same-origin', headers['Content-Security-Policy'])
        self.assertEqual(headers['Referrer-Policy'], 'no-referrer')  # the token never reaches a CDN
        self.assertEqual(headers['Access-Control-Allow-Origin'], '*')  # the opaque page reads its own files
        self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
        self.assertNotIn('Set-Cookie', headers)
        status, body, _ = get(self.path + 'data.json')
        self.assertEqual((status, json.loads(body)), (200, {'plans': 3}))

    def test_only_loopback_peers_hosts_and_reads_get_files(self):
        for change, expected in ((dict(peer='192.168.1.9'), 403), (dict(peer=None), 403),
                                 (dict(host='evil.example:8421'), 403), (dict(method='POST'), 405)):
            with self.subTest(change=change):
                self.assertEqual(get(self.path + 'index.html', **change)[0], expected)

    def test_addresses_need_the_token_a_version_id_and_a_plain_path(self):
        bad = {'no token': f'/wrong/default/{self.state["id"]}/{self.version}/index.html',
               'a number': f'/{origin.TOKEN}/default/{self.state["id"]}/v1/index.html',
               'latest': f'/{origin.TOKEN}/default/{self.state["id"]}/latest/index.html',
               'climbing out': self.path + '../../x/index.html',
               'a missing file': self.path + 'nope.html',
               'another workspace': f'/{origin.TOKEN}/work/{self.state["id"]}/{self.version}/index.html',
               'a bad workspace': f'/{origin.TOKEN}/..%2f/{self.state["id"]}/{self.version}/index.html'}
        for reason, path in bad.items():
            with self.subTest(reason=reason):
                self.assertEqual(get(path)[0], 404)

    def test_a_pruned_version_is_gone(self):
        with patch('imprint.artifacts.state.KEEP_VERSIONS', 1):
            artifacts.publish(self.state['id'], base=self.version, files={'data.json': '{}'}, note='Two', actor=AGENT)
            self.assertEqual(get(self.path + 'index.html')[0], 410)

    def test_documents_diagrams_code_and_images_show_through_viewer_pages(self):
        cases = {'notes.md': ('# Notes\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n<script>alert(1)</script>', '<table>'),
                 'flow.mmd': ('graph TD; a-->b', 'class="mermaid"'),
                 'main.py': ('def plans():\n    return 3\n', 'class="hl"'),
                 'logo.svg': ('<svg xmlns="http://www.w3.org/2000/svg"/>', '<img src="logo.svg"')}
        for name, (text, shown) in cases.items():
            with self.subTest(name=name):
                state = self.make(files={name: text})
                path = f'/{origin.TOKEN}/default/{state["id"]}/{state["latest"]}/{name}'
                status, body, headers = get(path, query='view')
                self.assertEqual((status, headers['Content-Type']), (200, 'text/html; charset=utf-8'))
                self.assertIn(shown.encode(), body)
                self.assertNotIn(b'<script>alert', body)  # raw HTML in Markdown is text
                self.assertIn('sandbox', headers['Content-Security-Policy'])
                self.assertEqual(get(path)[1], text.encode())  # without ?view, the file itself
        self.assertIn(render.MERMAID_INTEGRITY, render.diagram('graph TD; a-->b', 'Flow'))
        self.assertIn(f'mermaid@{render.MERMAID_VERSION}/', render.MERMAID_URL)

    def test_the_origin_serves_on_its_port_and_a_taken_port_is_reported(self):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            free = probe.getsockname()[1]
        with patch.object(origin, 'port', return_value=free):
            served = origin.start(8420)
            self.addCleanup(origin.stop)
            self.assertIsNone(served['error'])
            url = origin.version_url('default', self.state['id'], self.version, 'data.json')
            with urllib.request.urlopen(url, timeout=10) as response:
                self.assertEqual(json.loads(response.read()), {'plans': 3})
                self.assertIn("connect-src http://127.0.0.1:", response.headers['Content-Security-Policy'])
            origin.stop()
        with socket.socket() as holder:
            holder.bind(('127.0.0.1', 0))
            holder.listen(1)
            taken = holder.getsockname()[1]
            with patch.object(origin, 'port', return_value=taken):
                refused = origin.start(8420)
            self.assertIn(f'Port {taken} is taken', refused['error'])
            self.assertIsNone(origin.base_url())


class ApiTests(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        from imprint.api import app
        self.app = app
        self.client = dashboard_client(app)
        self.state = self.make(files={'index.html': '<!DOCTYPE html><h1>Plans</h1>', 'style.css': 'h1{}'},
                               project_name='demo', tags=['design'])
        self.second = artifacts.publish(self.state['id'], base=self.state['latest'], files={'style.css': 'h2{}'},
                                        note='Smaller heading', actor=AGENT)
        # Memory search is tested in test_artifacts_search; here it cannot run,
        # as before the embedding model is on a device, unless a test says so.
        self.search = patch.multiple('imprint.artifacts_api.search', rank=DEFAULT, index_later=DEFAULT, purge=DEFAULT)
        self.searched = self.search.start()
        self.addCleanup(self.search.stop)
        self.searched['rank'].side_effect = RuntimeError('the embedding model is not on this device')

    def test_the_library_lists_filters_and_offers_every_value(self):
        library = self.client.get('/api/artifacts').json()
        [card] = library['artifacts']
        self.assertEqual((card['id'], card['title'], card['kind'], card['project'], card['number']),
                         (self.state['id'], 'Pricing page', 'page', 'demo', 2))
        self.assertEqual(card['by']['name'], 'artificer')
        self.assertEqual(library['options']['agents'], ['artificer'])
        self.assertEqual(library['options']['clients'], ['claude-code'])
        for query in ('project=other', 'kind=document', 'tag=nope', 'agent=runesmith', 'client=codex', 'q=nothing'):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f'/api/artifacts?{query}').json()['artifacts'], [])
        self.assertEqual(len(self.client.get('/api/artifacts?q=pricing&project=demo').json()['artifacts']), 1)

    def test_the_search_box_ranks_by_memory_search_and_keeps_the_filters(self):
        notes = self.make(title='Launch notes', description='What we ship on Monday.', project_name='demo',
                          files={'notes.md': '# Launch'})
        elsewhere = self.make(title='Pricing ideas', project_name='other', files={'ideas.md': '# Ideas'})
        # Search ranks the notes first and finds the page by its text; the
        # title "Pricing" alone finds the ideas, whose Project is filtered out.
        self.searched['rank'].side_effect = None
        self.searched['rank'].return_value = [(notes['id'], .8), (elsewhere['id'], .7), (self.state['id'], .5)]
        library = self.client.get('/api/artifacts?q=pricing&project=demo').json()
        self.assertEqual(([c['id'] for c in library['artifacts']], library['search']),
                         ([notes['id'], self.state['id']], 'ranked'))
        self.searched['rank'].assert_called_with('pricing', 'default', limit=200)
        self.searched['rank'].return_value = [(notes['id'], .8)]
        found = self.client.get('/api/artifacts?q=pricing').json()['artifacts']
        # The words' finds follow, newest first.
        self.assertEqual([c['id'] for c in found], [notes['id'], elsewhere['id'], self.state['id']])
        # Without search the words still find what they name, filters kept.
        self.searched['rank'].side_effect = RuntimeError('Qdrant is not running')
        library = self.client.get('/api/artifacts?q=pricing&project=demo').json()
        self.assertEqual(([c['id'] for c in library['artifacts']], library['search']), ([self.state['id']], 'text'))
        self.assertEqual(self.client.get('/api/artifacts').json()['search'], '')

    def test_memory_search_follows_the_persons_changes(self):
        artifact, v1 = self.state['id'], self.state['latest']
        for path, body in ((f'/api/artifacts/{artifact}/rename', {'title': 'Plans page'}),
                           (f'/api/artifacts/{artifact}/describe', {'description': 'The three plans, priced for the launch.'}),
                           (f'/api/artifacts/{artifact}/move', {'project': 'site'}),
                           (f'/api/artifacts/{artifact}/versions/{v1}/restore', {})):
            with self.subTest(path=path):
                self.searched['index_later'].reset_mock()
                self.assertEqual(self.client.post(path, json=body).status_code, 200)
                self.searched['index_later'].assert_called_once_with('default', artifact)
        purged = threading.Event()
        self.searched['purge'].side_effect = lambda ws, a: purged.set()
        self.assertEqual(self.client.post(f'/api/artifacts/{artifact}/delete', json={}).json(), {'deleted': artifact})
        self.assertTrue(purged.wait(5))
        self.searched['purge'].assert_called_once_with('default', artifact)

    def test_an_artifact_lists_its_versions_newest_first_with_their_history(self):
        detail = self.client.get(f'/api/artifacts/{self.state["id"]}').json()
        self.assertEqual([v['number'] for v in detail['versions']], [2, 1])
        newest = detail['versions'][0]
        self.assertEqual((newest['note'], newest['by']['client'], newest['concurrent']), ('Smaller heading', 'claude-code', False))
        self.assertIn(f'&v={newest["id"]}', newest['link'])
        self.assertEqual(self.client.get('/api/artifacts/A-zzzzz').status_code, 404)

    def test_files_come_as_text_or_downloads_never_as_pages(self):
        v1 = self.state['latest']
        response = self.client.get(f'/api/artifacts/{self.state["id"]}/versions/{v1}/files/index.html')
        self.assertEqual(response.headers['content-type'], 'text/plain; charset=utf-8')
        self.assertEqual(response.text, '<!DOCTYPE html><h1>Plans</h1>')
        self.assertIn('sandbox', response.headers['content-security-policy'])
        zipped = self.client.get(f'/api/artifacts/{self.state["id"]}/versions/{v1}/download')
        self.assertIn(f'{self.state["id"]}-v1.zip', zipped.headers['content-disposition'])
        self.assertEqual(sorted(zipfile.ZipFile(io.BytesIO(zipped.content)).namelist()), ['index.html', 'style.css'])
        image = artifacts.create(title='Home shot', description=DESCRIPTION, files={'index.html': '<p></p>'},
                                 actor=AGENT)
        artifacts.set_thumbnail(image['id'], image['latest'], PNG, actor=AGENT)
        thumb = self.client.get(f'/api/artifacts/{image["id"]}/versions/{image["latest"]}/thumbnail')
        self.assertEqual((thumb.status_code, thumb.headers['content-type'], thumb.content), (200, 'image/png', PNG))

    def test_the_persons_actions_need_the_dashboard_secret(self):
        from imprint import dashboard_auth
        anyone = TestClient(self.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        artifact, v1 = self.state['id'], self.state['latest']
        actions = [(f'/api/artifacts/{artifact}/rename', {'title': 'Plans page'}),
                   (f'/api/artifacts/{artifact}/tag', {'tags': ['pricing']}),
                   (f'/api/artifacts/{artifact}/pin', {'pinned': True}),
                   (f'/api/artifacts/{artifact}/move', {'project': 'site'}),
                   (f'/api/artifacts/{artifact}/versions/{v1}/keep', {'kept': True}),
                   (f'/api/artifacts/{artifact}/versions/{v1}/restore', {}),
                   (f'/api/artifacts/{artifact}/delete', {})]
        for path, body in actions:
            with self.subTest(path=path):
                self.assertTrue(dashboard_auth.person_action('POST', path))
                self.assertEqual(anyone.post(path, json=body).status_code, 403)
        detail = None
        for path, body in actions[:-1]:
            detail = self.client.post(path, json=body)
            self.assertEqual(detail.status_code, 200, detail.text)
        state = artifacts.get(artifact)
        self.assertEqual((state['title'], state['tags'], state['pinned'], state['project'], state['number']),
                         ('Plans page', ['pricing'], True, 'site', 3))
        self.assertTrue(artifacts.version_of(state, v1)['kept'])
        self.assertEqual(state['versions'][-1]['by']['kind'], 'user')
        self.assertEqual(self.client.post(actions[-1][0], json={}).json(), {'deleted': artifact})
        self.assertEqual(artifacts.listing(), [])

    def test_an_artifact_page_reads_and_changes_nothing_through_the_dashboard(self):
        # What a browser sends for a request an Artifact page makes: its origin
        # is opaque (null) and its site another one, or, opened on its own
        # origin without the sandbox, the Artifact origin itself.
        anyone = TestClient(self.app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        secret = dashboard_client(self.app).headers
        page_headers = [{'Origin': 'null', 'Sec-Fetch-Site': 'cross-site'},
                        {'Origin': 'null'},
                        {'Origin': 'http://127.0.0.1:8421', 'Sec-Fetch-Site': 'same-site'},
                        {'Sec-Fetch-Site': 'same-site', 'Sec-Fetch-Mode': 'cors'},
                        {'Sec-Fetch-Site': 'cross-site', 'Sec-Fetch-Mode': 'no-cors'}]
        for headers in page_headers:
            for method, path in (('GET', '/api/artifacts'), ('GET', f'/api/artifacts/{self.state["id"]}'),
                                 ('GET', '/api/tasks/board'), ('GET', '/api/artifacts/origin'),
                                 ('POST', f'/api/artifacts/{self.state["id"]}/delete')):
                with self.subTest(headers=headers, path=path):
                    # Even a page that somehow held the secret is refused.
                    response = anyone.request(method, path, headers={**headers, **dict(secret)})
                    self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(len(artifacts.listing()), 1)
