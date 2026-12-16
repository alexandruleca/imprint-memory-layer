"""The Dispatcher's switch and loop (ADR 0220, Dispatcher 3)."""

import functools
import io
import json
import os
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from imprint import cli_tasks, processes, tasks
from imprint.dispatch import dispatched, guards, loop, setup, store

from test_dispatch_run import DispatchCase


def _until(predicate, timeout=30.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


class LoopCase(DispatchCase):
    def setUp(self):
        super().setUp()
        self.dispatcher = loop.Dispatcher(interval=0, poll=0.05)
        self.addCleanup(self.dispatcher.stop, 'was stopped because the test ended')

    def settle(self):
        """Watch until every session the Dispatcher started has ended."""
        self.assertTrue(_until(lambda: (self.dispatcher.watch(), not self.dispatcher.sessions)[1]))


class SwitchTests(LoopCase):
    def test_the_dispatcher_is_off_by_default_and_dispatches_nothing(self):
        self.assertFalse(store.switched_on('default'))
        self.assertIsNone(self.dispatcher.dispatch())
        self.assertFalse(self.record.exists())

    def test_switched_on_it_dispatches_the_first_ready_task_and_records_the_outcome(self):
        later = tasks.create('Second', project='shop', status='ready', acceptance=['ok'], priority='P3')['id']
        store.switch('default', True)

        run = self.dispatcher.dispatch()
        self.assertEqual(run['task'], self.task)  # P2 before P3
        self.settle()

        self.assertEqual(store.get(run['id'])['outcome'], 'review')
        self.assertEqual(tasks.get(self.task)['status'], 'review')
        self.assertEqual(tasks.get(later)['status'], 'ready')

    def test_one_session_at_a_time_by_default(self):
        tasks.create('Second', project='shop', status='ready', acceptance=['ok'])
        store.switch('default', True)
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            first = self.dispatcher.dispatch()
            self.assertIsNotNone(first)
            self.assertIsNone(self.dispatcher.dispatch())
            self.assertTrue(self.dispatcher.busy())
            self.dispatcher.sessions[first['id']].stop('was stopped because the test ended')
            self.settle()
        self.assertFalse(self.dispatcher.busy())

    def test_a_workspace_switched_off_gives_no_work(self):
        from imprint import config
        config.register_workspace('other')
        tasks.create('Elsewhere', project='shop', status='ready', acceptance=['ok'], workspace='other')
        store.switch('other', True)
        store.switch('default', False)
        with patch.object(loop.folders, 'resolve', return_value={'ok': False, 'reason': 'not here'}):
            self.dispatcher.dispatch()
        self.assertEqual(self.dispatcher.skipped, {'shop': 'not here'})  # only the other workspace was looked at
        self.assertEqual(tasks.get(self.task)['status'], 'ready')

    def test_tasks_outside_the_rules_of_next_are_not_taken(self):
        tasks.move(self.task, 'backlog')
        feature = tasks.create('A feature', project='shop', status='ready', acceptance=['ok'])['id']
        tasks.create('Part of it', project='shop', status='ready', acceptance=['ok'], feature=feature)
        tasks.create('For Codex', project='shop', status='ready', acceptance=['ok'], assignees=['codex'])
        tasks.create('For you', project='shop', status='ready', acceptance=['ok'], assignees=['user'])
        store.switch('default', True)

        self.assertEqual(loop.candidates('default'), [])
        self.assertIsNone(self.dispatcher.dispatch())

    def test_a_ready_task_made_a_feature_before_its_tasks_exist_is_not_taken(self):
        # T-e5zyz: the window between a Feature and its first Task (ADRs 0242, 0250).
        tasks.edit(self.task, kind='feature')
        made = tasks.create('Checkout', project='shop', kind='feature')['id']
        store.switch('default', True)

        self.assertEqual(loop.candidates('default'), [])
        self.assertIsNone(self.dispatcher.dispatch())
        self.assertFalse(self.record.exists())
        self.assertEqual([tasks.get(t)['holder'] for t in (self.task, made)], [None, None])

    def test_autonomy_off_dispatches_nothing(self):
        tasks.set_autonomy('off')
        store.switch('default', True)
        self.assertIsNone(self.dispatcher.dispatch())

    def test_a_project_without_a_folder_is_passed_over_with_its_reason(self):
        tasks.create('Nowhere', project='nowhere', status='ready', acceptance=['ok'], priority='P0')
        store.switch('default', True)
        run = self.dispatcher.dispatch()

        self.assertEqual(run['task'], self.task)
        self.assertIn('istaryo workspace map nowhere', self.dispatcher.skipped['nowhere'])
        self.settle()

    def test_pass_over_is_logged_once_until_the_reason_changes_or_the_task_starts(self):
        store.switch('default', True)
        err = io.StringIO()
        with redirect_stderr(err):
            with patch.object(dispatched, 'start', side_effect=ValueError('waiting for the first Blocker')) as start:
                for _ in range(3):
                    self.assertIsNone(self.dispatcher.dispatch())
                self.assertEqual(start.call_count, 3)
                self.assertEqual(err.getvalue().splitlines(), [
                    f'[imprint] dispatcher passed over {self.task}: waiting for the first Blocker',
                ])
                start.side_effect = ValueError('waiting for the second Blocker')
                self.assertIsNone(self.dispatcher.dispatch())
                self.assertIsNone(self.dispatcher.dispatch())
            self.assertEqual(err.getvalue().splitlines()[1:], [
                f'[imprint] dispatcher passed over {self.task}: waiting for the second Blocker',
            ])
            run = self.dispatcher.dispatch()
        self.assertEqual(run['task'], self.task)
        self.assertEqual(err.getvalue().splitlines()[-1], f'[imprint] dispatcher started {self.task}')
        self.settle()

    def test_pass_over_is_logged_again_after_the_task_leaves_the_candidates(self):
        store.switch('default', True)
        err = io.StringIO()
        with redirect_stderr(err), patch.object(dispatched, 'start', side_effect=ValueError('waiting')):
            self.assertIsNone(self.dispatcher.dispatch())
            tasks.move(self.task, 'backlog')
            self.assertIsNone(self.dispatcher.dispatch())
            tasks.move(self.task, 'ready')
            self.assertIsNone(self.dispatcher.dispatch())
        self.assertEqual(err.getvalue().splitlines(), [f'[imprint] dispatcher passed over {self.task}: waiting'] * 2)

    def test_concurrency_zero_starts_none(self):
        store.switch('default', True)
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_CONCURRENCY': '0'}):
            self.assertIsNone(self.dispatcher.dispatch())


class StoppingTests(LoopCase):
    def test_device_off_stops_and_releases_instead_of_dispatching_again(self):
        from imprint import board_device
        store.switch('default', True)
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            run = self.dispatcher.dispatch()
            self.assertTrue(_until(lambda: self.record.exists()))
            with patch.object(board_device, 'enabled', return_value=False):
                self.dispatcher.tick()
                self.settle()
                self.assertIsNone(self.dispatcher.dispatch())
        ended = store.get(run['id'])
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', board_device.OFF))
        self.assertIsNone(tasks.get(self.task)['holder'])

    def test_a_session_past_its_limit_is_stopped(self):
        store.switch('default', True)
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), \
             patch.object(loop.dispatched, 'Session', functools.partial(dispatched.Session, minutes=0.03)):
            run = self.dispatcher.dispatch()
            self.settle()
        ended = store.get(run['id'])
        self.assertEqual(ended['outcome'], 'failed')
        self.assertIn('limit', ended['detail'])

    def test_stop_from_another_process_records_the_persons_stop_and_releases_the_claim(self):
        store.switch('default', True)
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            run = self.dispatcher.dispatch()
            self.assertTrue(_until(lambda: self.record.exists()))
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(cli_tasks.main(['dispatch', 'stop', run['id']]), 0)
            self.settle()
        ended = store.get(run['id'])
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', 'was stopped by the person'))
        self.assertIsNone(tasks.get(self.task)['holder'])
        self.assertIn('was stopped by the person', [e for e in tasks.history(self.task) if e['kind'] == 'comment'][-1]['data']['text'])

    def test_stopping_the_server_stops_its_sessions(self):
        store.switch('default', True)
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            run = self.dispatcher.dispatch()
            self.dispatcher.stop()
        ended = store.get(run['id'])
        self.assertEqual(ended['detail'], 'was stopped because the dashboard server stopped')
        self.assertFalse(processes.is_alive(run['pid']))

    def test_the_module_reports_busy_while_its_sessions_run(self):
        store.switch('default', True)
        with patch.object(loop, '_dispatcher', self.dispatcher), patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            self.dispatcher.dispatch()
            self.assertTrue(loop.busy())
            for session in list(self.dispatcher.sessions.values()):
                session.stop('was stopped because the test ended')
            self.settle()
            self.assertFalse(loop.busy())


