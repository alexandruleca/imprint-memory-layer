"""Each Dispatched run's own temp folder (ADR 0324), and the free-space gate (ADR 0325).

On 2026-12-02 WSL's /tmp, a 16 GB tmpfs, filled with build copies and caches
Dispatched sessions left behind until Playwright failed with ENOSPC. A run
now gets TMPDIR, TMP and TEMP pointing at a folder of its own on disk, which
goes when the run ends however it ends; Upkeep removes what a crash left;
and the Dispatcher starts nothing while the temp disk is nearly full.
"""

import io
import os
import stat
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from imprint import cli_tasks, processes, tasks, upkeep
from imprint.dispatch import dispatched, guards, loop, run_temp, runners, status, store

from test_dispatch_run import DispatchCase, child_of, end, gone

GiB = 1024 ** 3


def _until(check, timeout: float = 30) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


class TempFolderTests(DispatchCase):
    def temp_of(self, run_id: str) -> Path:
        return self.home / '.imprint' / 'tmp' / run_id

    def test_a_run_gets_its_own_temp_folder_on_disk_and_it_goes_when_the_run_ends(self):
        run = dispatched.run(self.task)

        self.assertEqual(run['outcome'], 'review', run)
        seen = self.recorded()
        folder = str(self.temp_of(run['id']))
        self.assertEqual(seen['temp'], {'TMPDIR': folder, 'TMP': folder, 'TEMP': folder})
        self.assertTrue(seen['temp_writable'])
        # Claude Code gets it as one of its working folders, and the prompt names it.
        self.assertEqual(seen['argv'][seen['argv'].index('--add-dir') + 1], folder)
        self.assertIn(f'- Your temp folder: {folder}, your $TMPDIR: build throwaway copies there', seen['prompt'])
        # Gone with the run, read-only module cache and all.
        self.assertFalse(os.path.lexists(folder))

    def test_the_folder_is_private_to_the_person_while_the_run_works(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            self.addCleanup(lambda: session.running() and session.stop('was stopped because the test ended'))
            folder = self.temp_of(run['id'])
            self.assertTrue(_until(self.record.exists))
            self.assertTrue(folder.is_dir())
            if sys.platform != 'win32':
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
            session.stop('was stopped by the test')
            session.step()

    def test_the_folder_goes_when_the_person_stops_the_run_and_what_it_started(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'spawn-and-hang'}):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            child = child_of(self.record)
            self.assertIsNotNone(child, 'the fake client never started its child')
            self.addCleanup(end, child)
            folder = self.temp_of(run['id'])
            self.assertTrue((folder / 'build').is_dir())  # what the session put there
            dispatched.request_stop(run['id'])
            self.assertTrue(_until(lambda: session.step() is not None))

        self.assertEqual(store.get(run['id'])['outcome'], 'stopped')
        self.assertTrue(_until(lambda: gone(child)))
        self.assertFalse(os.path.lexists(folder))

    def test_the_folder_goes_when_the_run_fails(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'fail'}):
            run = dispatched.run(self.task)

        self.assertEqual(run['outcome'], 'failed')
        self.assertTrue(self.recorded()['temp_writable'])
        self.assertFalse(os.path.lexists(self.temp_of(run['id'])))

    def test_the_folder_goes_when_the_run_passes_its_time_limit(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            run = dispatched.run(self.task, minutes=0.05)

        self.assertIn('limit', run['detail'])
        self.assertFalse(os.path.lexists(self.temp_of(run['id'])))

    def test_the_folder_goes_when_the_start_fails_after_it_was_made(self):
        with patch.object(runners.ClaudeCode, 'prepare', side_effect=OSError('no room for its settings')), \
                self.assertRaises(dispatched.StartFailed):
            dispatched.start(self.task)

        run = store.recent(1)[0]
        self.assertEqual(run['outcome'], 'failed')
        self.assertFalse(os.path.lexists(self.temp_of(run['id'])))

    def test_a_run_that_ended_while_nobody_watched_loses_its_folder_when_it_is_recorded(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            run, proc = dispatched.start(self.task)
            self.assertTrue(_until(self.record.exists))
            dispatched.kill(proc.pid, proc)  # the client went, and so did whatever watched it
        folder = self.temp_of(run['id'])
        self.assertTrue(folder.is_dir())

        dispatcher = loop.Dispatcher(interval=0, poll=0.05)
        dispatcher.recover()

        self.assertIsNotNone(store.get(run['id'])['ended_at'])
        self.assertFalse(os.path.lexists(folder))

    def test_codex_names_the_folder_beside_the_git_folder_it_may_write(self):
        context = {'session_id': 's', 'cwd': '/wt', 'git_dir': '/repo/.git', 'last_message': '/d/r.last',
                   'tmp_dir': '/home/me/.imprint/tmp/0123456789ab'}
        argv = runners.CODEX.argv('codex', context)
        self.assertIn('sandbox_workspace_write.writable_roots=["/repo/.git", "/home/me/.imprint/tmp/0123456789ab"]', argv)
        runners.check(argv)


class RemovalTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(os.environ, {'HOME': str(self.home), 'USERPROFILE': str(self.home)})
        env.start()
        self.addCleanup(env.stop)

    def test_read_only_folders_go_and_a_link_out_is_removed_not_followed(self):
        outside = self.home / 'keep'
        outside.mkdir()
        (outside / 'mine.txt').write_text('keep me')
        folder = Path(run_temp.make('0123456789ab'))
        self.assertEqual(folder, self.home / '.imprint' / 'tmp' / '0123456789ab')
        cache = folder / 'pkg' / 'mod@v1'
        cache.mkdir(parents=True)
        (cache / 'go.mod').write_text('module m')
        (cache / 'go.mod').chmod(0o444)
        cache.chmod(0o555)
        try:
            (folder / 'link').symlink_to(outside, target_is_directory=True)
        except OSError:
            pass  # Windows without the right to make links
        before = stat.S_IMODE(outside.stat().st_mode)

        self.assertTrue(run_temp.remove('0123456789ab'))

        self.assertFalse(os.path.lexists(folder))
        self.assertEqual((outside / 'mine.txt').read_text(), 'keep me')
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), before)

    @unittest.skipIf(sys.platform == 'win32' or os.geteuid() == 0, 'POSIX permissions, as a person not root')
    def test_folders_it_cannot_read_or_enter_go_too(self):
        folder = Path(run_temp.make('0123456789ac'))
        for mode in (0o000, 0o100, 0o300):
            locked = folder / f'locked{mode:o}' / 'inner'
            locked.mkdir(parents=True)
            (locked / 'f').write_text('x')
            locked.parent.chmod(mode)
        self.assertTrue(run_temp.remove('0123456789ac'))
        self.assertFalse(os.path.lexists(folder))

    def test_only_a_run_id_names_a_folder_it_makes_or_removes(self):
        with self.assertRaises(ValueError):
            run_temp.make('../escape')
        (self.home / '.imprint' / 'tmp').mkdir(parents=True)
        self.assertFalse(run_temp.remove('..'))
        self.assertTrue((self.home / '.imprint' / 'tmp').is_dir())


