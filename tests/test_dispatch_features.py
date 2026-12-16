"""The person lets the Dispatcher work a Feature (ADR 0258)."""

import io
import os
import time
import uuid
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from imprint import cli_tasks, tasks
from imprint.tasks.actors import USER
from imprint.dispatch import loop, status

from test_dispatch_loop import LoopCase


class FeatureSwitchCase(LoopCase):
    def setUp(self):
        super().setUp()
        self.feature = tasks.create('Build it', project='shop', kind='feature')['id']
        self.first = tasks.create('First part', project='shop', status='ready', acceptance=['ok'], priority='P1',
                                  feature=self.feature)['id']
        self.second = tasks.create('Second part', project='shop', status='ready', acceptance=['ok'], priority='P1',
                                   feature=self.feature, blockers=[self.first])['id']
        status.switch('default', True)

    def ids(self, found):
        return [state['id'] for state in found]


class SwitchTests(FeatureSwitchCase):
    def test_only_the_person_switches_it_and_only_on_a_feature(self):
        self.assertIs(tasks.get(self.feature)['dispatch'], False)  # off by default, and shown on every Feature
        self.assertNotIn('dispatch', tasks.get(self.task))  # a Task has no such switch
        self.assertIs(tasks.dispatch_feature(self.feature, True)['dispatch'], True)
        agent = tasks.agent('conversation:a1', client='claude-code')
        with self.assertRaises(PermissionError):
            tasks.dispatch_feature(self.feature, False, actor=agent)
        with self.assertRaises(ValueError):
            tasks.dispatch_feature(self.task, True)  # a standalone Task is taken by itself
        with self.assertRaises(ValueError):
            tasks.dispatch_feature(self.feature, 'yes')
        self.assertIs(tasks.dispatch_feature(self.feature, False, actor=USER)['dispatch'], False)

    def test_a_switch_a_paired_device_sends_counts_only_from_the_person(self):
        created = next(e for e in tasks.history(self.feature) if e['kind'] == 'created')

        def arrives(actor: str):
            now = time.time()
            tasks.sync_import([{'type': 'event', 'id': uuid.uuid4().hex, 'task': created['task'], 'kind': 'edited',
                                'hlc': f'{int(now * 1000):013d}.0000', 'device': 'device-b', 'actor': actor,
                                'session': None if actor == 'user' else 'conversation:b1', 'agent': None,
                                'client': None if actor == 'user' else 'codex', 'recorded_at': now,
                                'data': {'dispatch': True}}])
        arrives('agent')
        self.assertIs(tasks.get(self.feature)['dispatch'], False)
        arrives('user')
        self.assertIs(tasks.get(self.feature)['dispatch'], True)


class TakingItTests(FeatureSwitchCase):
    def test_the_dispatcher_takes_its_frontier_only_while_it_is_on(self):
        self.assertEqual(self.ids(loop.candidates('default')), [self.task])  # only the standalone Task
        tasks.dispatch_feature(self.feature, True)
        # The first part, before the standalone P2 Task; the second waits on the first.
        self.assertEqual(self.ids(loop.candidates('default')), [self.first, self.task])
        # Agents working unasked still take only standalone Tasks (ADR 0219).
        self.assertEqual(tasks.next_task(project='shop')['id'], self.task)
        tasks.dispatch_feature(self.feature, False)
        self.assertEqual(self.ids(loop.candidates('default')), [self.task])

    def test_its_tasks_in_review_are_reviewed_while_it_is_on(self):
        tasks.move(self.first, 'review')
        self.assertNotIn(self.first, self.ids(loop.reviews('default')))
        tasks.dispatch_feature(self.feature, True)
        self.assertIn(self.first, self.ids(loop.reviews('default')))

    @patch.dict(os.environ, {'IMPRINT_DISPATCH_FEATURE_BRANCHES': 'false'})
    def test_a_per_task_feature_switched_on_is_worked_by_a_dispatched_session(self):
        tasks.move(self.task, 'backlog')  # leave the Feature's Task first in line
        tasks.dispatch_feature(self.feature, True)
        run = self.dispatcher.dispatch()
        self.assertEqual(run['task'], self.first)
        self.settle()
        self.assertEqual(tasks.get(self.first)['status'], 'review')


class CommandTests(FeatureSwitchCase):
    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), patch('sys.stderr', err):
            code = cli_tasks.main(['dispatch', *args])
        return code, out.getvalue() + err.getvalue()

    def test_the_command_switches_it_and_refuses_a_dispatched_session(self):
        code, text = self.cli('feature', self.feature, 'on')
        self.assertEqual(code, 0, text)
        self.assertIn('the Dispatcher works its Tasks', text)
        self.assertIs(tasks.get(self.feature)['dispatch'], True)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}):
            self.assertEqual(self.cli('feature', self.feature, 'off')[0], 0)  # switching off is always allowed
            code, text = self.cli('feature', self.feature, 'on')
        self.assertEqual(code, 1)
        self.assertIn('refused inside a Dispatched session', text)
        self.assertIs(tasks.get(self.feature)['dispatch'], False)


if __name__ == '__main__':
    unittest.main()
