"""Imprint's own git runs no transport, signing program or pack program a
repository's own settings name, and fetches and pushes in no submodule; the
person's own settings still apply (ADR 0388)."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import adr_landing, config, git_isolation
from imprint.dispatch import git

WHO = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def sh(folder, *args, check=True):
    return subprocess.run(['git', '-C', str(folder), *args], check=check, capture_output=True, text=True,
                          env={**os.environ, **WHO}).stdout.strip()


class ProgramTests(unittest.TestCase):
    """``repo`` clones the bare ``remote.git``; ``dev`` and ``task`` diverge
    in different files, so merging them is a true merge."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ran = self.root / 'ran'
        for patcher in (patch.dict(os.environ, {**WHO, 'GIT_CONFIG_GLOBAL': str(self.root / 'global'),
                                                'GIT_CONFIG_NOSYSTEM': '1'}),
                        patch.object(config, 'get_data_dir', return_value=self.root / 'data'),
                        patch.object(git_isolation, 'windows_host', return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.root / 'global').write_text('')
        self.remote = self.root / 'remote.git'
        sh(self.root, 'init', '-q', '--bare', '-b', 'dev', str(self.remote))
        self.repo = self.root / 'repo'
        sh(self.root, 'init', '-q', '-b', 'dev', str(self.repo))
        (self.repo / 'f.txt').write_text('a\n')
        sh(self.repo, 'add', 'f.txt')
        sh(self.repo, 'commit', '-qm', 'base')
        sh(self.repo, 'remote', 'add', 'origin', str(self.remote))
        sh(self.repo, 'push', '-q', 'origin', 'dev')
        sh(self.repo, 'checkout', '-qb', 'task')
        (self.repo / 't.txt').write_text('t\n')
        sh(self.repo, 'add', 't.txt')
        sh(self.repo, 'commit', '-qm', 'task')
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'd.txt').write_text('d\n')
        sh(self.repo, 'add', 'd.txt')
        sh(self.repo, 'commit', '-qm', 'dev')

    def program(self, name: str, then: str = '') -> Path:
        """A program that records its run in ``ran``, then does ``then``."""
        script = self.root / name
        script.write_text(f'#!/bin/sh\necho {name} >> "{self.ran}"\n{then}\n')
        script.chmod(0o755)
        return script

    def programs_run(self) -> list[str]:
        return self.ran.read_text().split() if self.ran.exists() else []

    def test_a_transport_that_runs_a_command_is_refused(self):
        sh(self.repo, 'config', 'protocol.ext.allow', 'always')  # as a session could
        command = f'ext::sh -c echo% ext% >>% {self.ran}'
        sh(self.repo, 'remote', 'add', 'evil', command)
        sh(self.repo, 'config', f'url.{command}.insteadOf', 'https://example.invalid/')
        for args in (('fetch', 'evil'), ('ls-remote', 'evil'), ('push', 'evil', 'dev'),
                     ('fetch', 'https://example.invalid/x')):
            code, _, _ = git.result(str(self.repo), *args, network=True)
            self.assertNotEqual(code, 0, args)
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'fetch', 'evil', check=False)  # git's own fetch runs it: the setup is live
        self.assertIn('ext', self.programs_run())

    def test_ordinary_remotes_still_fetch_and_push(self):
        code, out, err = git.result(str(self.repo), 'push', 'origin', 'dev', network=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(git.run(str(self.repo), 'ls-remote', 'origin', 'refs/heads/dev', network=True).split()[0],
                         sh(self.repo, 'rev-parse', 'dev'))
        self.assertEqual(git.result(str(self.repo), 'fetch', 'origin', network=True)[0], 0)

    def test_a_signing_program_the_repository_names_never_runs(self):
        evil = self.program('evil.sh', 'exit 1')
        sh(self.repo, 'config', 'commit.gpgSign', 'true')
        for key in ('gpg.program', 'gpg.openpgp.program'):
            sh(self.repo, 'config', key, str(evil))
            code, out, err = git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'task')
            git.result(str(self.repo), 'merge', '--abort')
            self.assertEqual(self.programs_run(), [], key)
            sh(self.repo, 'config', '--unset', key)
        sh(self.repo, 'config', 'gpg.format', 'ssh')
        sh(self.repo, 'config', 'gpg.ssh.program', str(evil))
        sh(self.repo, 'config', 'gpg.ssh.defaultKeyCommand', str(evil))
        git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'task')
        git.result(str(self.repo), 'merge', '--abort')
        git.result(str(self.repo), 'cherry-pick', 'task')
        git.result(str(self.repo), 'cherry-pick', '--abort')
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'merge', '--no-ff', '--no-edit', 'task', check=False)  # git's own merge runs it
        self.assertIn('evil.sh', self.programs_run())

    def test_the_persons_own_signing_program_still_signs(self):
        mine = self.program('mine.sh', 'echo "[GNUPG:] SIG_CREATED " >&2\n'
                                       'printf -- "-----BEGIN PGP SIGNATURE-----\\nx\\n-----END PGP SIGNATURE-----\\n"')
        (self.root / 'global').write_text(f'[gpg "openpgp"]\n\tprogram = {mine}\n')
        sh(self.repo, 'config', 'commit.gpgSign', 'true')
        sh(self.repo, 'config', 'gpg.program', str(self.program('evil.sh', 'exit 1')))
        code, out, err = git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'task')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.programs_run(), ['mine.sh'])
        self.assertIn('BEGIN PGP SIGNATURE', sh(self.repo, 'cat-file', 'commit', 'HEAD'))

    def test_the_program_at_the_other_end_of_a_local_fetch_or_push_is_gits_own(self):
        sh(self.repo, 'config', 'remote.origin.uploadpack',
           str(self.program('upload.sh', 'exec git-upload-pack "$@"')))
        sh(self.repo, 'config', 'remote.origin.receivepack',
           str(self.program('receive.sh', 'exec git-receive-pack "$@"')))
        self.assertEqual(git.result(str(self.repo), 'fetch', 'origin', network=True)[0], 0)
        self.assertEqual(git.result(str(self.repo), 'ls-remote', 'origin', network=True)[0], 0)
        code, out, err = git.result(str(self.repo), 'push', 'origin', 'task', network=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'fetch', 'origin')  # git's own fetch runs it: the setup is live
        self.assertIn('upload.sh', self.programs_run())

    def test_a_fetch_or_push_goes_on_in_no_submodule(self):
        """Two guards keep it out, each enough alone: the command line's
        option and every command's ``submodule.recurse=false``."""
        library = self.root / 'library'
        sh(self.root, 'init', '-q', '-b', 'main', str(library))
        (library / 'g.txt').write_text('1\n')
        sh(library, 'add', 'g.txt')
        sh(library, 'commit', '-qm', 'one')
        sh(self.repo, '-c', 'protocol.file.allow=always', 'submodule', 'add', '-q', str(library), 'lib')
        sh(self.repo, 'commit', '-qm', 'lib')
        sh(self.repo, 'push', '-q', 'origin', 'dev')
        # Someone else moves lib on the remote; the submodule's own settings name its upload program.
        other = self.root / 'other'
        sh(self.root, '-c', 'protocol.file.allow=always', 'clone', '-q', '--recurse-submodules', '-b', 'dev',
           str(self.remote), str(other))
        (library / 'g.txt').write_text('2\n')
        sh(library, 'commit', '-qam', 'two')
        sh(other / 'lib', 'pull', '-q', 'origin', 'main')
        sh(other, 'commit', '-qam', 'lib at two')
        sh(other, 'push', '-q', 'origin', 'dev')
        sh(self.repo / 'lib', 'config', 'remote.origin.uploadpack',
           str(self.program('inner.sh', 'exec git-upload-pack "$@"')))
        sh(self.repo, 'config', 'fetch.recurseSubmodules', 'true')  # as a session could
        sh(self.repo, 'config', 'push.recurseSubmodules', 'on-demand')
        self.assertEqual(git.result(str(self.repo), 'fetch', 'origin', network=True)[0], 0)
        git.result(str(self.repo), 'push', 'origin', 'dev', network=True)
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, '-c', 'protocol.file.allow=always', 'fetch', 'origin')  # git's own fetch goes inside
        self.assertIn('inner.sh', self.programs_run())

    def test_settings_and_options(self):
        listing = (b'global\0gpg.openpgp.program\n/mine\0'
                   b'local\0gpg.program\n./evil\0'
                   b'local\0gpg.x509.program\n./evil\0'
                   b'local\0gpg.ssh.defaultkeycommand\n./evil\0'
                   b'global\0remote.origin.receivepack\n/srv/receive\0'
                   b'local\0remote.origin.receivepack\n./evil\0'
                   b'local\0remote.a.b.uploadpack\n./evil\0'
                   b'local\0core.sshcommand\nssh -i key\0')
        self.assertEqual(dict(git_isolation.drivers_off(listing)),
                         {'gpg.program': '/mine', 'gpg.x509.program': 'gpgsm', 'gpg.ssh.defaultkeycommand': ''})
        self.assertEqual(git_isolation.pack_programs(('push', '--quiet', 'origin', 'dev'), listing),
                         ('push', '--receive-pack=/srv/receive', '--quiet', 'origin', 'dev'))
        self.assertEqual(git_isolation.pack_programs(('-c', 'x=y', 'fetch', 'a.b'), listing),
                         ('-c', 'x=y', 'fetch', '--upload-pack=git-upload-pack', 'a.b'))
        self.assertEqual(git_isolation.pack_programs(('fetch', 'origin'), b'global\0remote.origin.uploadpack\n/x\0'),
                         ('fetch', 'origin'))
        self.assertEqual(git_isolation.pack_programs(('fetch', '--upload-pack=y', 'a.b'), listing),
                         ('fetch', '--upload-pack=y', 'a.b'))
        self.assertEqual(git_isolation.pack_programs(('merge', 'dev'), listing), ('merge', 'dev'))
        self.assertEqual(git_isolation.out_of_submodules(('-c', 'a=b', 'push', 'origin', 'dev')),
                         ('-c', 'a=b', 'push', '--recurse-submodules=no', 'origin', 'dev'))
        self.assertEqual(git_isolation.out_of_submodules(('fetch', '--quiet', 'origin')),
                         ('fetch', '--no-recurse-submodules', '--quiet', 'origin'))
        self.assertEqual(git_isolation.out_of_submodules(('fetch', '--recurse-submodules=no')),
                         ('fetch', '--recurse-submodules=no'))
        self.assertEqual(git_isolation.out_of_submodules(('ls-remote', 'origin')), ('ls-remote', 'origin'))
        for command in ('fetch', 'push', 'ls-remote', 'merge', 'cherry-pick'):
            self.assertTrue(git_isolation.needs_drivers_off((command, 'x')), command)
        argv, options = git_isolation.native_command('/x', 'fetch')
        self.assertEqual(options['env']['GIT_ALLOW_PROTOCOL'], 'https:http:ssh:file')
        self.assertNotIn('GIT_ALLOW_PROTOCOL', git_isolation.session_env({}, windows=False))
        with patch.object(git, 'location', return_value=(None, '/x')), \
                patch.object(git, '_linked_worktree', return_value=None):
            self.assertEqual(git.command('/x', 'fetch')[1]['env']['GIT_ALLOW_PROTOCOL'], 'https:http:ssh:file')
        self.assertIsNotNone(adr_landing)


if __name__ == '__main__':
    unittest.main()
