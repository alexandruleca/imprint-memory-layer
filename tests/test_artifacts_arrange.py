"""One person's edits to a canvas must survive a concurrent publish."""
import json
from unittest.mock import patch

from fastapi.testclient import TestClient

from dashboard_client import dashboard_client
from imprint import artifacts
from imprint.artifacts import canvas, changes, search
from test_artifacts import AGENT, ArtifactsTestCase
from test_artifacts_canvas import board, files, publish, screen


class ArrangeTests(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        from imprint.api import app
        self.client = dashboard_client(app)
        self.anyone = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        self.start = self.make(kind='canvas', files=files())
        self.artifact = self.start['id']
        self.path = f'/api/artifacts/{self.artifact}/arrange'
        self.base = self.start['latest']

    def save(self, *edits):
        with patch.object(search, 'index_later'):
            return self.client.post(self.path, json=dict(base=self.base, changes=edits))

    def test_only_the_person_can_publish_a_layout(self):
        edits = [dict(op='screen', id='browse', x=100)]
        self.assertEqual(self.anyone.post(self.path, json=dict(base=self.base, changes=edits)).status_code, 403)
        with self.assertRaises(PermissionError):
            changes.arrange(self.artifact, base=self.base, actor=AGENT, changes=edits)
        for edit in [dict(file='views/edit.html'), dict(width=-10), dict(title='Other'), dict(links=[]),
                     dict(page='Other'), dict(height=False), dict(text='hello')]:
            result = self.save(*edits, dict(op='screen', id='basket', **edit))
            self.assertEqual(result.status_code, 400, result.text)
        self.assertEqual(artifacts.get(self.artifact)['latest'], self.base)

    def test_one_save_on_the_newer_files_reports_a_gone_screen_and_blocks_a_stale_agent(self):
        newer = board()
        newer['screens'].pop()
        newer['screens'][0].update(y=75, title='New collection', links=[], height=920)
        newer['screens'].append(screen('new', 'New page', 1300))
        newer['notes'][0]['y'] = 999
        agent = publish(self.start, {'board.json': json.dumps(newer), 'views/new.html': '<p>New file</p>',
                                     'views/browse.html': '<p>Changed</p>', 'views/basket.html': None})
        result = self.save(dict(op='screen', id='browse', x=120, width=560),
                           dict(op='screen', id='basket', y=90), dict(op='note', id='memo', text='Ready'),
                           dict(op='add', id='added', text='New', page='Storefront', x=50, y=50))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['skipped'], ['basket'])
        state = artifacts.get(self.artifact)
        self.assertEqual(len(state['versions']), 3)
        latest = state['versions'][-1]
        self.assertEqual(latest['parent'], agent['latest'])
        self.assertEqual(latest['by']['kind'], 'user')
        self.assertEqual(latest['note'], 'Moved 1 screen, resized 1 screen, added 1 note, edited 1 note')
        newer['screens'][0].update(x=120, width=560)
        newer['notes'][0]['text'] = 'Ready'
        newer['notes'].append(dict(id='added', text='New', page='Storefront', x=50, y=50))
        self.assertEqual(canvas.read(latest, 'default'), newer)
        self.assertEqual(artifacts.read_file(self.artifact, latest['id'], 'views/browse.html')[3], b'<p>Changed</p>')
        with self.assertRaisesRegex(artifacts.Conflict, f"by user.*Read it.*{latest['id']}"):
            publish(agent, {'views/new.html': 'stale'})

    def test_nothing_left_to_apply_does_not_consume_a_version(self):
        self.assertTrue(self.save(dict(op='remove', id='memo')).json()['saved'])
        result = self.save(dict(op='note', id='memo', text='Lost'))
        self.assertEqual(result.json()['skipped'], ['memo'])
        self.assertFalse(result.json()['saved'])
        state = artifacts.get(self.artifact)
        self.assertEqual(state['number'], 2)
        self.assertEqual(canvas.read(state['versions'][-1], 'default')['notes'], [])
