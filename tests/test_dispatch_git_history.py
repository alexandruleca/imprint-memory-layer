"""Imprint's own git reads history as the remote has it and runs no hook or
fsmonitor program a repository's settings name (ADR 0349 and the records that amend it)."""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import adr_landing, config, git_isolation, tasks
from imprint.dispatch import dispatched, folders, git, guards, refguard, status, store, worktrees, wsl

from test_dispatch_deploy import DeployCase, _out
from test_dispatch_run import _git

WHO = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}


def _forge_parent(graph: Path, child: str, parent: str) -> None:
    """Rewrite ``child``'s first parent in a commit-graph file to ``parent``, with a valid checksum."""
    data = bytearray(graph.read_bytes())
    chunks = {}
    for index in range(data[6] + 1):
        name, offset = struct.unpack('>4sQ', data[8 + 12 * index:20 + 12 * index])
        chunks[name] = offset
    count = struct.unpack('>I', data[chunks[b'OIDF'] + 1020:chunks[b'OIDF'] + 1024])[0]
    oids = [bytes(data[chunks[b'OIDL'] + 20 * k:chunks[b'OIDL'] + 20 * k + 20]).hex() for k in range(count)]
    struct.pack_into('>I', data, chunks[b'CDAT'] + 36 * oids.index(child) + 20, oids.index(parent))
    data[-20:] = hashlib.sha1(bytes(data[:-20])).digest()
    graph.chmod(0o644)
    graph.write_bytes(bytes(data))


