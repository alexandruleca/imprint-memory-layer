"""The keeper a session's client runs under ends what the client leaves
running, however it was started, and nothing else (ADR 0501)."""

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint.dispatch import keeper, wsl

from test_dispatch_run import end, gone

# As Cursor CLI's sandbox does: out of its client's process group and session, with no parent left that the
# client started, its environment hidden from /proc. Writes its pid to argv[1]; argv[2] "stubborn" ignores SIGTERM.
HIDDEN = '''
import ctypes, os, signal, sys, time
if os.fork():
    os.wait(); sys.exit(0)
os.setsid()
if os.fork():
    os._exit(0)
ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)
if sys.argv[2:] == ['stubborn']:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(sys.argv[1] + '.part', 'w').write(str(os.getpid())); os.rename(sys.argv[1] + '.part', sys.argv[1])
time.sleep(600)
'''


@unittest.skipUnless(sys.platform.startswith('linux'), 'only Linux gives a process the orphans below it')
class KeeperTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.hidden = self.folder / 'hidden.py'
        self.hidden.write_text(HIDDEN, encoding='utf-8')

    def client(self, name: str, then: str, *, first: str = '', kind: str = '', env: dict | None = None,
               **options) -> tuple[subprocess.Popen, int]:
        """A client that does ``first``, starts a hidden child and then does ``then``; with the child's pid."""
        record = self.folder / f'{name}.child'
        script = (f'import os, signal, subprocess, sys, time\n{first}\n'
                  f'subprocess.run([sys.executable, {str(self.hidden)!r}, {str(record)!r}, *{kind.split()!r}], '
                  f'env={{**os.environ, **{env or {}!r}}})\n'
                  f'while not os.path.exists({str(record)!r}): time.sleep(.01)\n{then}\n')
        proc = subprocess.Popen(keeper.command([sys.executable, '-c', script]), start_new_session=True, **options)
        self.addCleanup(lambda: (os.killpg(proc.pid, signal.SIGKILL) if proc.poll() is None else None, proc.wait()))
        deadline = time.monotonic() + 30
        while not record.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        child = int(record.read_text())
        self.addCleanup(end, child)
        return proc, child

    def test_a_child_neither_the_group_nor_the_environment_shows_ends_with_its_client_alone(self):
        other, others_child = self.client('other', 'time.sleep(600)')
        proc, child = self.client('mine', 'sys.exit(7)')
        self.assertNotEqual(os.getpgid(child), proc.pid)
        with self.assertRaises(PermissionError):
            Path(f'/proc/{child}/environ').read_bytes()
        self.assertEqual(proc.wait(timeout=20), 7)   # as the client ended
        self.assertTrue(gone(child))
        self.assertFalse(gone(others_child))         # another session's
        self.assertIsNone(other.poll())

    def test_a_stop_ends_a_client_and_a_child_that_ignore_it(self):
        proc, child = self.client('deaf', 'time.sleep(600)', first='signal.signal(signal.SIGTERM, signal.SIG_IGN)',
                                  kind='stubborn')
        os.killpg(proc.pid, signal.SIGTERM)
        self.assertEqual(proc.wait(timeout=20), -signal.SIGKILL)
        self.assertTrue(gone(child))

    def test_a_stubborn_child_ends_after_its_client_did(self):
        proc, child = self.client('left', 'sys.exit(0)', kind='stubborn')
        self.assertEqual(proc.wait(timeout=20), 0)
        self.assertTrue(gone(child))

    def test_a_client_ends_with_a_keeper_that_is_killed(self):
        record = self.folder / 'client'
        proc = subprocess.Popen(keeper.command([
            sys.executable, '-c', f'import os, time; open({str(record)!r} + ".part", "w").write(str(os.getpid())); '
                                  f'os.rename({str(record)!r} + ".part", {str(record)!r}); time.sleep(600)']))
        self.addCleanup(lambda: (proc.kill(), proc.wait()))
        deadline = time.monotonic() + 30
        while not record.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        client = int(record.read_text())
        self.addCleanup(end, client)
        self.assertNotEqual(client, proc.pid)
        proc.kill()   # nobody watches the client any more, and its run counts as over
        proc.wait()
        while not gone(client) and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(gone(client))

    def test_what_istaryo_starts_to_outlive_the_session_is_left_alone(self):
        visible = self.hidden.read_text(encoding='utf-8').replace('ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)', '')
        self.hidden.write_text(visible, encoding='utf-8')
        proc, child = self.client('learner', 'sys.exit(0)', env={keeper.OUTLIVES: '1'})
        began = time.monotonic()
        self.assertEqual(proc.wait(timeout=20), 0)
        self.assertLess(time.monotonic() - began, keeper.SETTLE + keeper.GRACE)   # nor waited for
        self.assertFalse(gone(child))

    def test_a_client_starts_as_it_would_without_a_keeper(self):
        show = ('import os, signal, sys; print(sorted(os.environ.items()), signal.pthread_sigmask(signal.SIG_BLOCK, ()), '
                'open("/proc/self/status").read().split("SigIgn:")[1].split()[0], sys.stdin.read())')
        argv, told = ['/usr/bin/env', 'A=1', sys.executable, '-c', show], []
        for command in (argv, keeper.command(argv)):
            told.append(subprocess.run(command, input='the prompt', capture_output=True, text=True, env={'B': 'two words'},
                                       timeout=30))
        self.assertEqual(told[0].stdout, told[1].stdout)
        self.assertIn('the prompt', told[1].stdout)

    def test_the_clients_output_ends_with_it(self):
        proc, _ = self.client('talker', 'print("bye", flush=True)', stdout=subprocess.PIPE)
        # The child holds the pipe too, as before: what matters is that the keeper does not.
        self.assertNotIn(os.readlink(f'/proc/self/fd/{proc.stdout.fileno()}'),
                         [os.readlink(f'/proc/{proc.pid}/fd/{n}') for n in (0, 1, 2)])
        self.assertEqual(proc.stdout.read(), b'bye\n')
        proc.stdout.close()

    def test_a_program_that_is_not_there_is_refused_as_starting_it_would_be(self):
        with self.assertRaises(FileNotFoundError):
            keeper.command([str(self.folder / 'claude')])
        with self.assertRaises(FileNotFoundError):
            keeper.command(['no-such-client'])
        with self.assertRaises(PermissionError):
            keeper.command([str(self.hidden)])
        done = subprocess.run(keeper.command(['sh', '-c', 'echo found on PATH']), capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout, 'found on PATH\n')

    def test_inside_a_distribution_its_own_python_runs_the_keeper(self):
        argv = wsl.launch('Ubuntu', '/', [sys.executable, '-c', 'import os; print(os.getppid(), os.getpgrp()); raise SystemExit(5)'],
                          f'keeper-test-{os.getpid()}', {'TMPDIR': str(self.folder)})
        inside = argv[argv.index('--exec') + 1:]
        record = Path(wsl.pid_file(f'keeper-test-{os.getpid()}'))
        self.addCleanup(record.unlink, missing_ok=True)
        for path, kept in ((os.environ['PATH'], True), (str(self.folder), False)):
            with self.subTest(python=kept):
                for tool in ('sh', 'env', 'setsid'):   # a PATH without a Python still has these
                    (self.folder / tool).unlink(missing_ok=True)
                    (self.folder / tool).symlink_to(f'/usr/bin/{tool}')
                done = subprocess.run(['/usr/bin/setsid', *inside[1:]], capture_output=True, text=True, timeout=30,
                                      env={**os.environ, 'PATH': path})
                self.assertEqual((done.returncode, done.stderr), (5, ''))
                parent, group = done.stdout.split()
                self.assertEqual(group, record.read_text().strip())   # the group a stop signals
                self.assertEqual(parent == group, kept)               # whose leader is the keeper

    def test_on_other_systems_a_client_starts_by_itself(self):
        with patch.object(keeper.sys, 'platform', 'darwin'):
            self.assertEqual(keeper.command(['/nowhere/claude', '-p']), ['/nowhere/claude', '-p'])


if __name__ == '__main__':
    unittest.main()
