"""The queue judges a holder by the lock, not by the PID its metadata names,
and its dispatcher outlives a failed pass."""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import queue, queue_lock


class QueueCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(Path(temp.name) / 'data'),
                                      'IMPRINT_UPKEEP_BACKGROUND': 'false'})
        env.start()
        self.addCleanup(env.stop)
        queue._init_db()
        # A live process unrelated to the queue, standing for one that took a
        # crashed job's PID after a reboot or a PID wrap.
        self.unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        self.addCleanup(self.unrelated.wait)
        self.addCleanup(self.unrelated.kill)

    def running(self, command: str, pid: int) -> str:
        with queue._db_lock, queue._connect() as conn:
            job = queue._insert_job(conn, command, {'path': '/x'})
            conn.execute("UPDATE jobs SET status='running', pid=?, pgid=?, started_at=? WHERE id=?",
                         (pid, pid, time.time() - 3600, job))
        return job

    def waiting(self) -> str:
        with queue._db_lock, queue._connect() as conn:
            return queue._insert_job(conn, 'refresh', {'path': '/y'})

    def left_behind(self, pid: int, job: str = 'crashed') -> None:
        """The holder metadata a killed job leaves in the lock file."""
        queue_lock.lock_path().parent.mkdir(parents=True, exist_ok=True)
        queue_lock.lock_path().write_text(json.dumps({'pid': pid, 'job_id': job, 'command': 'ingest',
                                                      'started_at': time.time() - 3600}))


class StaleHolderTests(QueueCase):
    def test_a_crashed_job_whose_pid_was_reused_no_longer_blocks_the_queue(self):
        crashed = self.running('ingest', self.unrelated.pid)
        waiting = self.waiting()
        self.left_behind(self.unrelated.pid, crashed)
        queue.recover_on_startup()
        self.assertEqual(queue.get_job(crashed)['status'], 'failed')
        self.assertIsNone(queue_lock.read_holder())
        self.assertEqual(queue._next_queued()['id'], waiting)

    def test_every_queued_job_that_takes_the_lock_is_judged_by_it(self):
        # Python lock takers found in the source. The in-process ones (an MCP
        # purge, a move, a project decision, a bundle import, a restore, recovery's own
        # probe) are never queue rows; every other name is a queue job whose
        # PID may be reused.
        import re
        in_process = {'purge', 'project-associations', 'sync-import', 'restore-notes', 'recover'}
        root = Path(queue.__file__).parent
        names = set()
        for path in root.rglob('*.py'):
            text = path.read_text(encoding='utf-8')
            constant = re.search(r"^COMMAND\s*=\s*['\"]([a-z-]+)['\"]", text, re.M)
            for argument in re.findall(r"queue_lock\.acquire\(\s*([^,)]+)", text):
                if argument == 'COMMAND' and constant:
                    names.add(constant.group(1))
                elif literal := re.fullmatch(r"['\"]([a-z-]+)['\"]", argument.strip()):
                    names.add(literal.group(1))
        self.assertIn('transcribe-recording', names)
        self.assertEqual(names - in_process - queue.LOCKED_COMMANDS, set())

    def test_a_crashed_python_worker_no_longer_blocks_the_queue(self):
        for command in ('transcribe-recording', 'browser-capture', 'apply-placements', 'reindex-embeddings'):
            with self.subTest(command=command):
                crashed = self.running(command, self.unrelated.pid)
                queue.recover_on_startup()
                self.assertEqual(queue.get_job(crashed)['status'], 'failed')

    def test_a_job_that_holds_the_lock_keeps_running(self):
        fd = queue_lock.acquire('ingest', 'live', block=False)
        self.addCleanup(queue_lock.release, fd)
        live = self.running('ingest', os.getpid())
        self.waiting()
        queue.recover_on_startup()
        self.assertEqual(queue.get_job(live)['status'], 'running')
        self.assertEqual(queue_lock.read_holder()['job_id'], 'live')
        self.assertTrue(queue_lock.held())
        self.assertFalse(queue_lock.clear_stale())

    def test_a_live_job_of_a_command_that_never_takes_the_lock_keeps_running(self):
        # migrate, wipe, workspace, settings and export run without the lock:
        # a dashboard restart must not fail them and start the next job beside them.
        live = self.running('migrate', self.unrelated.pid)
        self.waiting()
        queue.recover_on_startup()
        self.assertEqual(queue.get_job(live)['status'], 'running')
        self.assertIsNone(queue._next_queued())

    def test_stale_metadata_found_while_the_server_runs_is_cleared(self):
        waiting = self.waiting()
        self.left_behind(self.unrelated.pid)
        self.assertIsNotNone(queue_lock.read_holder())  # its PID is alive
        self.assertEqual(queue._next_queued()['id'], waiting)
        self.assertIsNone(queue_lock.read_holder())

    def test_a_terminal_job_that_holds_the_lock_still_waits_the_queue(self):
        fd = queue_lock.acquire('ingest', 'terminal', block=False)
        self.addCleanup(queue_lock.release, fd)
        self.waiting()
        self.assertIsNone(queue._next_queued())
        self.assertEqual(queue_lock.read_holder()['job_id'], 'terminal')


class DispatcherResilienceTests(QueueCase):
    def test_a_job_submitted_after_the_dispatchers_loop_closed_stays_queued(self):
        loop = asyncio.new_event_loop()
        loop.close()
        with patch.object(queue, '_dispatcher_loop', loop), \
                patch.object(queue, '_dispatcher_wake', asyncio.Event()):
            job = queue.submit('refresh', {'path': '/z'}, first_root=True)['job_id']
        self.assertEqual(queue.get_job(job)['status'], 'queued')

    def test_a_failed_pass_is_retried_and_the_loop_goes_on(self):
        calls = []

        def flaky():
            calls.append(time.monotonic())
            if len(calls) == 1:
                raise queue.sqlite3.OperationalError('database is locked')
            return None

        async def run():
            loop_task = asyncio.create_task(queue.dispatcher_loop())
            deadline = time.monotonic() + 5
            while len(calls) < 2 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            loop_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await loop_task

        with patch.object(queue, '_next_queued', side_effect=flaky), \
                patch.object(queue, '_run_background_if_due', return_value=False), \
                patch.object(queue, 'DISPATCH_RETRY_SECONDS', 0.05), \
                patch('sys.stderr'):
            asyncio.run(run())
        self.assertGreaterEqual(len(calls), 2)


if __name__ == '__main__':
    unittest.main()