class HistoryTests(unittest.TestCase):
    """A repository where ``task`` branched from ``a`` and ``dev`` moved on to ``b``."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / 'repo'
        data = patch.object(config, 'get_data_dir', return_value=self.root / 'data')  # git-no-hooks-file, on Windows
        data.start()
        self.addCleanup(data.stop)
        env = patch.dict(os.environ, WHO)
        env.start()
        self.addCleanup(env.stop)
        _git(self.root, 'init', '-q', '-b', 'dev', str(self.repo))
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'a')
        self.a = _out('-C', str(self.repo), 'rev-parse', 'HEAD')
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'b')
        self.b = _out('-C', str(self.repo), 'rev-parse', 'HEAD')
        _git(self.repo, 'checkout', '-q', '-b', 'task', self.a)
        _git(self.repo, 'commit', '-q', '--allow-empty', '-m', 'c')
        self.c = _out('-C', str(self.repo), 'rev-parse', 'HEAD')

    def test_a_grafts_file_changes_no_ancestry_imprint_reads(self):
        grafts = self.repo / '.git' / 'info' / 'grafts'
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(f'{self.c} {self.a} {self.b}\n')
        # Both start with the fixture's grafts so only Imprint's own override can hide them.
        os.environ['GIT_GRAFT_FILE'] = str(grafts)  # setUp's patch.dict restores the runner's value
        # Plain git, even without replace refs, takes the grafts file's word.
        plain = subprocess.run(['git', '--no-replace-objects', '-C', str(self.repo), 'merge-base', '--is-ancestor',
                                self.b, self.c], capture_output=True)
        self.assertEqual(plain.returncode, 0)

        self.assertFalse(git.is_ancestor(str(self.repo), self.b, self.c))
        self.assertEqual(git.run(str(self.repo), 'rev-list', self.c).split(), [self.c, self.a])
        code, _, err = git.result(str(self.repo), 'log', '-1')
        self.assertEqual((code, err), (0, ''))  # and says nothing about the file

    def test_a_commit_graph_file_changes_no_history_imprint_reads(self):
        _git(self.repo, 'commit-graph', 'write', '--reachable')
        _forge_parent(self.repo / '.git' / 'objects' / 'info' / 'commit-graph', self.c, self.b)
        self.assertIn(self.b, _out('-C', str(self.repo), 'rev-list', self.c).split())  # plain git follows it

        self.assertEqual(git.run(str(self.repo), 'rev-list', self.c).split(), [self.c, self.a])

    def test_the_landing_scripts_git_reads_history_and_runs_hooks_as_imprints_does(self):
        argv, options = adr_landing._plain(str(self.repo), 'status')
        ours, our_options = git.command(str(self.repo), 'status')
        self.assertEqual(argv, ours)
        self.assertEqual(options['env']['GIT_GRAFT_FILE'], our_options['env']['GIT_GRAFT_FILE'])
        self.assertIn('core.fsmonitor=false', argv)

    def test_git_for_windows_settings_read_no_grafts_and_say_nothing(self):
        # Git for Windows reads /dev/null as NUL: an empty grafts file, as Linux git reads it.
        data = self.root / 'data'
        (self.repo / '.git' / 'info').mkdir(exist_ok=True)
        (self.repo / '.git' / 'info' / 'grafts').write_text(f'{self.c} {self.a} {self.b}\n')
        with patch.object(config, 'get_data_dir', return_value=data):
            argv = [*git_isolation.prefix(windows=True), '-C', str(self.repo)]
            environ = {**os.environ, **git_isolation.env(windows=True)}
        self.assertEqual(environ['GIT_GRAFT_FILE'], '/dev/null')
        self.assertIn(f'core.hooksPath={data / git_isolation.NO_HOOKS_FILE}', argv)
        self.assertEqual((data / git_isolation.NO_HOOKS_FILE).read_bytes(), b'')  # a file, made empty
        listed = subprocess.run([*argv, 'rev-list', self.c], capture_output=True, text=True, env=environ)
        self.assertEqual((listed.stdout.split(), listed.stderr), ([self.c, self.a], ''))
        ancestor = subprocess.run([*argv, 'merge-base', '--is-ancestor', self.b, self.c], env=environ)
        self.assertEqual(ancestor.returncode, 1)

    def test_on_windows_a_folder_in_place_of_the_no_hooks_file_stops_imprints_git(self):
        data = self.root / 'data'
        marks = self.hooks('post-checkout')
        planted = data / git_isolation.NO_HOOKS_FILE / 'post-checkout'
        planted.parent.mkdir(parents=True)
        planted.write_text(f'#!/bin/sh\ntouch "{(marks / "planted").as_posix()}"\n', newline='\n')
        planted.chmod(0o755)
        with patch.object(config, 'get_data_dir', return_value=data), \
                patch.object(git_isolation, 'windows_host', return_value=True), \
                self.assertRaisesRegex(git.GitError, 'must be a plain file'):
            git.run(str(self.repo), 'checkout', '-q', '--detach', self.b)
        self.assertEqual(list(marks.iterdir()), [])
        with patch.object(config, 'get_data_dir', return_value=data), \
                patch.object(adr_landing, '_command', adr_landing._plain), \
                patch.object(adr_landing, '_error', adr_landing.GitFailed), \
                patch.object(git_isolation, 'windows_host', return_value=True), \
                self.assertRaisesRegex(adr_landing.GitFailed, 'must be a plain file'):
            adr_landing._git(str(self.repo), 'status')

    def test_on_windows_a_program_imprints_git_starts_cannot_put_a_hook_where_it_looks(self):
        """git-lfs installs its hooks wherever core.hooksPath points each time
        its filter runs; the person's own filter here does the same. Under the
        file Imprint's git names nothing can be put, so the checkout runs no
        hook and the next command still runs."""
        data = self.root / 'data'
        marks = self.root / 'marks'
        marks.mkdir()
        hook = self.root / 'hook.sh'
        hook.write_text(f'#!/bin/sh\ntouch "{(marks / "post-checkout").as_posix()}"\n', newline='\n')
        installer = self.root / 'installer.sh'  # a smudge filter that installs a hook as git-lfs's does
        installer.write_text('#!/bin/sh\nhooks=$(git config core.hooksPath)\n'
                             f'mkdir -p "$hooks" 2>/dev/null && cp "{hook.as_posix()}" "$hooks/post-checkout" '
                             '2>/dev/null && chmod 755 "$hooks/post-checkout"\ncat\n', newline='\n')
        installer.chmod(0o755)
        (self.root / 'global').write_text(f'[filter "installs"]\n\tsmudge = {installer.as_posix()}\n')
        _git(self.repo, 'checkout', '-q', self.b)
        (self.repo / '.gitattributes').write_text('*.txt filter=installs\n')
        (self.repo / 'f.txt').write_text('content\n')
        _git(self.repo, 'add', '-A')
        _git(self.repo, 'commit', '-qm', 'filtered')
        filtered = _out('-C', str(self.repo), 'rev-parse', 'HEAD')
        _git(self.repo, 'checkout', '-q', self.a)
        old = data / 'git-no-hooks'  # earlier releases' folder, holding the hooks git-lfs put there
        old.mkdir(parents=True)
        (old / 'post-checkout').write_text(hook.read_text(), newline='\n')
        (old / 'post-checkout').chmod(0o755)
        with patch.dict(os.environ, {'GIT_CONFIG_GLOBAL': str(self.root / 'global')}):
            empty = self.root / 'empty-folder'  # the live control: a folder takes the hook, and git runs it
            empty.mkdir()
            _git(self.repo, '-c', f'core.hooksPath={empty}', 'checkout', '-q', '--detach', filtered)
            self.assertEqual([p.name for p in empty.iterdir()], ['post-checkout'])
            self.assertEqual([p.name for p in marks.iterdir()], ['post-checkout'])
            (marks / 'post-checkout').unlink()
            _git(self.repo, 'checkout', '-q', '--detach', self.a)
            (marks / 'post-checkout').unlink(missing_ok=True)
            with patch.object(config, 'get_data_dir', return_value=data), \
                    patch.object(git_isolation, 'windows_host', return_value=True):
                git.run(str(self.repo), 'checkout', '-q', '--detach', filtered)
                git.run(str(self.repo), 'worktree', 'add', '-q', '--detach', str(self.root / 'wt'), filtered)
                self.assertEqual(git.run(str(self.repo), 'rev-parse', 'HEAD'), filtered)  # still runs
        self.assertEqual((self.root / 'wt' / 'f.txt').read_text(), 'content\n')  # the filter ran
        self.assertEqual(list(marks.iterdir()), [])
        self.assertEqual((data / git_isolation.NO_HOOKS_FILE).read_bytes(), b'')

    def test_a_fsmonitor_the_repositorys_settings_name_never_runs(self):
        marks = self.root / 'marks'
        marks.mkdir()
        monitor = self.repo / 'monitor.sh'
        monitor.write_text(f'#!/bin/sh\ntouch "{(marks / "ran").as_posix()}"\nexit 1\n', newline='\n')
        monitor.chmod(0o755)
        # By its path with forward slashes: git runs it through sh, where a Windows
        # path's backslashes are escapes and plain git would never run it either.
        _git(self.repo, 'config', 'core.fsmonitor', monitor.as_posix())
        subprocess.run(['git', '-C', str(self.repo), 'status', '--short'], capture_output=True)
        self.assertTrue((marks / 'ran').exists())  # plain git runs it
        (marks / 'ran').unlink()

        git.run(str(self.repo), 'status', '--short')
        self.assertEqual(list(marks.iterdir()), [])

    def hooks(self, *names: str) -> Path:
        """A hook for each of ``names`` in the repository's own hooks folder and in a
        relative hooks path its settings name, each leaving a mark of where it ran."""
        marks = self.root / 'marks'
        marks.mkdir(exist_ok=True)
        for folder, where in ((self.repo / '.git' / 'hooks', 'own'), (self.repo / '.husky', 'settings')):
            folder.mkdir(exist_ok=True)
            for name in names:
                hook = folder / name
                hook.write_text(f'#!/bin/sh\ntouch "{(marks / f"{where}-{name}").as_posix()}"\n', newline='\n')
                hook.chmod(0o755)
        _git(self.repo, 'config', 'core.hooksPath', '.husky')
        return marks

    def test_imprints_merges_and_worktrees_run_no_hook(self):
        marks = self.hooks('post-merge', 'post-checkout')
        worktree = self.root / 'wt'
        git.run(str(self.repo), 'worktree', 'add', '--detach', str(worktree), self.b)
        (worktree / '.husky').mkdir()
        for name in ('post-merge', 'post-checkout'):  # the checkout's own copy, as a branch would carry it
            (worktree / '.husky' / name).write_text((self.repo / '.husky' / name).read_text(), newline='\n')
            (worktree / '.husky' / name).chmod(0o755)
        git.run(str(worktree), 'merge', '--no-ff', '--no-edit', self.c)

        self.assertEqual(sorted(p.name for p in marks.iterdir()), [])

    def test_imprint_push_uses_the_no_hooks_path(self):
        bare = self.root / 'remote.git'
        _git(self.root, 'init', '-q', '--bare', str(bare))
        _git(self.repo, 'remote', 'add', 'origin', str(bare))

        with patch.object(git, 'command', wraps=git.command) as command:
            git.push_branch(str(self.repo), 'origin', 'task')

        push_args, push_options = next((call.args, call.kwargs) for call in command.call_args_list
                                       if git_isolation.subcommand(call.args[1:]) == 'push')
        argv, _ = git.command(*push_args, **push_options)
        hooks_paths = [arg for arg in argv if arg.startswith('core.hooksPath=')]
        expected = git_isolation.no_hooks_file() if git_isolation.windows_host() else git_isolation.POSIX_NO_HOOKS
        self.assertEqual(hooks_paths, [f'core.hooksPath={expected}'])
        self.assertEqual(_out('--git-dir', str(bare), 'rev-parse', 'task'), self.c)

        marks = self.hooks('pre-push')
        _git(self.repo, 'push', 'origin', 'task:person')
        self.assertEqual(sorted(p.name for p in marks.iterdir()), ['settings-pre-push'])

    @unittest.skipUnless(shutil.which('git-lfs'), 'Git LFS is required for a real upload')
    def test_imprint_uploads_lfs_objects_before_publishing_the_ref(self):
        bare = self.root / 'remote.git'
        _git(self.root, 'init', '-q', '--bare', str(bare))
        _git(self.repo, 'remote', 'add', 'origin', bare.as_uri())
        _git(self.repo, 'lfs', 'install', '--local', '--skip-repo')
        _git(self.repo, 'lfs', 'track', '*.bin')
        payload = b'large-file contents'
        (self.repo / 'asset.bin').write_bytes(payload)
        _git(self.repo, 'add', '.gitattributes', 'asset.bin')
        _git(self.repo, 'commit', '-qm', 'track an LFS object')
        digest = hashlib.sha256(payload).hexdigest()
        object_path = Path('lfs', 'objects', digest[:2], digest[2:4], digest)
        local_object = self.repo / '.git' / object_path
        local_object.unlink()

        with self.assertRaises(git.GitError):
            git.push_branch(str(self.repo), 'origin', 'task')
        self.assertFalse((bare / 'refs' / 'heads' / 'task').exists())

        local_object.write_bytes(payload)
        _git(self.repo, 'config', 'lfs.standalonetransferagent', 'test-adapter')
        with self.assertRaisesRegex(git.GitError, 'custom transfers or extensions'):
            git.push_branch(str(self.repo), 'origin', 'task')
        self.assertFalse((bare / 'refs' / 'heads' / 'task').exists())
        _git(self.repo, 'config', '--unset', 'lfs.standalonetransferagent')

        linked = self.root / 'linked'
        git.run(str(self.repo), 'worktree', 'add', '--detach', str(linked), 'task')
        git.push_branch(str(linked), 'origin', 'task')
        self.assertEqual((bare / object_path).read_bytes(), payload)
        self.assertEqual(_out('--git-dir', str(bare), 'rev-parse', 'task'),
                         _out('-C', str(self.repo), 'rev-parse', 'task'))

    def test_refguard_names_a_grafts_file_a_run_wrote_and_its_removal(self):
        before = json.dumps(refguard.snapshot(str(self.repo)))
        grafts = self.repo / '.git' / 'info' / 'grafts'
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_text(f'{self.c} {self.a} {self.b}\n')
        self.assertEqual(refguard.check(before), ["the repository's grafts file (info/grafts) was created"])
        written = json.dumps(refguard.snapshot(str(self.repo)))
        grafts.write_text(f'{self.c} {self.b}\n')
        self.assertEqual(refguard.check(written), ["the repository's grafts file (info/grafts) was changed"])
        grafts.unlink()
        self.assertEqual(refguard.check(written), ["the repository's grafts file (info/grafts) was deleted"])
        self.assertEqual(refguard.check(before), [])
        # A record an earlier build made has no grafts entry: nothing to compare it with.
        earlier = json.loads(before)
        del earlier['grafts']
        grafts.write_text(f'{self.c} {self.b}\n')
        self.assertEqual(refguard.check(json.dumps(earlier)), [])


class SessionEnvironmentTests(unittest.TestCase):
    def test_a_dispatched_session_reads_no_grafts_natively_and_through_wsl(self):
        for distro in (None, 'Ubuntu'):
            with patch.object(git_isolation, 'windows_host', return_value=False):  # Windows: the test below
                env = dispatched._env('default', 'run-1', distro)
            self.assertEqual(env['GIT_GRAFT_FILE'], git_isolation.POSIX_NO_GRAFTS)
            self.assertEqual(env['GIT_NO_REPLACE_OBJECTS'], '1')
        carried = wsl.launch_env(env)['WSLENV'].split(':')
        self.assertIn('GIT_GRAFT_FILE/u', carried)  # into the distribution, never back to Windows
        self.assertIn('GIT_NO_REPLACE_OBJECTS', carried)

    def test_a_session_on_windows_reads_its_grafts_from_nul_and_keeps_its_own_git_settings(self):
        added = git_isolation.session_env({'GIT_CONFIG_COUNT': '2'}, windows=True)
        self.assertEqual(added, {'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_GRAFT_FILE': '/dev/null', 'GIT_CONFIG_COUNT': '3',
                                 'GIT_CONFIG_KEY_2': 'advice.graftFileDeprecated', 'GIT_CONFIG_VALUE_2': 'false'})
        self.assertEqual(git_isolation.session_env({}, windows=False),
                         {'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_GRAFT_FILE': git_isolation.POSIX_NO_GRAFTS})


class FailedFetchTests(DeployCase):
    """A failed fetch starts work from the remote's tip as Imprint last fetched it."""

    def forge_remote_tracking_dev(self) -> str:
        forged = _out('-C', str(self.repo), 'commit-tree', 'dev^{tree}', '-p', 'dev', '-m', 'not reviewed')
        _git(self.repo, 'update-ref', 'refs/remotes/origin/dev', forged)
        return forged

    def test_a_remote_tracking_ref_moved_while_the_fetch_fails_is_never_a_start(self):
        folder = folders.resolve('shop', 'default')
        fetched, error = git.base_tip(folder['path'], 'dev', refresh=True)  # Imprint's own fetch
        self.assertIsNone(error)
        forged = self.forge_remote_tracking_dev()
        _git(self.repo, 'checkout', '-q', '-b', 'elsewhere')  # dev is not checked out here
        folder = folders.resolve('shop', 'default')

        with patch.object(git, 'fetch_branch', side_effect=git.GitError('the remote did not answer')):
            tip, error = git.base_tip(folder['path'], 'dev', refresh=True)
            prepared = worktrees.prepare(folder, self.task, tasks.get(self.task)['title'], base='dev')

        self.assertEqual(tip, fetched)
        self.assertIn('did not answer', error)
        self.assertEqual(git.run(prepared['path'], 'rev-parse', 'HEAD'), fetched)
        self.assertNotEqual(fetched, forged)

    def test_without_a_fetch_of_its_own_a_failed_fetch_starts_nothing(self):
        folder = folders.resolve('shop', 'default')
        self.forge_remote_tracking_dev()
        with patch.object(git, 'fetch_branch', side_effect=git.GitError('the remote did not answer')), \
                self.assertRaisesRegex(git.GitError, 'has not fetched it here before') as raised:
            git.base_tip(folder['path'], 'dev', refresh=True)
        self.assertEqual(raised.exception.fetch_error, 'the remote did not answer')

    def test_the_tip_is_the_one_the_fetch_wrote_not_the_ref_read_after_it(self):
        folder = folders.resolve('shop', 'default')
        fetched = git.fetch_branch(folder['path'], 'origin', 'dev')
        self.assertEqual(fetched, _out('--git-dir', str(self.bare), 'rev-parse', 'dev'))
        self.assertEqual(git.fetch_branch(folder['path'], 'origin', 'dev'), fetched)  # up to date: still reported
        forged = self.forge_remote_tracking_dev()
        with patch.object(git, 'fetch_branch', return_value=fetched):  # the ref moves between the fetch and the read
            tip, error = git.base_tip(folder['path'], 'dev', refresh=True)
        self.assertEqual((tip, error), (fetched, None))
        self.assertNotEqual(tip, forged)

    def test_a_git_without_the_fetch_report_reads_the_ref(self):
        folder = folders.resolve('shop', 'default')
        real = git.result

        def without_porcelain(path, *args, **options):
            if args[:2] == ('fetch', '--porcelain'):
                return 129, '', "error: unknown option `porcelain'"
            return real(path, *args, **options)

        with patch.object(git, 'result', side_effect=without_porcelain):
            self.assertIsNone(git.fetch_branch(folder['path'], 'origin', 'dev'))
            tip, error = git.base_tip(folder['path'], 'dev', refresh=True)
        self.assertEqual((tip, error), (_out('--git-dir', str(self.bare), 'rev-parse', 'dev'), None))

    def test_a_base_never_fetched_here_that_cannot_be_fetched_claims_nothing(self):
        _git(self.repo, 'checkout', '-q', '-b', 'elsewhere')  # its base is not checked out: the fetch is the start
        with patch.object(git, 'fetch_branch', side_effect=git.GitError('the remote did not answer')), \
                self.assertRaisesRegex(git.NeverFetched, 'did not answer'):
            dispatched.start(self.task)
        self.assertEqual(store.recent(1), [])
        self.assertNotIn('claimed', [event['kind'] for event in tasks.history(self.task)])
        self.assertEqual(guards.failures_in_a_row(), 0)

    def test_passes_while_the_base_cannot_be_fetched_claim_nothing_and_fetch_it_once(self):
        _git(self.repo, 'checkout', '-q', '-b', 'elsewhere')
        others = [tasks.create(f'Other {n}', project='shop', status='ready', acceptance=['ok'])['id'] for n in range(2)]
        status.set_roles('default', {'work'})
        store.switch('default', True)
        fetches = []

        def unreachable(*args, **kwargs):
            fetches.append(args)
            raise git.GitError('the remote did not answer')

        with patch.object(git, 'fetch_branch', side_effect=unreachable):
            for _ in range(3):
                self.assertIsNone(self.dispatcher.dispatch())
        self.assertEqual(len(fetches), 1)  # one fetch for the base, not one a Task a pass
        for task in (self.task, *others):
            self.assertNotIn('claimed', [event['kind'] for event in tasks.history(task)])
            self.assertIn('has not fetched it here before', self.dispatcher._pass_over_reasons['default', task][1])
        self.assertEqual(store.recent(5), [])

        # Once the wait is over the base is fetched again, and a fetch that works starts the work.
        for key, (at, never) in list(git._never_fetched.items()):
            git._never_fetched[key] = at - git.NEVER_FETCHED_RETRY, never
        self.dispatcher.dispatch()
        self.assertEqual(git._never_fetched, {})
        self.assertIn('claimed', [event['kind'] for task in (self.task, *others) for event in tasks.history(task)])

    def test_a_base_that_stops_answering_after_the_claim_is_passed_over_not_failed(self):
        never = git.NeverFetched('could not fetch dev from origin (the remote did not answer), '
                                 'and Istaryo has not fetched it here before to start from', 'the remote did not answer')
        with patch.object(worktrees, 'prepare', side_effect=never), \
                self.assertRaisesRegex(dispatched.NowhereToStart, 'did not answer'):
            dispatched.start(self.task)
        [run] = store.recent(1)
        self.assertEqual(run['outcome'], 'stopped')
        self.assertIsNone(run['pid'])
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertIsNone(tasks.get(self.task)['holder'])

    def test_a_fetch_records_the_tip_for_the_repository_its_worktrees_share(self):
        folder = folders.resolve('shop', 'default')
        tip, _ = git.base_tip(folder['path'], 'dev', refresh=True)
        repository = git.run(folder['path'], 'rev-parse', '--path-format=absolute', '--git-common-dir')
        self.assertEqual(store.fetched_tip(repository, 'origin', 'dev'), tip)


if __name__ == '__main__':
    unittest.main()
