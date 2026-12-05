"""Imprint's own git reads history as the remote has it and runs no hook a
repository's settings name (ADR 0349 and the record that amends it)."""

import hashlib
import json
import os
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import adr_landing, tasks
from imprint.dispatch import dispatched, folders, git, refguard, store, worktrees, wsl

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
        (self.repo / '.git' / 'info').mkdir(exist_ok=True)
        (self.repo / '.git' / 'info' / 'grafts').write_text(f'{self.c} {self.a} {self.b}\n')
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
        self.assertEqual(adr_landing.GIT, git.GIT)
        self.assertEqual(adr_landing.ENV, git.ENV)
        argv, options = adr_landing._plain(str(self.repo), 'status')
        self.assertEqual(argv[:len(git.GIT)], list(git.GIT))
        self.assertEqual(options['env']['GIT_GRAFT_FILE'], git.NO_GRAFTS)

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

    def test_a_push_runs_the_repositorys_own_hooks_not_the_ones_its_settings_name(self):
        bare = self.root / 'remote.git'
        _git(self.root, 'init', '-q', '--bare', str(bare))
        _git(self.repo, 'remote', 'add', 'origin', str(bare))
        marks = self.hooks('pre-push')

        git.push_branch(str(self.repo), 'origin', 'task')

        self.assertEqual(sorted(p.name for p in marks.iterdir()), ['own-pre-push'])
        self.assertEqual(_out('--git-dir', str(bare), 'rev-parse', 'task'), self.c)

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
        env = dispatched._env('default', 'run-1')
        self.assertEqual(env['GIT_GRAFT_FILE'], git.NO_GRAFTS)
        self.assertEqual(env['GIT_NO_REPLACE_OBJECTS'], '1')
        carried = wsl.launch_env(env)['WSLENV'].split(':')
        self.assertIn('GIT_GRAFT_FILE', carried)
        self.assertIn('GIT_NO_REPLACE_OBJECTS', carried)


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

    def test_a_fetch_records_the_tip_for_the_repository_its_worktrees_share(self):
        folder = folders.resolve('shop', 'default')
        tip, _ = git.base_tip(folder['path'], 'dev', refresh=True)
        repository = git.run(folder['path'], 'rev-parse', '--path-format=absolute', '--git-common-dir')
        self.assertEqual(store.fetched_tip(repository, 'origin', 'dev'), tip)


if __name__ == '__main__':
    unittest.main()