class RecoveryTests(LoopCase):
    def _run(self, *, pid, watcher, identity=None):
        # As the process that started it records them: each process's identity at the start.
        return store.add({'id': f'r{pid}', 'workspace': 'default', 'task': self.task, 'title': 't', 'project': 'shop',
                          'client': 'claude-code', 'role': 'work', 'session': 'dispatch:r', 'pid': pid,
                          'pid_started': identity or processes.started(pid), 'watcher': watcher,
                          'watcher_started': processes.started(watcher), 'started_at': time.time()})

    def test_a_pid_another_process_got_later_is_not_the_session(self):
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
        self.addCleanup(lambda: (unrelated.kill(), unrelated.wait()))
        gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        gone.wait()
        # The session's client ended, and the system gave its pid to an unrelated process.
        run = self._run(pid=unrelated.pid, watcher=gone.pid, identity='an-earlier-process')
        self.assertEqual(loop.running_runs(), [])
        self.dispatcher.recover()

        self.assertNotIn(run['id'], self.dispatcher.sessions)
        self.assertEqual(store.get(run['id'])['detail'], 'ended while no Dispatcher watched it')
        self.assertIsNone(unrelated.poll())  # never signalled

    def test_stop_never_signals_a_process_that_got_the_sessions_pid(self):
        unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
        self.addCleanup(lambda: (unrelated.kill(), unrelated.wait()))
        run = self._run(pid=unrelated.pid, watcher=os.getpid(), identity='an-earlier-process')
        dispatched.request_stop(run['id'])
        time.sleep(0.3)
        self.assertIsNone(unrelated.poll())

    def test_the_sessions_own_process_has_the_identity_it_started_with(self):
        alive = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(lambda: (alive.kill(), alive.wait()))
        identity = processes.started(alive.pid)
        self.assertTrue(identity)
        self.assertTrue(processes.same(alive.pid, identity))
        self.assertFalse(processes.same(alive.pid, None))

    def test_a_gone_session_nobody_watched_is_recorded_as_ended(self):
        gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        gone.wait()
        run = self._run(pid=gone.pid, watcher=gone.pid)
        self.dispatcher.recover()

        self.assertEqual(store.get(run['id'])['detail'], 'ended while no Dispatcher watched it')

    def test_recovery_keeps_a_run_interrupted_by_dashboard_shutdown_out_of_failures(self):
        gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        gone.wait()
        run = self._run(pid=gone.pid, watcher=os.getpid())
        crashed = store.add({**run, 'id': 'crashed', 'watcher': gone.pid, 'watcher_started': None})
        self.dispatcher.begin_shutdown()

        recovered = loop.Dispatcher()
        with patch.object(guards, 'after_failure') as after_failure:
            recovered.recover()
        ended = store.get(run['id'])
        self.assertEqual(ended['outcome'], 'stopped')
        self.assertEqual(ended['detail'], 'was stopped because the dashboard server stopped')
        self.assertEqual(store.get(crashed['id'])['outcome'], 'failed')
        after_failure.assert_called_once_with(store.get(crashed['id']))

    def test_a_running_session_whose_watcher_went_away_is_adopted(self):
        alive = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
        self.addCleanup(lambda: (alive.kill(), alive.wait()))
        gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        gone.wait()
        run = self._run(pid=alive.pid, watcher=gone.pid)
        self.dispatcher.recover()

        self.assertIn(run['id'], self.dispatcher.sessions)

    def test_a_session_another_live_process_watches_is_left_to_it(self):
        alive = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(lambda: (alive.kill(), alive.wait()))
        run = self._run(pid=alive.pid, watcher=alive.pid)
        self.dispatcher.recover()

        self.assertNotIn(run['id'], self.dispatcher.sessions)
        self.assertEqual(len(loop.running_runs()), 1)  # but it counts against the limit


