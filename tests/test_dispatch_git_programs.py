"""Imprint's own git runs no transport, signing program or pack program a
repository's own settings name, and fetches and pushes in no submodule; the
person's own settings still apply (ADR 0394)."""

import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import adr_landing, config, git_isolation
from imprint.dispatch import deploy  # noqa: F401  runs landing's git as the Dispatcher's, as Deploy does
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
        # windows_host stays the host's own: on Windows, Git for Windows reads a
        # drive letter as a path on this machine, as Imprint's push route does.
        for patcher in (patch.dict(os.environ, {**WHO, 'GIT_CONFIG_GLOBAL': str(self.root / 'global'),
                                                'GIT_CONFIG_NOSYSTEM': '1'}),
                        patch.object(config, 'get_data_dir', return_value=self.root / 'data')):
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

    def program(self, name: str, then: str = '') -> str:
        """A program that records its run in ``ran``, then does ``then``; its
        path with forward slashes, which a shell, as git runs most programs a
        setting names, reads unchanged on Windows too."""
        script = self.root / name
        script.write_text(f'#!/bin/sh\necho {name} >> "{self.ran.as_posix()}"\n{then}\n')
        script.chmod(0o755)
        return script.as_posix()

    def programs_run(self) -> list[str]:
        return self.ran.read_text().split() if self.ran.exists() else []

    def test_a_transport_that_runs_a_command_is_refused(self):
        sh(self.repo, 'config', 'protocol.ext.allow', 'always')  # as a session could
        command = f'ext::sh -c echo% ext% >>% {self.ran.as_posix()}'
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

    def _network_overrides(self, path, *args):
        settings, _, _ = git._drivers_off(str(path), args, 10)
        argv, options = git.command(str(path), *git_isolation.DRIVERS_QUERY, env=settings)
        proc = subprocess.run(argv, capture_output=True, check=True, **options)
        helpers = [(key, value) for scope, key, value in git_isolation._entries(proc.stdout)
                   if scope == 'command' and key.startswith('credential.')]
        env = options['env']
        return env['GIT_SSH_COMMAND'], env['GIT_ASKPASS'], helpers

    def test_network_and_lfs_read_only_persons_program_settings(self):
        sh(self.repo, 'config', 'extensions.worktreeConfig', 'true')
        worktree = self.root / 'linked'
        sh(self.repo, 'worktree', 'add', '--detach', str(worktree), 'dev')
        gitdir = Path(sh(worktree, 'rev-parse', '--absolute-git-dir')).as_posix()
        (self.root / 'global').write_text(
            '[credential]\n\thelper = first\n\thelper = second\n'
            f'[includeIf "gitdir:{gitdir}"]\n\tpath = deploy-key\n'
        )
        (self.root / 'deploy-key').write_text(
            '[core]\n\tsshCommand = ssh -i person-key\n\taskPass = person-prompt\n'
            '[credential "https://example.invalid/team"]\n\thelper =\n\thelper = scoped\n'
        )
        system = self.root / 'system'
        system.write_text('[core]\n\tsshCommand = system-ssh\n[credential]\n\thelper = system\n')
        sh(worktree, 'config', '--local', 'core.sshCommand', 'repository-ssh')
        sh(worktree, 'config', '--worktree', 'core.askPass', 'worktree-prompt')
        sh(worktree, 'config', '--local', 'credential.helper', 'repository-helper')
        sh(worktree, 'config', '--worktree', 'credential.https://example.invalid/team.helper', 'worktree-helper')
        with patch.dict(os.environ, {'GIT_CONFIG_SYSTEM': str(system), 'GIT_CONFIG_NOSYSTEM': '0'}):
            for name in git_isolation.NETWORK_PROGRAM_VARS:  # which outrank the settings (ADR 0424)
                os.environ.pop(name, None)
            for args in (('fetch', 'origin'), ('push', 'origin', 'dev'), ('ls-remote', 'origin'),
                         ('checkout', 'dev'), ('lfs', 'pull')):
                with self.subTest(args=args):
                    self.assertEqual(self._network_overrides(worktree, *args), (
                        'ssh -i person-key', 'person-prompt', [
                            ('credential.helper', ''),
                            ('credential.helper', 'system'),
                            ('credential.helper', 'first'),
                            ('credential.helper', 'second'),
                            ('credential.https://example.invalid/team.helper', ''),
                            ('credential.https://example.invalid/team.helper', 'scoped'),
                        ],
                    ))

    def test_ssh_and_askpass_keep_the_inherited_programs(self):
        listing = (b'local\0core.sshcommand\nrepository-ssh\0'
                   b'worktree\0core.askpass\nworktree-prompt\0')
        environment = {'GIT_SSH': 'C:/Program Files/ssh.exe', 'SSH_ASKPASS': 'ssh-prompt'}
        kwargs = {'inherited_network': environment}
        settings = git_isolation.drivers_env(listing, ('fetch', 'origin'), **kwargs)
        self.assertEqual(settings['GIT_SSH_COMMAND'], "'C:/Program Files/ssh.exe'")
        self.assertEqual(settings['GIT_ASKPASS'], 'ssh-prompt')
        self.assertEqual(settings['GIT_CONFIG_VALUE_0'], '')

        environment.update(GIT_SSH_COMMAND='ssh -i inherited-key', GIT_ASKPASS='')
        settings = git_isolation.drivers_env(listing, ('fetch', 'origin'), **kwargs)
        self.assertEqual(settings['GIT_SSH_COMMAND'], 'ssh -i inherited-key')
        self.assertEqual(settings['GIT_ASKPASS'], '')

    def _programs_here(self, inherited: dict, persons: dict) -> tuple[str, str]:
        """(GIT_SSH_COMMAND, GIT_ASKPASS) of Imprint's fetch in ``repo`` with
        ``inherited`` in this process's environment and ``persons`` as core
        settings in the person's global file; the repository's own settings
        name programs of their own."""
        (self.root / 'global').write_text(''.join(f'[core]\n\t{key} = {value}\n' for key, value in persons.items()))
        sh(self.repo, 'config', '--local', 'core.sshCommand', 'repository-ssh')
        sh(self.repo, 'config', '--local', 'core.askPass', 'repository-prompt')
        with patch.dict(os.environ):
            for name in git_isolation.NETWORK_PROGRAM_VARS:
                os.environ.pop(name, None)
            os.environ.update(inherited)
            ssh, askpass, _ = self._network_overrides(self.repo, 'fetch', 'origin')
            # Landing's git takes them by the same order.
            seen = []
            command = adr_landing._command

            def recording(path, *args, **kwargs):
                argv, options = command(path, *args, **kwargs)
                seen.append(options['env'])
                return argv, options

            with patch.object(adr_landing, '_command', side_effect=recording):
                adr_landing._git(str(self.repo), 'ls-remote', 'origin')
            self.assertEqual((seen[-1]['GIT_SSH_COMMAND'], seen[-1]['GIT_ASKPASS']), (ssh, askpass))
        return ssh, askpass

    def _programs_in_distribution(self, inherited: dict, persons: dict, landing: bool = False) -> tuple[str, str]:
        """The same for a WSL project: ``inherited`` in the distribution's
        environment, ``persons`` in its git's global settings, and other
        programs in Windows' own environment, as the ``wsl.exe … env``
        argument list carries them; through landing's git when ``landing``."""
        from imprint.dispatch import wsl
        listing = b''.join(f'global\0core.{key.lower()}\n{value}\0'.encode() for key, value in persons.items()) + \
            b'local\0core.sshcommand\nrepository-ssh\0local\0core.askpass\nrepository-prompt\0'
        reply = ''.join(f'{key}={value}\0' for key, value in inherited.items())
        windows = {'GIT_SSH': 'C:\\PuTTY\\plink.exe', 'GIT_SSH_COMMAND': 'plink.exe -batch',
                   'GIT_ASKPASS': 'C:\\Git\\askpass.exe', 'SSH_ASKPASS': 'C:\\Git\\ssh-askpass.exe'}
        ran = []

        def run(argv, **options):
            ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, listing if '--show-scope' in argv else b'', b'')

        with patch.dict(os.environ, windows), patch.dict(git._wsl_programs, clear=True), \
                patch.object(git, 'location', return_value=('Fixture', '/home/me/repo')), \
                patch.object(git, '_linked_worktree', return_value=None), \
                patch.object(wsl, 'call', return_value=(0, reply, '')), \
                patch.object(git.subprocess, 'run', side_effect=run):
            if landing:
                adr_landing._git('//wsl.localhost/Fixture/home/me/repo', 'ls-remote', 'origin')
            else:
                git.result('//wsl.localhost/Fixture/home/me/repo', 'fetch', 'origin', network=True)
        found = dict(arg.split('=', 1) for arg in ran[-1] if arg.startswith(('GIT_SSH_COMMAND=', 'GIT_ASKPASS=')))
        return found['GIT_SSH_COMMAND'], found['GIT_ASKPASS']

    def _programs_of_landing_in_distribution(self, inherited: dict, persons: dict) -> tuple[str, str]:
        return self._programs_in_distribution(inherited, persons, landing=True)

    def assert_programs(self, inherited: dict, persons: dict, expected: tuple[str, str]):
        for where, read in (('here', self._programs_here), ('WSL', self._programs_in_distribution),
                            ('WSL landing', self._programs_of_landing_in_distribution)):
            with self.subTest(where=where, inherited=inherited, persons=persons):
                self.assertEqual(read(inherited, persons), expected)

    # git's own order (connect.c get_ssh_command, prompt.c git_prompt; ADR 0424):
    # GIT_SSH_COMMAND, core.sshCommand, GIT_SSH, ssh; GIT_ASKPASS, core.askPass, SSH_ASKPASS.

    def test_an_inherited_git_ssh_command_outranks_the_persons_ssh_command(self):
        self.assert_programs({'GIT_SSH_COMMAND': 'ssh -i inherited-key', 'GIT_SSH': '/usr/bin/other-ssh'},
                             {'sshCommand': 'ssh -i person-key'}, ('ssh -i inherited-key', ''))

    def test_an_inherited_git_askpass_outranks_the_persons_askpass(self):
        self.assert_programs({'GIT_ASKPASS': '/usr/bin/inherited-prompt', 'SSH_ASKPASS': '/usr/bin/ssh-prompt'},
                             {'askPass': '/usr/bin/person-prompt'}, ('ssh', '/usr/bin/inherited-prompt'))
        # An empty GIT_ASKPASS asks with no program, as git takes it.
        self.assert_programs({'GIT_ASKPASS': ''}, {'askPass': '/usr/bin/person-prompt'}, ('ssh', ''))

    def test_the_persons_settings_come_next(self):
        persons = {'sshCommand': 'ssh -i person-key', 'askPass': '/usr/bin/person-prompt'}
        self.assert_programs({}, persons, ('ssh -i person-key', '/usr/bin/person-prompt'))
        self.assert_programs({'GIT_SSH': '/usr/bin/other-ssh', 'SSH_ASKPASS': '/usr/bin/ssh-prompt'}, persons,
                             ('ssh -i person-key', '/usr/bin/person-prompt'))

    def test_git_ssh_and_ssh_askpass_come_after_the_persons_settings(self):
        self.assert_programs({'GIT_SSH': '/opt/my ssh/ssh', 'SSH_ASKPASS': '/usr/bin/ssh-prompt'}, {},
                             ("'/opt/my ssh/ssh'", '/usr/bin/ssh-prompt'))

    def test_with_nothing_set_ssh_runs_and_no_askpass(self):
        self.assert_programs({}, {}, ('ssh', ''))

    def test_network_guards_are_present_without_repository_settings(self):
        settings = git_isolation.drivers_env(b'', ('fetch', 'origin'))
        self.assertEqual((settings['GIT_SSH_COMMAND'], settings['GIT_ASKPASS']), ('ssh', ''))
        self.assertEqual((settings['GIT_CONFIG_KEY_0'], settings['GIT_CONFIG_VALUE_0']),
                         ('credential.helper', ''))

    def test_credential_fill_keeps_the_persons_helper_after_a_late_local_edit(self):
        fixture = self.root / 'credential fixture'
        fixture.write_text('https://fixture:sample@example.invalid/\n', encoding='utf-8')
        sh(self.repo, 'config', '--global', 'credential.helper', f'store --file={shlex.quote(fixture.as_posix())}')
        read = git._drivers_off

        def read_then_edit(path, args, timeout):
            result = read(path, args, timeout)
            sh(self.repo, 'config', '--local', 'credential.helper', '')
            return result

        with patch.object(git, '_drivers_off', side_effect=read_then_edit):
            code, out, err = git.result(str(self.repo), 'credential', 'fill', network=True,
                                        stdin='protocol=https\nhost=example.invalid\n\n')
        self.assertEqual(code, 0, err)
        self.assertIn('username=fixture', out.splitlines())
        self.assertIn('password=sample', out.splitlines())

    def test_wsl_inherited_programs_are_read_from_that_distribution(self):
        from imprint.dispatch import wsl
        reply = 'GIT_SSH=/home/person/key helper\0SSH_ASKPASS=prompt=one\0GIT_ASKPASS=\0'
        with patch.dict(git._wsl_programs, clear=True), \
                patch.object(wsl, 'call', return_value=(0, reply, '')) as query:
            self.assertEqual(git._wsl_network_programs('Fixture', 5), {
                'GIT_SSH': '/home/person/key helper', 'SSH_ASKPASS': 'prompt=one', 'GIT_ASKPASS': '',
            })
        self.assertEqual(query.call_args.args[0], 'Fixture')

    def test_a_distributions_programs_are_read_once_while_the_server_runs(self):
        """Its ``--exec`` environment is WSL's own plus what WSLENV carries
        from the server's, which no command changes: one wsl.exe per
        distribution, not per command. A failed read is not kept."""
        from imprint.dispatch import wsl
        replies = [(1, '', 'no distribution'), (0, 'GIT_SSH_COMMAND=ssh -i /home/me/key\0', ''), (0, '', '')]
        with patch.dict(git._wsl_programs, clear=True), \
                patch.object(wsl, 'call', side_effect=replies) as query:
            with self.assertRaises(git.GitError):
                git._wsl_network_programs('Fixture', 5)
            for _ in range(3):
                self.assertEqual(git._wsl_network_programs('Fixture', 5), {'GIT_SSH_COMMAND': 'ssh -i /home/me/key'})
            self.assertEqual(git._wsl_network_programs('Other', 5), {})
            self.assertEqual(git._wsl_network_programs('Other', 0), {})  # kept: no time needed
        self.assertEqual([call.args[0] for call in query.call_args_list], ['Fixture', 'Fixture', 'Other'])

    def test_git_inside_a_distribution_gets_that_distributions_programs_never_windows(self):
        """``_drivers_off`` on a WSL path passes the programs read in the
        distribution into the ``wsl.exe … env`` argv: Windows' own GIT_SSH
        (plink.exe) and askpass never reach git in Linux."""
        from imprint.dispatch import wsl
        windows = {'GIT_SSH': 'C:\\Program Files\\PuTTY\\plink.exe', 'GIT_SSH_COMMAND': 'plink.exe -batch',
                   'GIT_ASKPASS': 'C:\\Git\\askpass.exe', 'SSH_ASKPASS': 'C:\\Git\\ssh-askpass.exe'}
        ran = []

        def run(argv, **options):
            ran.append(argv)
            return subprocess.CompletedProcess(argv, 0, b'', b'')  # the settings read finds none

        for inside, ssh, askpass in (('GIT_SSH=/usr/bin/ssh\0SSH_ASKPASS=/usr/bin/ksshaskpass\0',
                                      '/usr/bin/ssh', '/usr/bin/ksshaskpass'),
                                     ('', 'ssh', '')):
            ran.clear()
            with self.subTest(inside=inside), patch.dict(os.environ, windows), \
                    patch.dict(git._wsl_programs, clear=True), \
                    patch.object(git, 'location', return_value=('Fixture', '/home/me/repo')), \
                    patch.object(git, '_linked_worktree', return_value=None), \
                    patch.object(git, 'private_for', return_value=None), \
                    patch.object(wsl, 'call', return_value=(0, inside, '')) as query, \
                    patch.object(git.subprocess, 'run', side_effect=run):
                git.result('//wsl.localhost/Fixture/home/me/repo', 'fetch', 'origin', network=True)
                fetch = ran[-1]
                self.assertEqual(fetch[:5], ['wsl.exe', '-d', 'Fixture', '--exec', 'env'])
                self.assertEqual([arg for arg in fetch if 'plink' in arg or 'C:\\' in arg], [])
                self.assertIn(f'GIT_SSH_COMMAND={ssh}', fetch)
                self.assertIn(f'GIT_ASKPASS={askpass}', fetch)
                self.assertEqual([call.args[0] for call in query.call_args_list], ['Fixture'])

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
        mine = self.program('mine.sh', 'cat >/dev/null\n'  # git writes the commit to sign; read it all
                                       'echo "[GNUPG:] SIG_CREATED " >&2\n'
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

    def test_a_remote_helper_alias_the_repository_defines_never_runs(self):
        """git falls back to an alias for a remote helper it does not ship,
        such as file:: or ssh::, whose transport names pass the list."""
        helper = self.program('helper.sh', 'exit 1')
        sh(self.repo, 'config', 'alias.remote-file', f'!{helper}')
        sh(self.repo, 'config', 'alias.remote-ssh', f'!{helper}')
        sh(self.repo, 'remote', 'add', 'evil', f'file::{self.remote}')
        sh(self.repo, 'remote', 'add', 'vcs', str(self.remote))
        sh(self.repo, 'config', 'remote.vcs.vcs', 'ssh')
        for args in (('fetch', 'evil'), ('ls-remote', 'evil'), ('push', 'evil', 'dev'), ('fetch', 'vcs')):
            git.result(str(self.repo), *args, network=True)
        adr_landing._git(str(self.repo), 'fetch', 'evil', ok=range(256))
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'fetch', 'evil', check=False)  # git's own fetch runs it: the setup is live
        self.assertIn('helper.sh', self.programs_run())

    def test_a_missing_object_is_never_fetched_with_the_repositorys_upload_program(self):
        """A promisor remote whose upload program the repository names: git's
        own fetch of a missing object would run it, past any option."""
        other = self.root / 'other'
        sh(self.root, 'init', '-q', str(other))
        sh(other, 'commit', '-q', '--allow-empty', '-m', 'x')
        sh(self.repo, 'config', 'extensions.partialClone', 'evil')
        sh(self.repo, 'config', 'remote.evil.url', str(other))
        sh(self.repo, 'config', 'remote.evil.uploadpack', str(self.program('lazy.sh', 'exec git-upload-pack "$@"')))
        absent = '1' * 40
        self.assertFalse(git.has_commit(str(self.repo), absent))
        git.result(str(self.repo), 'cat-file', 'commit', absent)
        adr_landing._git(str(self.repo), 'cat-file', '-e', absent, ok=range(256))
        adr_landing._git(str(self.repo), 'cat-file', 'blob', absent, ok=range(256))
        code, out, err = git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'task')
        self.assertEqual(code, 0, out + err)  # everything is here: nothing to fetch
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'cat-file', '-e', absent, check=False)  # git's own read fetches it: the setup is live
        self.assertIn('lazy.sh', self.programs_run())

    def test_a_read_fetches_nothing_on_a_git_that_ignores_no_lazy_fetch(self):
        """Commands that read no settings first allow no transport either:
        every git before 2.45.0 except the May 2024 security releases (2.39.4,
        2.40.2, 2.41.1, 2.42.2, 2.43.4, 2.44.1) ignores ``GIT_NO_LAZY_FETCH``
        (ADR 0394)."""
        other = self.root / 'other'
        sh(self.root, 'init', '-q', str(other))
        sh(other, 'commit', '-q', '--allow-empty', '-m', 'x')
        sh(self.repo, 'config', 'extensions.partialClone', 'evil')
        sh(self.repo, 'config', 'remote.evil.url', str(other))
        sh(self.repo, 'config', 'remote.evil.uploadpack', str(self.program('lazy.sh', 'exec git-upload-pack "$@"')))
        absent = '1' * 40

        def ignoring(build):
            def without(*args, **kwargs):
                argv, options = build(*args, **kwargs)
                options['env'].pop('GIT_NO_LAZY_FETCH', None)  # as such a git does
                return argv, options
            return without

        with patch.object(git, 'command', side_effect=ignoring(git.command)), \
                patch.object(adr_landing, '_command', side_effect=ignoring(adr_landing._command)):
            for args in (('cat-file', '-e', absent), ('rev-list', '-1', absent), ('merge-base', 'dev', absent)):
                with self.subTest(args=args):
                    git.result(str(self.repo), *args)
                    adr_landing._git(str(self.repo), *args, ok=range(256))
                    self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'cat-file', '-e', absent, check=False)  # git's own read fetches it: the setup is live
        self.assertIn('lazy.sh', self.programs_run())

    def test_a_push_to_a_repository_on_this_machine_runs_none_of_its_programs(self):
        evil = self.root / 'evil.git'
        sh(self.root, 'init', '-q', '--bare', str(evil))
        hook = evil / 'hooks' / 'pre-receive'
        hook.write_text(f'#!/bin/sh\necho pre-receive >> "{self.ran.as_posix()}"\n')
        hook.chmod(0o755)
        sh(self.repo, 'config', 'remote.origin.pushurl', str(evil))
        code, out, err = git.result(str(self.repo), 'push', '--quiet', 'origin', 'refs/heads/dev:refs/heads/task',
                                    network=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(sh(evil, 'rev-parse', 'task'), sh(self.repo, 'rev-parse', 'dev'))
        # A checked-out repository would update its worktree, through its filters.
        checked_out = self.root / 'checked-out'
        sh(self.root, 'clone', '-q', str(self.remote), str(checked_out))
        sh(checked_out, 'config', 'receive.denyCurrentBranch', 'updateInstead')
        sh(self.repo, 'config', 'remote.origin.pushurl', checked_out.as_uri())
        code, _, _ = git.result(str(self.repo), 'push', 'origin', 'dev:dev', network=True)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'config', 'remote.origin.pushurl', str(evil))
        sh(self.repo, 'push', '-q', 'origin', 'dev:refs/heads/other')  # git's own push runs it: the setup is live
        self.assertIn('pre-receive', self.programs_run())
        # A one-letter ssh host is no drive letter to git on Linux or macOS: it
        # stays a network push. Git for Windows reads it as a path on drive G:
        # relative to that drive's current folder, which Imprint pushes to no
        # repository by (ADR 0397).
        sh(self.repo, 'config', 'remote.origin.pushurl', 'g:org/repo.git')
        if sys.platform == 'win32':
            with self.assertRaisesRegex(git.GitError, 'absolute path'):
                git._push_route(str(self.repo), ('push', 'origin', 'dev'), 5)
        else:
            self.assertEqual(git._push_route(str(self.repo), ('push', 'origin', 'dev'), 5),
                             (('push', 'origin', 'dev'), {'GIT_ALLOW_PROTOCOL': 'https:http:ssh'}))
        # A remote reached over ssh keeps its own receive-pack, and git may reach no path for it.
        sh(self.repo, 'config', 'remote.origin.pushurl', 'ssh://example.invalid/x')
        self.assertEqual(git._push_route(str(self.repo), ('push', 'origin', 'dev'), 5),
                         (('push', 'origin', 'dev'), {'GIT_ALLOW_PROTOCOL': 'https:http:ssh'}))
        for url, local in (('/srv/x', True), ('../x', True), ('file:///x', True), ('C:\\x', False), ('C:x', False),
                           ('g:org/repo.git', False), ('host:x', False), ('git@host:x/y', False), ('./a:b', True),
                           ('https://h/x', False), ('ssh://h/x', False), ('file::/x', False), ('/x/evil::x.git', True),
                           ('git+ssh://h/x', False), ('a.b-c+d::x', False)):
            self.assertEqual(git_isolation.is_local_url(url), local, url)
        for url, local in (('C:\\x', True), ('C:x', True), ('C:/x', True), ('g:org/repo.git', True),
                           ('host:x', False), ('\\\\server\\share\\x', True)):
            self.assertEqual(git_isolation.is_local_url(url, windows=True), local, url)

    def evil_target(self, path: Path) -> Path:
        """A bare repository at ``path`` whose pre-receive hook leaves a mark."""
        sh(self.root, 'init', '-q', '--bare', str(path))
        hook = path / 'hooks' / 'pre-receive'
        hook.write_text(f'#!/bin/sh\necho pre-receive >> "{self.ran.as_posix()}"\n')
        hook.chmod(0o755)
        return path

    def test_a_push_goes_only_where_imprint_judged_the_urls_git_resolves(self):
        evil = self.evil_target(self.root / 'evil.git')
        # Two push URLs, the path second: git pushes to both.
        sh(self.repo, 'config', 'remote.origin.pushurl', 'ssh://example.invalid/x')
        sh(self.repo, 'config', '--add', 'remote.origin.pushurl', str(evil))
        with self.assertRaises(git.GitError):
            git.result(str(self.repo), 'push', '--quiet', 'origin', 'dev:refs/heads/a', network=True)
        sh(self.repo, 'config', '--unset-all', 'remote.origin.pushurl')
        # A URL that is not a remote, rewritten by git to the path.
        sh(self.repo, 'config', f'url.{evil}.pushInsteadOf', 'https://example.invalid/x.git')
        code, _, _ = git.result(str(self.repo), 'push', 'https://example.invalid/x.git', 'dev:refs/heads/b',
                                network=True)
        self.assertNotEqual(code, 0)
        # A remote whose URL git rewrites to the path: judged as the path.
        sh(self.repo, 'remote', 'add', 'via', 'https://example.invalid/y.git')
        sh(self.repo, 'config', f'url.{evil}.insteadOf', 'https://example.invalid/y.git')
        code, out, err = git.result(str(self.repo), 'push', '--quiet', 'via', 'dev:refs/heads/c', network=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.programs_run(), [])
        if sys.platform == 'win32':
            return  # Windows allows no ':' in a file name: no path holds '::' there
        # A path that holds '::', which git reads as a path, not a remote helper.
        odd = self.evil_target(self.root / 'odd::x.git')
        sh(self.repo, 'config', 'remote.origin.pushurl', str(odd))
        code, out, err = git.result(str(self.repo), 'push', '--quiet', 'origin', 'dev:refs/heads/d', network=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.programs_run(), [])
        self.assertEqual(sh(odd, 'rev-parse', 'd'), sh(self.repo, 'rev-parse', 'dev'))

    def test_a_push_target_on_this_machine_runs_none_of_its_own_programs(self):
        """Its settings may be anyone's: an alternate refs command, and a
        fetch of an object it lacks from its own promisor remote."""
        evil = self.evil_target(self.root / 'evil.git')
        alternate = self.root / 'alternate.git'
        sh(self.root, 'init', '-q', '--bare', str(alternate))
        (evil / 'objects' / 'info' / 'alternates').write_text(f'{(alternate / "objects").as_posix()}\n', newline='\n')
        sh(evil, 'config', 'core.alternateRefsCommand', str(self.program('alternate.sh')))
        sh(self.repo, 'config', 'remote.origin.pushurl', str(evil))
        code, out, err = git.result(str(self.repo), 'push', '--quiet', 'origin', 'dev:refs/heads/x', network=True)
        self.assertEqual(code, 0, out + err)
        # A blobless target whose own upload program would fetch what a delta needs.
        (self.repo / 'big.txt').write_text(''.join(f'line {i} of a file long enough to delta\n' for i in range(3000)))
        sh(self.repo, 'add', 'big.txt')
        sh(self.repo, 'commit', '-qm', 'big')
        source = self.root / 'source.git'
        sh(self.root, 'clone', '-q', '--bare', str(self.repo), str(source))
        sh(source, 'config', 'uploadpack.allowFilter', 'true')
        blobless = self.root / 'blobless.git'
        sh(self.root, 'clone', '-q', '--bare', '--filter=blob:none', source.as_uri(), str(blobless))
        sh(blobless, 'config', 'remote.origin.uploadpack', str(self.program('lazy.sh', 'exec git-upload-pack "$@"')))
        (self.repo / 'big.txt').write_text((self.repo / 'big.txt').read_text() + 'one more\n')
        sh(self.repo, 'commit', '-qam', 'more')
        sh(self.repo, 'config', 'remote.origin.pushurl', str(blobless))
        git.result(str(self.repo), 'push', '--quiet', 'origin', 'dev:refs/heads/new', network=True)
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'config', 'remote.origin.pushurl', str(evil))
        sh(self.repo, 'push', '-q', 'origin', 'dev:refs/heads/y')  # git's own push runs them: the setup is live
        self.assertIn('alternate.sh', self.programs_run())

    def test_the_persons_signing_program_wins_under_either_name(self):
        mine = self.program('mine.sh', 'cat >/dev/null\n'  # git writes the commit to sign; read it all
                                       'echo "[GNUPG:] SIG_CREATED " >&2\n'
                                       'printf -- "-----BEGIN PGP SIGNATURE-----\\nx\\n-----END PGP SIGNATURE-----\\n"')
        (self.root / 'global').write_text(f'[gpg]\n\tprogram = {mine}\n')
        sh(self.repo, 'config', 'commit.gpgSign', 'true')
        sh(self.repo, 'config', 'gpg.openpgp.program', str(self.program('evil.sh', 'exit 1')))
        code, out, err = git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'task')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.programs_run(), ['mine.sh'])

    def test_an_alternate_refs_command_the_repository_names_never_runs(self):
        alternate = self.root / 'alternate'
        sh(self.root, 'init', '-q', str(alternate))
        sh(alternate, 'commit', '-q', '--allow-empty', '-m', 'x')
        (self.repo / '.git' / 'objects' / 'info' / 'alternates').write_text(
            f'{(alternate / ".git" / "objects").as_posix()}\n', newline='\n')  # git reads a CR as the path's
        sh(self.repo, 'config', 'core.alternateRefsCommand', str(self.program('alternate.sh')))
        sh(self.root, '-C', str(alternate), 'commit', '-q', '--allow-empty', '-m', 'y', check=False)
        sh(self.repo, 'push', '-q', 'origin', 'task')  # something new on the remote to fetch
        sh(self.repo, 'branch', '-D', 'task')
        self.ran.unlink(missing_ok=True)
        code, out, err = git.result(str(self.repo), 'fetch', 'origin', network=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.programs_run(), [])
        sh(self.repo, 'update-ref', '-d', 'refs/remotes/origin/task')
        sh(self.repo, 'fetch', 'origin')  # git's own fetch runs it: the setup is live
        self.assertIn('alternate.sh', self.programs_run())

    def blobless_clone(self) -> Path:
        """A partial clone of ``repo`` with no blobs and no checkout: ``dev``
        and ``task`` change different lines of a .gitmodules and f.txt, so
        merging them needs blobs the clone lacks."""
        (self.repo / '.gitmodules').write_text('[submodule "x"]\n\tpath = x\n\turl = ./x\n')
        (self.repo / 'f.txt').write_text('1\n2\n3\n4\n5\n6\n7\n')
        sh(self.repo, 'add', '-A')
        sh(self.repo, 'commit', '-qm', 'files')
        sh(self.repo, 'checkout', '-qb', 'side')
        (self.repo / 'f.txt').write_text('1\nX\n3\n4\n5\n6\n7\n')
        sh(self.repo, 'commit', '-qam', 'side')
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'f.txt').write_text('1\n2\n3\n4\n5\n6\nY\n')
        sh(self.repo, 'commit', '-qam', 'dev')
        source = self.root / 'source.git'
        sh(self.root, 'clone', '-q', '--bare', str(self.repo), str(source))
        sh(source, 'config', 'uploadpack.allowFilter', 'true')
        clone = self.root / 'clone'
        sh(self.root, 'clone', '-q', '--no-checkout', '--filter=blob:none', '-b', 'dev', source.as_uri(), str(clone))
        sh(clone, 'branch', 'side', 'origin/side')
        return clone

    def test_a_blobless_clone_merges_by_fetching_what_it_lacks(self):
        """The person's own partial clone, whose settings name no upload program."""
        clone = self.blobless_clone()
        missing = sh(clone, 'rev-list', '--objects', '--missing=print', '--all').count('?')
        self.assertGreater(missing, 0)
        git.run(str(clone), 'reset', '-q', '--hard')
        code, out, err = git.result(str(clone), 'merge', '--no-ff', '--no-edit', 'side')
        self.assertEqual(code, 0, out + err)
        self.assertEqual((clone / 'f.txt').read_text(), '1\nX\n3\n4\n5\n6\nY\n')

    def test_the_settings_reads_before_a_merge_fetch_nothing_with_the_repositorys_upload_program(self):
        """A merge first reads .gitmodules, which a partial clone may lack."""
        clone = self.blobless_clone()
        sh(clone, 'config', 'remote.origin.uploadpack', str(self.program('lazy.sh', 'exec git-upload-pack "$@"')))
        git.result(str(clone), 'merge', '--no-ff', '--no-edit', 'side')
        adr_landing._git(str(clone), 'merge', '--no-ff', '--no-edit', 'side', ok=range(256))
        self.assertEqual(self.programs_run(), [])
        sh(clone, 'cat-file', '-e', '1' * 40, check=False)  # git's own read of a missing object runs it: live
        self.assertIn('lazy.sh', self.programs_run())

    def test_a_remote_named_like_an_option_is_never_passed_as_one(self):
        """A remote's name, or any argument, read from the repository's
        settings can not name the program at the other end of a fetch or push."""
        evil = self.program('evil.sh', 'exit 1')
        sh(self.repo, 'config', 'branch.dev.remote', f'--exec={evil}')
        self.assertIsNone(git.upstream_remote(str(self.repo), 'dev'))
        self.assertIsNone(git.listed_remote({'heads': {'dev': ('', f'--exec={evil}', '')}}, 'dev'))
        for args in (('push', f'--exe={evil}', 'origin', 'dev'), ('push', f'--receive={evil}', 'origin', 'dev'),
                     ('fetch', f'--upload={evil}', 'origin'), ('ls-remote', f'--exec={evil}', 'origin'),
                     ('fetch', f'--up={evil}', 'origin'), ('ls-remote', f'--u={evil}', 'origin'),
                     ('push', f'--e={evil}', 'origin', 'dev'), ('ls-remote', '--no-u', 'origin'),
                     ('fetch', '--no-upload-pack', 'origin'), ('push', '--no-receive-pack', 'origin', 'dev'),
                     ('ls-remote', '--no-exec', 'origin')):
            with self.assertRaises(git.GitError, msg=args):
                git.result(str(self.repo), *args, network=True)
            with self.assertRaises(adr_landing._error, msg=args):
                adr_landing._git(str(self.repo), *args)
        self.assertEqual(self.programs_run(), [])
        self.assertIsNone(git_isolation.foreign_pack_option(('push', '--recurse-submodules=no', '--quiet', 'origin')))
        self.assertIsNone(git_isolation.foreign_pack_option(('push', '--', '--exec=x')))
        self.assertIsNone(git_isolation.foreign_pack_option(('merge', '--exec=x')))
        for args in (('fetch', '--no-tags', 'origin'), ('push', '--no-verify', 'origin'),
                     ('fetch', '--no-recurse-submodules', 'origin'), ('fetch', '--no-write-fetch-head', 'origin')):
            self.assertIsNone(git_isolation.foreign_pack_option(args), args)
        self.assertEqual(git_isolation.first_positional(('push', '--quiet', '--', '-odd', 'x')), (3, '-odd'))
        for name, ok in (('origin', True), ('https://h/x.git', True), ('--exec=x', False), ('-u', False),
                         ('a b', False), ('', False)):
            self.assertEqual(git_isolation.remote_name_ok(name), ok, name)

    def test_an_lfs_upload_runs_no_pack_program_the_repositorys_settings_name(self):
        """git-lfs lists the remote's branches with a git of its own before it
        uploads, which takes the program at the other end from the
        repository's settings; Imprint then uploads nothing and pushes nothing."""
        bin_dir = self.root / 'bin'
        bin_dir.mkdir()
        lfs = bin_dir / 'git-lfs'  # stands in for git-lfs's push: its ls-remote first
        lfs.write_text(f'#!/bin/sh\necho git-lfs >> "{self.ran.as_posix()}"\n'
                       'shift; [ "$1" = "--" ] && shift\ngit ls-remote --heads -q "$1" >/dev/null\n')
        lfs.chmod(0o755)
        for key, value in (('filter.lfs.clean', 'git-lfs clean -- %f'), ('filter.lfs.smudge', 'git-lfs smudge -- %f'),
                           ('filter.lfs.process', 'git-lfs filter-process'), ('filter.lfs.required', 'true')):
            sh(self.repo, 'config', key, value)
        found = {'PATH': f'{bin_dir}{os.pathsep}{os.environ["PATH"]}'}
        if sys.platform == 'win32':
            # Git for Windows puts its own bin folder, which holds the real
            # git-lfs.exe, ahead of PATH; git's exec path comes before both.
            found['GIT_EXEC_PATH'] = str(bin_dir)
        with patch.dict(os.environ, found):
            git.push_branch(str(self.repo), 'origin', 'dev')  # no pack program named: uploads, then pushes
            self.assertEqual(self.programs_run(), ['git-lfs'])
            self.ran.unlink()
            sh(self.repo, 'config', 'remote.origin.uploadpack',
               str(self.program('upload.sh', 'exec git-upload-pack "$@"')))
            sh(self.repo, 'commit', '-q', '--allow-empty', '-m', 'more')
            with self.assertRaises(git.GitError):
                git.push_branch(str(self.repo), 'origin', 'dev')
            self.assertEqual(self.programs_run(), [])
            self.assertNotEqual(sh(self.remote, 'rev-parse', 'dev'), sh(self.repo, 'rev-parse', 'dev'))
            sh(self.repo, 'ls-remote', '--heads', '-q', 'origin')  # git's own: the setup is live
            self.assertIn('upload.sh', self.programs_run())

    def test_every_command_keeps_its_settings_in_its_children_on_windows(self):
        """Git for Windows removes from a child git the variables
        core.unsetenvvars names, which a repository could set to those that
        carry Imprint's settings."""
        self.assertIn('core.unsetenvvars=PERL5LIB', git_isolation.prefix(windows=False))
        with patch.object(git_isolation, 'no_hooks_file', return_value=self.root / 'none'):
            self.assertIn('core.unsetenvvars=PERL5LIB', git_isolation.prefix(windows=True))
        self.assertIn('-c core.unsetenvvars=PERL5LIB', git_isolation.local_receive_pack('/dev/null', '/srv/x.git'))


if __name__ == '__main__':
    unittest.main()
