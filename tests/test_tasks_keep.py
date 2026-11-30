"""Keep to this device: a device takes only its own Tasks, and paired devices leave them alone (ADR 0272)."""

import io
import os
import time
from contextlib import redirect_stdout
from unittest.mock import patch

from imprint import cli_tasks, tasks
from imprint.dispatch import loop, status

from test_dispatch_api import DispatchApiCase

ELSEWHERE = 'device-b-123456'


def made_elsewhere(title: str, **fields) -> str:
    """A Task made on a paired device, as sync brings it."""
    with patch('imprint.tasks.actors._device', return_value=ELSEWHERE):
        return tasks.create(title, project='shop', status='ready', acceptance=['ok'], **fields)['id']


class KeepTests(DispatchApiCase):
    def setUp(self):
        super().setUp()
        self.mine = self.task
        self.theirs = made_elsewhere('Made on the other device')

    def takeable(self):
        return {s['id'] for s in tasks.takeable(workspace='default')}

    def test_off_by_default_every_device_takes_every_task(self):
        self.assertEqual(tasks.keeping(), set())
        self.assertEqual(self.takeable(), {self.mine, self.theirs})

    def test_a_device_that_keeps_to_itself_takes_only_its_own_tasks(self):
        tasks.set_keep_to_device(True)
        self.assertEqual(self.takeable(), {self.mine})
        status.switch('default', True)
        self.assertEqual([s['id'] for s in loop.candidates('default')], [self.mine])
        tasks.set_keep_to_device(False)
        self.assertEqual(self.takeable(), {self.mine, self.theirs})

    def test_paired_devices_leave_a_keeping_devices_tasks_alone(self):
        stats = tasks.sync_import([{'type': 'setting', 'key': f'keep:{ELSEWHERE}', 'value': 'on',
                                    'updated_at': time.time()}])
        self.assertEqual(stats['inserted'], 1)
        self.assertEqual(tasks.keeping(), {ELSEWHERE})
        self.assertEqual(self.takeable(), {self.mine})
        theirs_in_review = made_elsewhere('Their review')
        tasks.move(theirs_in_review, 'review')
        status.switch('default', True)
        self.assertNotIn(theirs_in_review, [s['id'] for s in loop.reviews('default')])

    def test_a_malformed_keep_setting_from_a_peer_is_skipped(self):
        stats = tasks.sync_import([{'type': 'setting', 'key': 'keep:x', 'value': 'on', 'updated_at': time.time()},
                                   {'type': 'setting', 'key': f'keep:{ELSEWHERE}', 'value': 'yes',
                                    'updated_at': time.time()}])
        self.assertEqual(stats['skipped'], 2)
        self.assertEqual(tasks.keeping(), set())

    def test_an_agent_asked_by_the_person_can_still_claim_one(self):
        tasks.set_keep_to_device(True)
        agent = tasks.agent('conversation:asked', client='codex')
        self.assertEqual(tasks.claim(self.theirs, actor=agent)['task']['status'], 'in_progress')

    def test_the_strip_and_the_command_line_switch_it(self):
        answer = self.api.put('/api/tasks/dispatch', json={'keep': True}).json()
        self.assertTrue(answer['keep'])
        self.assertEqual(self.api.put('/api/tasks/dispatch', json={'keep': 'yes'}).status_code, 400)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli_tasks.main(['dispatch', 'keep', 'off']), 0)
        self.assertIn('keeps to itself in default: off', out.getvalue())
        self.assertEqual(tasks.keeping(), set())
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}), patch('sys.stderr', io.StringIO()):
            self.assertNotEqual(cli_tasks.main(['dispatch', 'keep', 'on']), 0)  # never from a Dispatched session
        self.assertEqual(tasks.keeping(), set())