class UpkeepTests(DispatchCase):
    """Upkeep removes the temp folders of runs this device recorded that are no longer under way."""

    def folder(self, name: str) -> Path:
        folder = self.home / '.imprint' / 'tmp' / name
        (folder / 'build').mkdir(parents=True)
        return folder

    def add(self, run_id: str, **fields) -> None:
        store.add({'id': run_id, 'workspace': 'default', 'task': self.task, 'title': 't', 'project': 'shop',
                   'client': 'claude-code', 'role': 'work', 'started_at': time.time() - 60, **fields})

    def test_it_removes_only_ended_runs_folders(self):
        self.add('aaaaaaaaaaa1', ended_at=time.time(), outcome='failed', pid=4242)
        ended = self.folder('aaaaaaaaaaa1')
        # Its client is gone, and nothing watches it: a crash kept its end from being recorded.
        self.add('aaaaaaaaaaa2', pid=2 ** 22 + 1, pid_started='gone')
        crashed = self.folder('aaaaaaaaaaa2')
        # Still being started by this process: no client yet, but under way.
        me = os.getpid()
        self.add('aaaaaaaaaaa3', watcher=me, watcher_started=processes.started(me))
        starting = self.folder('aaaaaaaaaaa3')
        # Working: its client runs.
        self.add('aaaaaaaaaaa4', pid=me, pid_started=processes.started(me))
        working = self.folder('aaaaaaaaaaa4')
        unknown = self.folder('bbbbbbbbbbbb')  # another Imprint data folder's run, perhaps
        other = self.folder('not-a-run')
        step = next(s for s in upkeep.STEPS if s.name == 'run-temp')
        self.assertTrue(step.device and not step.vectors)

        self.assertTrue(step.due('default', {}))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertTrue(step.run('default', {}, upkeep.Pass(dry_run=True)))
        self.assertIn('would remove the temp folder of ended run aaaaaaaaaaa1', out.getvalue())
        self.assertTrue(ended.exists())
        with redirect_stdout(io.StringIO()):
            self.assertTrue(step.run('default', {}, upkeep.Pass()))

        self.assertFalse(ended.exists())
        self.assertFalse(crashed.exists())
        for kept in (starting, working, unknown, other):
            self.assertTrue(kept.exists(), kept.name)
        self.assertFalse(step.due('default', {}))

    def test_a_folder_that_cannot_go_waits_before_it_is_due_again(self):
        self.add('aaaaaaaaaaa5', ended_at=time.time(), outcome='failed', pid=4242)
        self.folder('aaaaaaaaaaa5')
        step = next(s for s in upkeep.STEPS if s.name == 'run-temp')
        entry = {}
        with patch.object(run_temp, 'remove', return_value=False) as removing, redirect_stdout(io.StringIO()) as out:
            self.assertTrue(step.run('default', entry, upkeep.Pass()))
        self.assertEqual(removing.call_count, 1)
        self.assertIn('tried again in 6 hours', out.getvalue())
        self.assertFalse(step.due('default', entry))  # not again on the next poll
        entry['failed']['aaaaaaaaaaa5'] -= upkeep.TEMP_RETRY_SECONDS
        self.assertTrue(step.due('default', entry))


