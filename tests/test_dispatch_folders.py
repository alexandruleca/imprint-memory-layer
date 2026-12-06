"""Where a project lives on this device, for the Dispatcher (ADR 0220)."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, git_isolation, tasks, workspace_policy
from imprint.dispatch import folders, git


def _git(folder, *args):
    subprocess.run(['git', '-C', str(folder), *args], check=True, capture_output=True,
                   env={**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t',
                        'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'})


def _repository(folder, branch='dev'):
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, 'init', '-q', '-b', branch)
    (folder / 'README.md').write_text('x\n')
    _git(folder, 'add', 'README.md')
    _git(folder, 'commit', '-q', '-m', 'first')
    return folder


class FolderCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        data = self.root / 'data'
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(data), 'IMPRINT_WORKSPACE': 'default'})
        env.start()
        self.addCleanup(env.stop)
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        session = patch.object(agent_activity, '_session_id', None)
        session.start()
        self.addCleanup(session.stop)


class ResolveTests(FolderCase):
    def test_importing_dispatcher_does_not_load_the_vector_store(self):
        code = '''
import sys
import imprint.dispatch.loop

loaded = {'qdrant_client', 'imprint.vectorstore'} & sys.modules.keys()
if loaded:
    raise SystemExit('Unexpected Dispatcher imports: ' + ', '.join(sorted(loaded)))
'''
        result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_mapped_project_resolves_to_its_folder_and_checked_out_branch(self):
        repo = _repository(self.root / 'elsewhere' / 'shop', branch='dev')
        workspace_policy.map_project('shop', str(repo))

        found = folders.resolve('shop')

        self.assertTrue(found['ok'], found)
        self.assertEqual(Path(found['path']), repo.resolve())
        self.assertEqual((found['source'], found['branch'], found['subfolder'], found['distro']),
                         ('mapping', 'dev', '', None))
        self.assertEqual(Path(found['repository']), repo.resolve())
        self.assertRegex(found['commit'], r'^[0-9a-f]{40}$')

    def test_a_mapped_folder_inside_a_repository_names_its_place_in_it(self):
        repo = _repository(self.root / 'mono')
        package = repo / 'packages' / 'api'
        package.mkdir(parents=True)
        workspace_policy.map_project('api', str(package))

        found = folders.resolve('api')

        self.assertTrue(found['ok'], found)
        self.assertEqual(found['subfolder'], 'packages/api')
        self.assertEqual(Path(found['repository']), repo.resolve())

    def test_a_detached_head_has_no_branch_but_its_commit(self):
        repo = _repository(self.root / 'detached')
        commit = subprocess.run(['git', '-C', str(repo), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
        _git(repo, 'checkout', '-q', '--detach')
        workspace_policy.map_project('detached', str(repo))

        found = folders.resolve('detached')

        self.assertEqual((found['branch'], found['commit']), (None, commit))

    def test_without_a_mapping_the_most_recent_session_in_the_project_gives_the_folder(self):
        older = _repository(self.root / 'home' / 'user' / 'code' / 'old-copy' / 'shop')
        newer = _repository(self.root / 'home' / 'user' / 'code' / 'shop')
        named = {str(older): 'shop', str(newer): 'shop'}
        agent_activity.start_session(str(older), 'default')
        agent_activity.start_session(str(self.root), 'default')  # another project
        agent_activity.start_session(str(newer), 'default')
        with patch.object(folders, 'derive_project', side_effect=lambda cwd: named.get(cwd, 'other')):
            found = folders.resolve('shop')

        self.assertTrue(found['ok'], found)
        self.assertEqual((found['path'], found['source']), (str(newer), 'session'))

    def test_a_session_folder_that_is_gone_is_passed_over(self):
        kept = _repository(self.root / 'kept')
        agent_activity.start_session(str(kept), 'default')
        agent_activity.start_session(str(self.root / 'deleted'), 'default')
        with patch.object(folders, 'derive_project', return_value='shop'):
            found = folders.resolve('shop')

        self.assertEqual(found['path'], str(kept))

    def test_a_project_with_no_folder_is_unavailable_and_says_how_to_map_one(self):
        found = folders.resolve('nowhere')

        self.assertFalse(found['ok'])
        self.assertIsNone(found['path'])
        self.assertIn('imprint workspace map nowhere <dir>', found['reason'])

    def test_a_folder_outside_any_git_repository_is_unavailable_with_the_reason(self):
        plain = self.root / 'plain'
        plain.mkdir()
        workspace_policy.map_project('plain', str(plain))
        ceiling = patch.dict(os.environ, {'GIT_CEILING_DIRECTORIES': str(self.root)})
        with ceiling:
            found = folders.resolve('plain')

        self.assertFalse(found['ok'])
        self.assertEqual((Path(found['path']), found['source']), (plain.resolve(), 'mapping'))
        self.assertIn('not in a git repository', found['reason'])


def _commit_of(folder, rev='HEAD'):
    return subprocess.run(['git', '-C', str(folder), 'rev-parse', rev], capture_output=True, text=True,
                          check=True).stdout.strip()


class ReuseTests(FolderCase):
    """A read that only shows where projects live reuses a young resolution (T-r2w21)."""

    def setUp(self):
        super().setUp()
        folders.forget()
        self.addCleanup(folders.forget)
        self.repo = _repository(self.root / 'elsewhere' / 'shop')
        workspace_policy.map_project('shop', str(self.repo))

    def test_within_reuse_a_resolution_asks_git_once_and_outside_it_every_time(self):
        with patch.object(git, 'run', wraps=git.run) as asked:
            with folders.reuse(30):
                first = folders.resolve('shop')
                again = folders.resolve('shop')
            self.assertEqual(first, again)
            self.assertEqual(asked.call_count, 1)
            folders.resolve('shop')  # a start: always asks
            self.assertEqual(asked.call_count, 2)
            with folders.reuse(30):
                folders.resolve('shop')  # the start's answer is young enough
            self.assertEqual(asked.call_count, 2)

    def test_an_answer_older_than_reuse_allows_is_asked_again(self):
        with folders.reuse(30):
            folders.resolve('shop')
        with patch.object(git, 'run', wraps=git.run) as asked, \
                patch.object(folders.time, 'monotonic', return_value=folders.time.monotonic() + 31):
            with folders.reuse(30):
                folders.resolve('shop')
        self.assertEqual(asked.call_count, 1)

    def test_a_session_folders_project_is_named_once_while_it_is_young(self):
        with patch.object(folders, 'derive_project', return_value='shop') as named:
            for _ in range(3):
                self.assertEqual(folders._session_project(str(self.repo)), 'shop')
        self.assertEqual(named.call_count, 1)


class LinkedWorktreeTests(FolderCase):
    """A project's folder is its repository's main checkout, never an agent's worktree (ADR 0268)."""

    def setUp(self):
        super().setUp()
        self.main = _repository(self.root / 'home' / 'me' / 'code' / 'shop', branch='dev')
        self.named = {}
        derive = patch.object(folders, 'derive_project', side_effect=lambda cwd: self.named.get(cwd, 'other'))
        derive.start()
        self.addCleanup(derive.stop)

    def _worktree(self, path, branch):
        path.parent.mkdir(parents=True, exist_ok=True)
        _git(self.main, 'worktree', 'add', '-q', '-b', branch, str(path))
        (path / 'task.txt').write_text('task\n')
        _git(path, 'add', 'task.txt')
        _git(path, 'commit', '-q', '-m', 'task work')
        return path

    def _session(self, folder):
        self.named[str(folder)] = 'shop'
        agent_activity.start_session(str(folder), 'default')

    def assert_main_checkout(self, found, path=None, subfolder=''):
        self.assertTrue(found['ok'], found)
        self.assertEqual(Path(found['path']).resolve(), (path or self.main).resolve())
        self.assertEqual(Path(found['repository']).resolve(), self.main.resolve())
        self.assertEqual((found['branch'], found['commit'], found['subfolder'], found['distro']),
                         ('dev', _commit_of(self.main), subfolder, None))

    def test_a_dispatcher_worktree_session_gives_the_main_checkout(self):
        worktree = self._worktree(self.root / 'home' / 'me' / '.imprint' / 'worktrees' / 'shop' / 'T-mefdy',
                                  'task/mefdy-banner')
        self._session(worktree)

        found = folders.resolve('shop')

        self.assertEqual(found['source'], 'session')
        self.assert_main_checkout(found)

    def test_a_claude_code_subagent_worktree_session_gives_the_main_checkout(self):
        worktree = self._worktree(self.main / '.claude' / 'worktrees' / 'agent-1', 'worktree-agent-1')
        self._session(worktree)

        self.assert_main_checkout(folders.resolve('shop'))

    def test_an_older_session_in_the_project_wins_over_a_newer_agent_worktree(self):
        other = _repository(self.root / 'elsewhere' / 'shop-copy')
        self._session(other)
        self._session(self._worktree(self.root / 'home' / 'me' / '.imprint' / 'worktrees' / 'shop' / 'T-one',
                                     'task/one-x'))
        self._session(self._worktree(self.main / '.claude' / 'worktrees' / 'agent-2', 'worktree-agent-2'))

        found = folders.resolve('shop')

        # The repository as git reports it: forward slashes on Windows, the real path on macOS.
        self.assertEqual((found['path'], found['source'], Path(found['repository']).resolve()),
                         (str(other), 'session', other.resolve()))

    def test_a_mapped_linked_worktree_gives_the_main_checkout_at_the_same_subfolder(self):
        package = self.main / 'packages' / 'api'
        package.mkdir(parents=True)
        (package / 'api.txt').write_text('api\n')
        _git(self.main, 'add', '.')
        _git(self.main, 'commit', '-q', '-m', 'api')
        worktree = self._worktree(self.root / 'linked' / 'shop-feature', 'feature')
        workspace_policy.map_project('shop', str(worktree / 'packages' / 'api'))

        found = folders.resolve('shop')

        self.assertEqual(found['source'], 'mapping')
        self.assert_main_checkout(found, path=package, subfolder='packages/api')

    def test_a_plain_checkout_is_unchanged(self):
        self._session(self.main)

        found = folders.resolve('shop')

        self.assertEqual(found['path'], str(self.main))
        self.assert_main_checkout(found)

    def test_a_linked_worktree_whose_main_worktree_is_gone_resolves_as_before(self):
        git_dir = self.root / 'git-store' / 'gone.git'
        main = self.root / 'gone-main'
        main.mkdir()
        git_dir.parent.mkdir()
        _git(main, 'init', '-q', '-b', 'dev', f'--separate-git-dir={git_dir}')
        (main / 'README.md').write_text('x\n')
        _git(main, 'add', 'README.md')
        _git(main, 'commit', '-q', '-m', 'first')
        worktree = self.root / 'home' / 'me' / '.imprint' / 'worktrees' / 'gone' / 'T-gone1'
        worktree.parent.mkdir(parents=True)
        _git(main, 'worktree', 'add', '-q', '-b', 'task/gone1-x', str(worktree))
        for item in sorted(main.rglob('*'), reverse=True):
            item.rmdir() if item.is_dir() else item.unlink()
        main.rmdir()
        self.named[str(worktree)] = 'gone'
        agent_activity.start_session(str(worktree), 'default')

        found = folders.resolve('gone')

        self.assertTrue(found['ok'], found)
        self.assertEqual((found['path'], found['branch'], found['commit']),
                         (str(worktree), 'task/gone1-x', _commit_of(worktree)))
        self.assertEqual(Path(found['repository']).resolve(), worktree.resolve())

    def test_a_worktree_of_a_bare_repository_resolves_as_before(self):
        bare = self.root / 'bare.git'
        _git(self.main, 'clone', '-q', '--bare', str(self.main), str(bare))
        worktree = self.root / 'from-bare'
        _git(bare, 'worktree', 'add', '-q', str(worktree), 'dev')
        workspace_policy.map_project('bare', str(worktree))

        found = folders.resolve('bare')

        self.assertTrue(found['ok'], found)
        self.assertEqual((Path(found['path']).resolve(), found['branch']), (worktree.resolve(), 'dev'))

    def test_agent_worktree_folders_are_recognised_with_either_separator(self):
        for folder in ('/home/me/.imprint/worktrees/shop/T-abcde',
                       '\\\\wsl.localhost\\Ubuntu\\home\\me\\.imprint\\worktrees\\shop\\T-abcde.refine',
                       'C:\\Users\\me\\.imprint\\worktrees\\shop\\T-abcde',
                       '/home/me/code/shop/.claude/worktrees/agent-1/packages/api'):
            self.assertTrue(folders._agent_worktree(folder), folder)
        for folder in ('/home/me/code/shop', '/home/me/.imprint/projects/shop', '/home/me/worktrees/shop',
                       'C:\\Users\\me\\.claude\\projects'):
            self.assertFalse(folders._agent_worktree(folder), folder)


