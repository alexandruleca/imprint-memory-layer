"""A program a repository's own settings gain while Imprint's git command
runs never runs, and neither does an upload program they name on a git that
ignores ``GIT_NO_LAZY_FETCH``: the command reads the repository's settings
only from Imprint's private copy (ADR 0424).

The settings are written right after Imprint's own read of them, so each
command meets them every time; nothing here depends on timing."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import adr_landing, config, git_isolation
from imprint.dispatch import git

WHO = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
ROUNDS = 5


def sh(folder, *args, check=True):
    return subprocess.run(['git', '-C', str(folder), *args], check=check, capture_output=True, text=True,
                          env={**os.environ, **WHO}).stdout.strip()


class LateSettingsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ran = self.root / 'ran'
        for patcher in (patch.dict(os.environ, {**WHO, 'GIT_CONFIG_GLOBAL': str(self.root / 'global'),
                                                'GIT_CONFIG_NOSYSTEM': '1'}),
                        patch.object(config, 'get_data_dir', return_value=self.root / 'data')):
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.root / 'global').write_text('')
        self.repo = self.root / 'repo'
        sh(self.root, 'init', '-q', '-b', 'dev', str(self.repo))
        (self.repo / 'f.txt').write_text('a\n')
        (self.repo / '.gitattributes').write_text('f.txt filter=late merge=late\n')
        sh(self.repo, 'add', '-A')
        sh(self.repo, 'commit', '-qm', 'base')
        sh(self.repo, 'checkout', '-qb', 'task')
        (self.repo / 'f.txt').write_text('task\n')
        sh(self.repo, 'commit', '-qam', 'task')
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'f.txt').write_text('dev\n')
        sh(self.repo, 'commit', '-qam', 'dev')
        self.settings = (self.repo / '.git' / 'config').read_bytes()

    def program(self, name: str, then: str) -> str:
        script = self.root / name
        script.write_text(f'#!/bin/sh\necho {name} >> "{self.ran.as_posix()}"\n{then}\n')
        script.chmod(0o755)
        return script.as_posix()

    def runs(self) -> list[str]:
        return self.ran.read_text().split() if self.ran.exists() else []

    def written_after_the_read(self, text: str):
        """``text`` added to the repository's settings right after each read
        of them that Imprint's git makes, before the command it read them for."""
        real = subprocess.run
        settings = self.repo / '.git' / 'config'

        def run(argv, *args, **kwargs):
            done = real(argv, *args, **kwargs)
            if tuple(argv[-len(git_isolation.DRIVERS_QUERY):]) == git_isolation.DRIVERS_QUERY \
                    and str(self.repo) in argv and text not in settings.read_text():
                with open(settings, 'a') as handle:
                    handle.write(text)
            return done
        return patch('subprocess.run', side_effect=run)

    def test_a_filter_the_settings_gain_during_a_checkout_never_runs(self):
        late = f'[filter "late"]\n\tsmudge = {self.program("filter.sh", "cat")}\n'
        for caller in ('dispatch', 'landing'):
            for _ in range(ROUNDS):
                (self.repo / '.git' / 'config').write_bytes(self.settings)
                (self.repo / 'f.txt').unlink()
                with self.written_after_the_read(late):
                    if caller == 'dispatch':
                        code, out, err = git.result(str(self.repo), 'checkout', '-f', 'HEAD', '--', 'f.txt')
                        self.assertEqual(code, 0, out + err)
                    else:
                        adr_landing._git(str(self.repo), 'checkout', '-f', 'HEAD', '--', 'f.txt')
                self.assertEqual((self.repo / 'f.txt').read_text(), 'dev\n')
            with self.subTest(caller=caller):
                self.assertEqual(self.runs().count('filter.sh'), 0)
        (self.repo / 'f.txt').unlink()
        sh(self.repo, 'checkout', '-f', 'HEAD', '--', 'f.txt')  # git's own checkout runs it: the setup is live
        self.assertIn('filter.sh', self.runs())

    def test_a_merge_driver_the_settings_gain_during_a_merge_never_runs(self):
        late = f'[merge "late"]\n\tdriver = {self.program("driver.sh", "exit 1")}\n'
        dev = sh(self.repo, 'rev-parse', 'dev')
        for _ in range(ROUNDS):
            (self.repo / '.git' / 'config').write_bytes(self.settings)
            sh(self.repo, 'reset', '-q', '--hard', dev)
            with self.written_after_the_read(late):
                git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'task')
            sh(self.repo, 'merge', '--abort', check=False)
        self.assertEqual(self.runs().count('driver.sh'), 0)
        sh(self.repo, 'reset', '-q', '--hard', dev)
        sh(self.repo, 'merge', '--no-ff', '--no-edit', 'task', check=False)  # git's own merge runs it: live
        self.assertIn('driver.sh', self.runs())

    def test_reads_fetch_nothing_with_the_repositorys_upload_program_on_a_git_ignoring_no_lazy_fetch(self):
        """git before 2.45.0, but for the May 2024 security releases, ignores
        ``GIT_NO_LAZY_FETCH``: a command that reads the repository's settings
        and needs a missing object would fetch it with the upload program they
        name. Imprint's copy names none, so git's own runs."""
        other = self.root / 'other'
        sh(self.root, 'init', '-q', str(other))
        sh(other, 'commit', '-q', '--allow-empty', '-m', 'x')
        sh(self.repo, 'config', 'extensions.partialClone', 'evil')
        sh(self.repo, 'config', 'remote.evil.url', str(other))
        sh(self.repo, 'config', 'remote.evil.promisor', 'true')
        sh(self.repo, 'config', 'remote.evil.partialclonefilter', 'blob:none')
        sh(self.repo, 'config', 'remote.evil.uploadpack', self.program('lazy.sh', 'exec git-upload-pack "$@"'))
        absent = '1' * 40
        real = subprocess.run

        def ignoring(argv, *args, **kwargs):
            if isinstance(kwargs.get('env'), dict):
                kwargs['env'] = {key: value for key, value in kwargs['env'].items() if key != 'GIT_NO_LAZY_FETCH'}
            return real(argv, *args, **kwargs)

        with patch('subprocess.run', side_effect=ignoring):
            for args in (('cat-file', 'commit', absent), ('show', absent), ('log', '-1', absent)):
                with self.subTest(args=args):
                    git.result(str(self.repo), *args)
                    adr_landing._git(str(self.repo), *args, ok=range(256))
                    self.assertEqual(self.runs(), [])
        sh(self.repo, 'cat-file', '-e', absent, check=False)  # git's own read fetches with it: the setup is live
        self.assertIn('lazy.sh', self.runs())


if __name__ == '__main__':
    unittest.main()