class FreeSpaceTests(DispatchCase):
    def setUp(self):
        super().setUp()
        gate = patch.dict(os.environ, {'IMPRINT_DISPATCH_MIN_FREE_PERCENT': '10'})
        gate.start()
        self.addCleanup(gate.stop)

    def short(self, free=int(0.25 * GiB), total=16 * GiB, folder='/tmp'):
        return patch.object(run_temp, '_here', return_value=[(str(self.home), 600 * GiB, 1000 * GiB),
                                                            (folder, free, total)])

    def test_under_ten_percent_free_holds_every_start_and_says_why(self):
        status.set_roles('default', {'work'})
        dispatcher = loop.Dispatcher(interval=0, poll=0.05)
        self.addCleanup(dispatcher.stop, 'was stopped because the test ended')
        with self.short():
            held = guards.held()
            self.assertEqual(held, 'the temp disk is nearly full: /tmp has 256.0 MB free of 16.0 GB, under 10% '
                                   '(dispatch.min_free_percent); free space there')
            self.assertIsNone(dispatcher.dispatch())
            self.assertEqual(store.recent(5), [])  # no run, not even a refused one
            self.assertEqual(status.status('default', projects=False)['held'], held)
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                self.assertEqual(cli_tasks.main(['dispatch', 'run', self.task]), 1)
            self.assertIn('Not started: the temp disk is nearly full', err.getvalue())
            self.assertEqual(store.recent(5), [])
        self.assertEqual(tasks.get(self.task)['status'], 'ready')

    def test_the_answer_stands_for_a_minute_and_the_next_pass_starts_once_space_is_free(self):
        status.set_roles('default', {'work'})
        dispatcher = loop.Dispatcher(interval=0, poll=0.05)
        self.addCleanup(dispatcher.stop, 'was stopped because the test ended')
        with self.short() as asked:
            self.assertIsNotNone(guards.held())
            self.assertIsNotNone(guards.held())
            self.assertEqual(asked.call_count, 1)
        with self.short(free=8 * GiB):
            self.assertIsNotNone(guards.held())  # the last answer still stands
            run_temp.reset()
            self.assertIsNone(guards.held())
            self.assertIsNotNone(dispatcher.dispatch())
        self.assertTrue(_until(lambda: (dispatcher.watch(), not dispatcher.sessions)[1]))

    def test_an_out_of_bounds_setting_reads_as_the_default(self):
        from imprint import config_schema
        config_schema._reported.clear()
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_MIN_FREE_PERCENT': '60'}), self.short(), \
                self.assertLogs('imprint.config', 'WARNING') as logs:
            self.assertIn('under 10%', guards.held())
        self.assertIn("ignoring IMPRINT_DISPATCH_MIN_FREE_PERCENT='60'", logs.output[0])

    def test_zero_never_holds(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_MIN_FREE_PERCENT': '0'}), self.short(free=0) as asked:
            self.assertIsNone(guards.held())
        asked.assert_not_called()

    def test_a_full_tmp_inside_a_wsl_distribution_holds_too(self):
        df = ('Filesystem     1024-blocks      Used Available Capacity Mounted on\n'
              '/dev/sdc        1055762868 278921420 723311992      28% /\n'
              'tmpfs             16777216  16521216    256000      99% /tmp\n')
        with self.short(free=8 * GiB), \
                patch.object(run_temp, 'places', return_value=[None, 'Ubuntu-26.04']), \
                patch('imprint.dispatch.wsl.home', return_value='/home/me'), \
                patch('imprint.dispatch.wsl.call', return_value=(0, df, '')) as asked:
            held = guards.held()

        self.assertEqual(asked.call_args.args[:2], ('Ubuntu-26.04', ['df', '-P', '-k', '/home/me', '/tmp']))
        self.assertEqual(held, 'the temp disk is nearly full: /tmp in Ubuntu-26.04 has 250.0 MB free of 16.0 GB, '
                               'under 10% (dispatch.min_free_percent); free space there')

    def test_a_place_that_cannot_be_asked_holds_nothing(self):
        with self.short(free=8 * GiB), \
                patch.object(run_temp, 'places', return_value=[None, 'Ubuntu-26.04']), \
                patch('imprint.dispatch.wsl.home', return_value='/home/me'), \
                patch('imprint.dispatch.wsl.call', side_effect=RuntimeError('wsl.exe could not run')):
            self.assertIsNone(guards.held())

    def test_this_systems_temp_filesystems_are_measured(self):
        found = run_temp._here()
        self.assertTrue(found)
        for folder, free, total in found:
            self.assertTrue(os.path.isdir(folder), folder)
            self.assertGreater(total, 0)
            self.assertLessEqual(free, total)


if __name__ == '__main__':
    unittest.main()