class CommandLineTests(LoopCase):
    def cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli_tasks.main(['dispatch', *args])
        return code, out.getvalue()

    def test_on_off_and_status(self):
        code, text = self.cli('status')
        self.assertEqual(code, 0)
        self.assertIn('Dispatcher for default on this device: off', text)
        self.assertIn(f'Next to take: {self.task}', text)
        self.assertIn('shop: ', text)

        code, text = self.cli('on')
        self.assertIn('Dispatcher for default on this device: on.', text)
        self.assertTrue(store.switched_on('default'))
        self.assertIn('istaryo ui start', text)  # no dashboard server runs in the test

        code, text = self.cli('off', '--json')
        self.assertEqual(json.loads(text), {'workspace': 'default', 'on': False})
        self.assertFalse(store.switched_on('default'))

    def test_stopping_an_unknown_session_fails(self):
        with redirect_stdout(io.StringIO()), patch('sys.stderr', io.StringIO()):
            self.assertEqual(cli_tasks.main(['dispatch', 'stop', 'nope']), 1)

    def refused(self, *args):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), patch('sys.stderr', err):
            self.assertEqual(cli_tasks.main(['dispatch', *args]), 1)
        return err.getvalue()

    def test_a_dispatched_session_cannot_switch_it_on_or_start_a_session(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}):
            self.assertIn('refused inside a Dispatched session', self.refused('on'))
            self.assertIn('refused inside a Dispatched session', self.refused('run', self.task))
            self.assertEqual(self.cli('off')[0], 0)  # switching off is always allowed
        self.assertFalse(store.switched_on('default'))
        self.assertFalse(self.record.exists())
        self.assertEqual(store.recent(5), [])

    def test_backlog_refinement_is_off_by_default_and_switched_on_its_own(self):
        self.assertFalse(store.refining('default'))
        self.assertIn('Dispatcher for default on this device: off', self.cli('status')[1])
        code, text = self.cli('refine', 'on')
        # The Refine role alone (ADR 0237): neither Work nor Review comes with it.
        self.assertEqual((code, store.roles('default')), (0, {'refine'}))
        self.assertIn('Backlog refinement for default on this device: on.', text)
        self.assertIn('Dispatcher for default on this device: refine', self.cli('status')[1])
        self.assertEqual(json.loads(self.cli('refine', 'off', '--json')[1]), {'workspace': 'default', 'refine': False})
        self.assertFalse(store.refining('default'))

    def test_a_dispatched_session_cannot_switch_refinement_on(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}):
            self.assertIn('refused inside a Dispatched session', self.refused('refine', 'on'))
            self.assertEqual(self.cli('refine', 'off')[0], 0)
        self.assertFalse(store.refining('default'))

    def test_run_honours_the_daily_limit(self):
        for n in range(10):
            store.add({'id': f'today{n}', 'workspace': 'default', 'task': self.task, 'title': 't', 'project': 'shop',
                       'client': 'claude-code', 'role': 'work', 'started_at': time.time(), 'ended_at': time.time(),
                       'outcome': 'review', 'pid': 4242})
        self.assertIn('daily limit', self.refused('run', self.task))
        self.assertFalse(self.record.exists())

    def test_run_honours_the_concurrency_limit(self):
        alive = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(lambda: (alive.kill(), alive.wait()))
        store.add({'id': 'busy', 'workspace': 'default', 'task': 'T-other', 'title': 't', 'project': 'shop',
                   'client': 'claude-code', 'role': 'work', 'started_at': time.time(), 'pid': alive.pid,
                   'pid_started': processes.started(alive.pid)})
        self.assertIn('dispatch.concurrency', self.refused('run', self.task))
        self.assertFalse(self.record.exists())