class WslLinkedWorktreeTests(unittest.TestCase):
    """On a Windows runtime, a WSL worktree's main checkout is found by the distribution's git."""

    WORKTREE = '\\\\wsl.localhost\\Ubuntu-26.04\\home\\alexa\\.imprint\\worktrees\\gdpr-web-compliance\\T-mefdy'
    MAIN = '\\\\wsl.localhost\\Ubuntu-26.04\\home\\alexa\\code\\gdpr-web-compliance'

    def test_a_wsl_dispatcher_worktree_gives_the_main_checkout_as_its_unc_path(self):
        answers = {
            'rev-parse': '\n'.join([
                '/home/alexa/.imprint/worktrees/gdpr-web-compliance/T-mefdy', '',
                '/home/alexa/code/gdpr-web-compliance/.git/worktrees/T-mefdy',
                '/home/alexa/code/gdpr-web-compliance/.git',
                'a' * 40, 'task/mefdy-decide-should-the-banner-run-under']),
            'worktree': '\n'.join([
                'worktree /home/alexa/code/gdpr-web-compliance', 'HEAD ' + 'b' * 40, 'branch refs/heads/main', '',
                'worktree /home/alexa/.imprint/worktrees/gdpr-web-compliance/T-mefdy', 'HEAD ' + 'a' * 40,
                'branch refs/heads/task/mefdy-decide-should-the-banner-run-under', '']),
        }
        calls = []

        def run(path, *args, **_):
            calls.append((path, args[0]))
            return answers[args[0]]

        with patch.object(sys, 'platform', 'win32'), \
             patch.object(workspace_policy, 'project_root', return_value=None), \
             patch.object(folders, '_from_sessions', return_value=self.WORKTREE), \
             patch.object(folders.os.path, 'isdir', side_effect=lambda p: p in (self.WORKTREE, self.MAIN)), \
             patch.object(git, 'run', side_effect=run):
            found = folders.resolve('gdpr-web-compliance')

        self.assertEqual(found, {'project': 'gdpr-web-compliance', 'ok': True, 'path': self.MAIN, 'source': 'session',
                                 'distro': 'Ubuntu-26.04', 'repository': '/home/alexa/code/gdpr-web-compliance',
                                 'subfolder': '', 'branch': 'main', 'commit': 'b' * 40,
                                 'git_dir': '/home/alexa/code/gdpr-web-compliance/.git'})
        # git.run runs both inside the distribution: see GitWhereTheFolderLivesTests.
        self.assertEqual(calls, [(self.WORKTREE, 'rev-parse'), (self.WORKTREE, 'worktree')])

    def test_a_wsl_main_checkout_this_runtime_cannot_open_keeps_the_worktree(self):
        answers = {
            'rev-parse': '\n'.join([
                '/home/alexa/.imprint/worktrees/gdpr-web-compliance/T-mefdy', '',
                '/home/alexa/code/gdpr-web-compliance/.git/worktrees/T-mefdy',
                '/home/alexa/code/gdpr-web-compliance/.git', 'a' * 40, 'task/mefdy-x']),
            'worktree': 'worktree /home/alexa/code/gdpr-web-compliance\nHEAD ' + 'b' * 40 + '\nbranch refs/heads/main\n',
        }
        with patch.object(sys, 'platform', 'win32'), \
             patch.object(workspace_policy, 'project_root', return_value=self.WORKTREE), \
             patch.object(folders.os.path, 'isdir', side_effect=lambda p: p == self.WORKTREE), \
             patch.object(git, 'run', side_effect=lambda path, *args, **_: answers[args[0]]):
            found = folders.resolve('gdpr-web-compliance')

        self.assertEqual((found['ok'], found['path'], found['source'], found['branch'], found['commit']),
                         (True, self.WORKTREE, 'mapping', 'task/mefdy-x', 'a' * 40))


