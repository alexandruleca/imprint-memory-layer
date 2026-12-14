"""``imprint tasks``: the user's view of the Board from a terminal (ADR 0208)."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from emulation import slack

ROOT = Path(__file__).resolve().parent.parent


class CliTasksTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name) / 'data'
        self.data.mkdir()
        # The person prepares the Board before the refusal test starts its own Dispatched session.
        self.enterContext(patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.data)}))
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        os.environ.pop('IMPRINT_WORKSPACE', None)
        self.cwd = Path(directory.name) / 'shop'
        self.cwd.mkdir()
        (self.cwd / 'package.json').write_text('{"name": "shop"}')
        (self.data / 'workspace.json').write_text('{"active": "default", "known": ["default", "work"]}')

    def run_cli(self, *args, ok=True):
        env = {**os.environ, 'PYTHONPATH': str(ROOT)}
        done = subprocess.run([sys.executable, '-m', 'imprint.cli_tasks', *args], cwd=self.cwd, env=env,
                              capture_output=True, text=True, encoding='utf-8', timeout=slack(120))
        if ok:
            self.assertEqual(done.returncode, 0, done.stderr)
        return done

    def test_create_then_list_show_and_board(self):
        made = json.loads(self.run_cli('create', 'Fix the checkout total', '--priority', 'p1', '--tag', 'cart',
                                       '--criterion', 'Totals include tax', '--ready', '--json').stdout)
        self.assertEqual((made['project'], made['status'], made['priority'], made['tags']),
                         ('shop', 'ready', 'P1', ['cart']))
        self.assertEqual(made['created_by']['kind'], 'user')
        listed = self.run_cli('list').stdout
        self.assertIn(f"{made['id']} P1 Fix the checkout total · shop #cart", listed)
        shown = self.run_cli('show', made['id']).stdout
        self.assertIn('Created by the user', shown)
        self.assertIn('- Totals include tax', shown)
        board = self.run_cli().stdout
        self.assertIn('Ready (1)', board)
        self.assertEqual(json.loads(self.run_cli('list', '--status', 'Ready', '--json').stdout)[0]['id'], made['id'])
        self.assertEqual(json.loads(self.run_cli('list', '--project', 'elsewhere', '--json').stdout), [])

    def test_a_dispatched_session_reads_the_board_but_writes_nothing_as_the_person(self):
        made = json.loads(self.run_cli('create', 'Rotate the signing key', '--criterion', 'Old key revoked',
                                       '--ready', '--json').stdout)
        task = made['id']
        self.run_cli('block', task, 'Which key store?', '--option', 'Vault', '--option', 'KMS',
                     '--recommend', '1', '--category', 'security')
        before = self.run_cli('history', task, '--json').stdout
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run-1'}):
            for args in (('answer', task, '--option', '1'), ('unblock', task), ('move', task, 'done'),
                         ('cancel', task), ('assign', task, '--remove', 'user'), ('comment', task, 'done here'),
                         ('edit', task, '--title', 'x'), ('create', 'More work'), ('autonomy', 'ready'),
                         ('inbox', '--read'), ('pickup', task), ('delete', task, '--yes')):
                done = self.run_cli(*args, ok=False)
                self.assertEqual(done.returncode, 1, args)
                self.assertIn('refused inside a Dispatched session', done.stderr, args)
            for args in (('show', task), ('list',), ('history', task), ('inbox',), ('autonomy',)):
                self.run_cli(*args)
        self.assertEqual(self.run_cli('history', task, '--json').stdout, before)

    def test_mistakes_exit_nonzero_with_the_reason(self):
        done = self.run_cli('create', 'No criteria', '--ready', ok=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn('acceptance criterion', done.stderr)
        done = self.run_cli('show', 'T-zzzzz', ok=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn('No task T-zzzzz', done.stderr)

    def test_tasks_stay_in_their_workspace(self):
        self.run_cli('create', 'Here', '--workspace', 'default')
        listed = json.loads(self.run_cli('list', '--workspace', 'work', '--json').stdout)
        self.assertEqual(listed, [])
        done = self.run_cli('create', 'Lost', '--workspace', 'nowhere', ok=False)
        self.assertIn("Unknown workspace 'nowhere'", done.stderr)


    def test_the_user_shapes_moves_and_deletes_tasks(self):
        feature = json.loads(self.run_cli('create', 'Checkout', '--json').stdout)['id']
        task = json.loads(self.run_cli('create', 'Total line', '--json').stdout)['id']
        self.run_cli('edit', task, '--priority', 'P0', '--criterion', 'Shows tax')
        self.run_cli('append', task, 'Resolved: round half up.')
        self.run_cli('tag', task, '--add', 'cart')
        self.run_cli('assign', task, '--add', 'user')
        self.run_cli('link', task, '--feature', feature)
        self.run_cli('move', task, 'ready')
        self.run_cli('block', task, 'Waiting for prices')
        got = json.loads(self.run_cli('show', task, '--json').stdout)
        self.assertEqual((got['priority'], got['status'], got['tags'], got['assignees'], got['feature']),
                         ('P0', 'ready', ['cart'], ['user'], feature))
        self.assertEqual(got['blocked']['reason'], 'Waiting for prices')
        self.assertIn('Resolved: round half up.', got['description'])
        listed = json.loads(self.run_cli('list', '--feature', feature, '--tag', 'cart', '--assignee', 'user',
                                         '--priority', 'P0', '--text', 'total', '--json').stdout)
        self.assertEqual([t['id'] for t in listed], [task])
        self.run_cli('unblock', task)
        done = self.run_cli('release', task, ok=False)
        self.assertIn('no claim to release', done.stderr)
        self.run_cli('cancel', task)
        self.assertEqual(json.loads(self.run_cli('show', task, '--json').stdout)['status'], 'cancelled')
        self.run_cli('delete', task, '--yes')
        done = self.run_cli('show', task, ok=False)
        self.assertIn('was deleted', done.stderr)
        done = self.run_cli('delete', feature, ok=False)
        self.assertIn('--yes', done.stderr)


    def test_autonomy_next_and_handoff_from_the_terminal(self):
        self.assertIn('ready', self.run_cli('autonomy').stdout)
        self.run_cli('autonomy', 'stale')
        self.assertIn('stale', self.run_cli('autonomy').stdout)
        feature = json.loads(self.run_cli('create', 'Checkout', '--json').stdout)['id']
        task = json.loads(self.run_cli('create', 'First', '--ready', '--criterion', 'x', '--feature', feature,
                                       '--json').stdout)['id']
        frontier = json.loads(self.run_cli('next', '--feature', feature, '--json').stdout)
        self.assertEqual([t['id'] for t in frontier], [task])
        handoff = json.loads(self.run_cli('handoff', task, '--json').stdout)
        self.assertEqual(handoff['task']['id'], task)
        self.assertIsNone(handoff['previous_holder'])


    def test_progress_from_the_terminal(self):
        feature = json.loads(self.run_cli('create', 'Checkout', '--json').stdout)['id']
        task = json.loads(self.run_cli('create', 'Total', '--feature', feature, '--criterion', 'x', '--json').stdout)['id']
        self.run_cli('move', task, 'done')
        report = json.loads(self.run_cli('progress', '--json').stdout)
        self.assertEqual([(p['name'], p['done'], p['total']) for p in report['projects']], [('shop', 1, 1)])
        self.assertEqual(report['projects'][0]['days_left'], 0)
        self.assertIn('Checkout (shop): 1 of 1 done (100%) · finished', self.run_cli('progress').stdout)


if __name__ == '__main__':
    unittest.main()