def _dead_run(run_id, task, *, workspace='default'):
    dead = subprocess.Popen([sys.executable, '-c', 'pass'])
    dead.wait()
    return store.add({'id': run_id, 'workspace': workspace, 'task': task, 'title': 't', 'project': 'shop',
                      'client': 'claude-code', 'role': 'work', 'session': dispatched.session_of(run_id),
                      'pid': dead.pid, 'started_at': time.time() - 60, 'watcher': dead.pid})


class GoneTaskTests(LoopCase):
    """A deleted Task, or a workspace gone, never stops the Dispatcher (T-cm0rb)."""

    def test_a_task_deleted_while_its_session_runs_stops_it_and_the_loop_goes_on(self):
        other = tasks.create('Next', project='shop', status='ready', acceptance=['ok'], priority='P3')['id']
        store.switch('default', True)
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch.object(dispatched, 'LOST_CHECK', 0.1):
            run = self.dispatcher.dispatch()
            self.assertEqual(run['task'], self.task)
            tasks.delete(self.task, actor=tasks.USER)
            self.settle()
        ended = store.get(run['id'])
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', 'was stopped: the Task was deleted'))
        self.assertEqual(self.dispatcher.dispatch()['task'], other)
        self.settle()

    def test_a_restart_records_the_end_of_runs_whose_task_or_workspace_is_gone(self):
        _dead_run('deleted', self.task)
        _dead_run('elsewhere', self.task, workspace='gone')
        tasks.delete(self.task, actor=tasks.USER)
        fresh = loop.Dispatcher(interval=0, poll=0.05)
        # Its first pass starts the project setup thread, which no stop waits for: it
        # would open the next test's store as that test begins, or hold this one's open.
        quiet = patch.object(setup, 'start')
        quiet.start()
        self.addCleanup(quiet.stop)
        with patch.object(loop.clients, 'detected'):  # its background check would outlive the test
            fresh.start()
            self.addCleanup(fresh.stop)
        self.assertEqual([store.get(r)['outcome'] for r in ('deleted', 'elsewhere')], ['stopped', 'stopped'])

    def test_one_runs_error_does_not_keep_the_others_from_being_taken_on(self):
        _dead_run('broken', self.task)
        _dead_run('fine', self.task)
        finish = dispatched.finish

        def failing(run_id, *args, **kwargs):
            if run_id == 'broken':
                raise RuntimeError('disk full')
            return finish(run_id, *args, **kwargs)
        with patch.object(dispatched, 'finish', side_effect=failing), redirect_stdout(io.StringIO()):
            self.dispatcher.recover()
        self.assertIsNone(store.get('broken')['outcome'])
        self.assertEqual(store.get('fine')['outcome'], 'failed')