class OpenProjectsTests(FolderCase):
    def test_projects_of_open_tasks_are_listed_with_their_folders(self):
        repo = _repository(self.root / 'shop')
        workspace_policy.map_project('shop', str(repo))
        tasks.create('Fix totals', project='shop', status='ready', acceptance=['totals add up'])
        tasks.create('Someday', project='attic')  # Backlog: not open to the Dispatcher
        tasks.create('Review me', project='nowhere', status='ready', acceptance=['ok'])

        listed = {entry['project']: entry for entry in folders.open_projects()}

        self.assertEqual(set(listed), {'shop', 'nowhere'})
        self.assertTrue(listed['shop']['ok'])
        self.assertFalse(listed['nowhere']['ok'])


class GitWhereTheFolderLivesTests(unittest.TestCase):
    def test_a_wsl_folder_on_a_windows_runtime_runs_git_inside_its_distribution(self):
        # The worktree-link check reads the folder, which only a Windows host with that distribution has.
        with patch.object(sys, 'platform', 'win32'), patch.object(git, '_linked_worktree', return_value=None), \
             patch.object(git.subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True):
            argv, options = git.command('\\\\wsl.localhost\\Ubuntu-26.04\\home\\me\\code\\shop', 'status')

        # Inside the distribution too, Imprint's git reads history as the remote has it and runs no hook.
        self.assertEqual(argv, ['wsl.exe', '-d', 'Ubuntu-26.04', '--exec', 'env', 'GIT_GRAFT_FILE=/dev/null/no-grafts',
                                'GIT_ALLOW_PROTOCOL=https:http:ssh:file',
                                'git', '--no-replace-objects', '-c', 'core.commitGraph=false', '-c', 'core.fsmonitor=false',
                                '-c', 'submodule.recurse=false', '-c', 'alias.remote-file=', '-c', 'alias.remote-ssh=',
                                '-c', 'alias.remote-http=', '-c', 'alias.remote-https=',
                                '-c', 'core.unsetenvvars=PERL5LIB', '-c', 'core.hooksPath=/dev/null',
                                *git_isolation.HOOK_EVENTS_OFF, '-C', '/home/me/code/shop', 'status'])
        self.assertEqual(options['env']['WSL_UTF8'], '1')
        self.assertEqual(options['creationflags'], 0x08000000)

    def test_a_native_folder_runs_git_on_it(self):
        with patch.object(git_isolation, 'windows_host', return_value=False):  # Git for Windows: its own settings
            argv, options = git.command('/home/me/code/shop', 'status')
        self.assertEqual(argv, ['git', '--no-replace-objects', '-c', 'core.commitGraph=false', '-c', 'core.fsmonitor=false',
                                '-c', 'submodule.recurse=false', '-c', 'alias.remote-file=', '-c', 'alias.remote-ssh=',
                                '-c', 'alias.remote-http=', '-c', 'alias.remote-https=',
                                '-c', 'core.unsetenvvars=PERL5LIB', '-c', 'core.hooksPath=/dev/null',
                                *git_isolation.HOOK_EVENTS_OFF, '-C', '/home/me/code/shop', 'status'])
        self.assertEqual(options['env']['GIT_GRAFT_FILE'], '/dev/null/no-grafts')

    def test_git_failures_raise_with_the_last_line_of_its_error(self):
        with tempfile.TemporaryDirectory() as plain, \
             patch.dict(os.environ, {'GIT_CEILING_DIRECTORIES': os.path.dirname(plain)}):
            with self.assertRaises(git.GitError) as raised:
                git.run(plain, 'rev-parse', 'HEAD')
        self.assertIn('not a git repository', str(raised.exception))


if __name__ == '__main__':
    unittest.main()