class UpdateTests(LoopCase):
    """An automatic update waits for Dispatched sessions, whoever started them (T-cs37k)."""

    def _sleeper(self):
        proc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        return proc

    def _add(self, run_id, *, watcher, pid=None, pid_started=None):
        return store.add({'id': run_id, 'workspace': 'default', 'task': self.task, 'title': 't', 'project': 'shop',
                          'client': 'claude-code', 'role': 'work', 'session': dispatched.session_of(run_id),
                          'pid': pid, 'pid_started': pid_started, 'watcher': watcher,
                          'watcher_started': processes.started(watcher), 'started_at': time.time()})

    def test_an_update_waits_while_a_session_runs_or_starts_whoever_started_it(self):
        import contextlib
        from imprint import agent_activity, chat_replies, updates
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        for target, name, value in [(updates, 'running', False), (updates.job_queue, 'active_job', None),
                                    (updates, '_recording', False), (chat_replies, 'writing', False),
                                    (updates, '_echo_talking', False),
                                    (agent_activity, 'last_call_at', time.time() - 3600),
                                    (updates, 'user_idle_seconds', 3600)]:
            stack.enter_context(patch.object(target, name, return_value=value))
        gone = subprocess.Popen([sys.executable, '-c', 'pass'])
        gone.wait()
        # `imprint tasks dispatch run` in its own process, not the dashboard server's Dispatcher.
        starter, client, unrelated = self._sleeper(), self._sleeper(), self._sleeper()

        # Nothing under way: a run that ended, a start whose process went away, a pid another process got later.
        self._add('ended', watcher=starter.pid, pid=client.pid, pid_started=processes.started(client.pid))
        store.update('ended', ended_at=time.time(), outcome='review')
        self._add('abandoned', watcher=gone.pid)
        self._add('reused', watcher=gone.pid, pid=unrelated.pid, pid_started='an-earlier-process')
        self.assertEqual(dispatched.under_way(), [])
        self.assertEqual(updates.busy(), '')

        # Its client runs, and nothing in this server watches it.
        self._add('working', watcher=starter.pid, pid=client.pid, pid_started=processes.started(client.pid))
        self.assertFalse(loop.busy())
        self.assertEqual([run['id'] for run in dispatched.under_way()], ['working'])
        self.assertEqual(updates.busy(), 'a Dispatched session is running')
        store.update('working', ended_at=time.time(), outcome='review')

        # Being started: its claim waits for the paired devices before the client starts.
        self._add('starting', watcher=starter.pid)
        self.assertEqual([run['id'] for run in dispatched.under_way()], ['starting'])
        self.assertEqual(updates.busy(), 'a Dispatched session is running')
        store.update('starting', ended_at=time.time(), outcome='lost')
        self.assertEqual(updates.busy(), '')


if __name__ == '__main__':
    unittest.main()
