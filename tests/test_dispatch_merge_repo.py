"""Deploy and Land merge in a repository of Imprint's own, whose objects all
came through index-pack, never in the project's shared object store
(ADR 0395)."""

import os
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

from imprint import config, git_isolation
from imprint.dispatch import deploy, git, merge_repo

WHO = {'GIT_AUTHOR_NAME': 'Person', 'GIT_AUTHOR_EMAIL': 'person@example.invalid',
       'GIT_COMMITTER_NAME': 'Person', 'GIT_COMMITTER_EMAIL': 'person@example.invalid'}
POISON = 'NOT WHAT THE REVIEW SAW'


def sh(folder, *args, check=True):
    return subprocess.run(['git', '-C', str(folder), *args], check=check, capture_output=True, text=True,
                          env={**os.environ, **WHO}).stdout.strip()


class MergeRepoTests(unittest.TestCase):
    """``repo`` pushes to the bare ``remote.git``. ``task`` changes line 2 of
    f.txt and ``dev`` line 7, so landing ``task`` needs a content merge. f.txt
    has LF line ends on every host, as the rewritten blob of ``poison`` has."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / 'home'
        self.home.mkdir()
        # windows_host stays the host's own: on Windows, Git for Windows reads
        # the remote's drive letter as a path on this machine, as Imprint's
        # push route does.
        for patcher in (patch.dict(os.environ, {**WHO, 'HOME': str(self.home), 'USERPROFILE': str(self.home),
                                                'GIT_CONFIG_GLOBAL': str(self.root / 'global'),
                                                'GIT_CONFIG_NOSYSTEM': '1'}),
                        patch.object(config, 'get_data_dir', return_value=self.root / 'data')):
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.root / 'global').write_text('')
        self.remote = self.root / 'remote.git'
        sh(self.root, 'init', '-q', '--bare', '-b', 'dev', str(self.remote))
        self.repo = self.root / 'repo'
        sh(self.root, 'init', '-q', '-b', 'dev', str(self.repo))
        (self.repo / 'f.txt').write_text('1\n2\n3\n4\n5\n6\n7\n', newline='\n')
        sh(self.repo, 'add', 'f.txt')
        sh(self.repo, 'commit', '-qm', 'base')
        sh(self.repo, 'remote', 'add', 'origin', str(self.remote))
        sh(self.repo, 'checkout', '-qb', 'task/abcde-work')
        (self.repo / 'f.txt').write_text('1\nreviewed\n3\n4\n5\n6\n7\n', newline='\n')
        sh(self.repo, 'commit', '-qam', 'task')
        self.work = sh(self.repo, 'rev-parse', 'HEAD')
        sh(self.repo, 'push', '-q', 'origin', 'task/abcde-work')  # as a Task reaching Review is
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'f.txt').write_text('1\n2\n3\n4\n5\n6\nbase moved\n', newline='\n')
        sh(self.repo, 'commit', '-qam', 'dev moves on')
        sh(self.repo, 'push', '-q', 'origin', 'dev')
        sh(self.repo, 'fetch', '-q', 'origin')
        self.target = sh(self.repo, 'rev-parse', 'refs/remotes/origin/dev')
        self.folder = {'path': str(self.repo), 'git_dir': str(self.repo / '.git'), 'project': 'shop'}

    def poison(self, blob: str) -> None:
        """Rewrite the stored object ``blob`` in place, keeping its id, as a
        session that can write the object store could."""
        stored = self.repo / '.git' / 'objects' / blob[:2] / blob[2:]
        content = f'1\n{POISON}\n3\n4\n5\n6\n7\n'.encode()
        stored.chmod(0o644)
        stored.write_bytes(zlib.compress(b'blob %d\0' % len(content) + content))

    def remote_file(self) -> str:
        return sh(self.remote, 'show', 'dev:f.txt')

    def test_a_merge_lands_the_reviewed_content_with_the_persons_identity(self):
        outcome = deploy._merge_and_push(self.folder, 'T-abcde', 'task/abcde-work', self.work, 'origin', 'dev',
                                         self.target)
        self.assertEqual(outcome[0], 'pushed', outcome)
        self.assertEqual(self.remote_file(), '1\nreviewed\n3\n4\n5\n6\nbase moved')
        merged = outcome[2]
        self.assertEqual(sh(self.remote, 'log', '-1', '--format=%P', merged).split(), [self.target, self.work])
        self.assertEqual(sh(self.remote, 'log', '-1', '--format=%an <%ae>', merged), 'Person <person@example.invalid>')
        vault = Path(merge_repo.location(self.folder))
        self.assertEqual(vault, self.home / '.imprint' / 'merge' / 'shop.git')
        self.assertFalse((vault / 'objects' / 'info' / 'alternates').exists())
        self.assertEqual(sh(vault, 'for-each-ref', 'refs/imprint/landing/'), '')  # the landing's refs are gone
        self.assertEqual(sh(vault, 'rev-parse', merge_repo.KEPT), self.target)  # the base stays for the next

    def test_a_reviewed_blob_rewritten_in_the_shared_store_never_reaches_the_remote(self):
        blob = sh(self.repo, 'rev-parse', f'{self.work}:f.txt')
        self.poison(blob)
        self.assertIn(POISON, sh(self.repo, 'cat-file', '-p', blob))  # git's own read: the setup is live
        # The merge repository takes objects only through index-pack, which names
        # the rewritten content by its own id: the reviewed one is missing.
        with self.assertRaises(git.GitError):
            deploy._merge_and_push(self.folder, 'T-abcde', 'task/abcde-work', self.work, 'origin', 'dev',
                                   self.target)
        self.assertNotIn(POISON, self.remote_file())
        self.assertEqual(sh(self.remote, 'rev-parse', 'dev'), self.target)

    def test_the_merge_in_the_shared_store_would_have_pushed_it(self):
        """What the old way did: a merge made in the shared store reads the
        rewritten blob and writes a new one from it."""
        blob = sh(self.repo, 'rev-parse', f'{self.work}:f.txt')
        self.poison(blob)
        sh(self.repo, 'merge', '-q', '--no-ff', '--no-edit', self.work)
        self.assertIn(POISON, sh(self.repo, 'show', 'HEAD:f.txt'))

    def test_a_conflict_is_reported_with_its_files(self):
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'f.txt').write_text('1\nother\n3\n4\n5\n6\nbase moved\n', newline='\n')
        sh(self.repo, 'commit', '-qam', 'dev changes line 2 too')
        sh(self.repo, 'push', '-q', 'origin', 'dev')
        sh(self.repo, 'fetch', '-q', 'origin')
        target = sh(self.repo, 'rev-parse', 'refs/remotes/origin/dev')
        outcome = deploy._merge_and_push(self.folder, 'T-abcde', 'task/abcde-work', self.work, 'origin', 'dev', target)
        self.assertEqual(outcome, ('conflict', ['f.txt']))
        self.assertEqual(sh(self.remote, 'rev-parse', 'dev'), target)

    def test_something_else_in_its_place_stops_it(self):
        vault = Path(merge_repo.location(self.folder))
        vault.mkdir(parents=True)
        (vault / 'notes.txt').write_text('mine\n')
        with self.assertRaises(git.GitError):
            merge_repo.ensure(self.folder)
        self.assertEqual((vault / 'notes.txt').read_text(), 'mine\n')

    def test_no_run_may_write_the_merge_repository(self):
        """A run writes its worktree and its temp folder; the merge repository
        is in neither, nor in the project."""
        from imprint.dispatch import run_temp, worktrees
        vault = Path(merge_repo.location(self.folder))
        for writable in (Path(worktrees.location(self.folder, 'T-abcde')).parent, Path(run_temp.root()), self.repo):
            self.assertFalse(vault.is_relative_to(writable), writable)

    def test_the_project_repository_serves_its_objects_running_none_of_its_programs(self):
        self.assertTrue(git_isolation.local_upload_pack().startswith('GIT_NO_LAZY_FETCH=1 git '))
        for setting in ('core.alternateRefsCommand=true', 'core.unsetenvvars=PERL5LIB',
                        'uploadpack.allowAnySHA1InWant=true'):
            self.assertIn(f'-c {setting}', git_isolation.local_upload_pack())

    def objects(self, repository: Path) -> int:
        counted = dict(line.split(': ') for line in sh(repository, 'count-objects', '-v').splitlines())
        return int(counted['count']) + int(counted['in-pack'])

    def test_a_later_landing_brings_only_what_is_new(self):
        sh(self.repo, 'checkout', '-q', 'dev')
        for i in range(120):  # history enough that a whole copy shows
            (self.repo / f'h{i % 30}.txt').write_text(f'{i}\n')
            sh(self.repo, 'add', '-A')
            sh(self.repo, 'commit', '-qm', f'h{i}')
        sh(self.repo, 'push', '-q', 'origin', 'dev')
        sh(self.repo, 'fetch', '-q', 'origin')
        target = sh(self.repo, 'rev-parse', 'refs/remotes/origin/dev')
        self.assertEqual(deploy._merge_and_push(self.folder, 'T-abcde', 'task/abcde-work', self.work, 'origin',
                                                'dev', target)[0], 'pushed')
        vault = Path(merge_repo.location(self.folder))
        first = self.objects(vault)
        sh(self.repo, 'fetch', '-q', 'origin')
        sh(self.repo, 'checkout', '-q', '-b', 'task/fghij-two', 'refs/remotes/origin/dev')
        (self.repo / 'two.txt').write_text('two\n')
        sh(self.repo, 'add', 'two.txt')
        sh(self.repo, 'commit', '-qm', 'two')
        work = sh(self.repo, 'rev-parse', 'HEAD')
        target = sh(self.repo, 'rev-parse', 'refs/remotes/origin/dev')
        self.assertEqual(deploy._merge_and_push(self.folder, 'T-fghij', 'task/fghij-two', work, 'origin', 'dev',
                                                target)[0], 'pushed')
        self.assertGreater(first, 300)
        self.assertLess(self.objects(vault) - first, 20)

    def test_the_bases_attributes_apply_even_where_git_has_no_attr_tree(self):
        """git before 2.43 ignores attr.tree; a merge=union file still merges."""
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / '.gitattributes').write_text('NOTES.md merge=union\n')
        (self.repo / 'NOTES.md').write_text('a\n')
        sh(self.repo, 'add', '-A')
        sh(self.repo, 'commit', '-qm', 'union notes')
        sh(self.repo, 'checkout', '-qb', 'task/fghij-notes')
        (self.repo / 'NOTES.md').write_text('a\ntask\n')
        sh(self.repo, 'commit', '-qam', 'task notes')
        work = sh(self.repo, 'rev-parse', 'HEAD')
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'NOTES.md').write_text('a\nbase\n')
        sh(self.repo, 'commit', '-qam', 'base notes')
        target = sh(self.repo, 'rev-parse', 'HEAD')
        vault = merge_repo.ensure(self.folder)
        merge_repo.take(self.folder, vault, 'T-fghij', {'target': target, 'work': work})
        sh(vault, 'config', '--unset', 'attr.tree')  # as such a git would read it
        merged, conflicts = merge_repo.merge(vault, target, work, 'Merge notes')
        self.assertEqual(conflicts, [])
        self.assertEqual(sorted(sh(vault, 'show', f'{merged}:NOTES.md').split()), ['a', 'base', 'task'])

    def test_the_project_serves_the_merge_repository_through_the_hardened_upload_pack(self):
        vault = merge_repo.ensure(self.folder)
        seen = []
        real = git.run

        def run(path, *args, **kwargs):
            if 'fetch' in args:
                seen.append(kwargs.get('upload_pack'))
            return real(path, *args, **kwargs)

        with patch.object(git, 'run', run):
            merge_repo.take(self.folder, vault, 'T-abcde', {'target': self.target, 'work': self.work})
        self.assertEqual(seen, [git_isolation.local_upload_pack()])

    def test_a_shallow_or_partial_project_is_refused_plainly(self):
        source = self.root / 'source.git'
        sh(self.root, 'clone', '-q', '--bare', str(self.repo), str(source))
        sh(source, 'config', 'uploadpack.allowFilter', 'true')
        for name, how in (('shallow', '--depth=1'), ('partial', '--filter=blob:none')):
            clone = self.root / name
            sh(self.root, 'clone', '-q', how, f'file://{source}', str(clone))
            folder = {**self.folder, 'path': str(clone), 'git_dir': str(clone / '.git'), 'project': name}
            with self.assertRaises(git.GitError) as raised:
                merge_repo.ensure(folder)
            self.assertIn(f'is a {name} clone', str(raised.exception))
            self.assertFalse(Path(merge_repo.location(folder)).exists())

    def test_a_sha256_project_gets_a_sha256_merge_repository(self):
        project = self.root / 'sha256'
        sh(self.root, 'init', '-q', '--object-format=sha256', str(project))
        sh(project, 'commit', '-q', '--allow-empty', '-m', 'x')
        folder = {**self.folder, 'path': str(project), 'git_dir': str(project / '.git'), 'project': 'sha256'}
        vault = merge_repo.ensure(folder)
        self.assertEqual(sh(vault, 'rev-parse', '--show-object-format'), 'sha256')

    def test_a_merge_repository_in_the_other_object_format_is_refused_plainly(self):
        """An existing vault whose object format differs from the project's is
        named with both formats and its path; nothing is fetched into it."""
        project = self.root / 'sha256'
        sh(self.root, 'init', '-q', '--object-format=sha256', str(project))
        sh(project, 'commit', '-q', '--allow-empty', '-m', 'x')
        folder = {**self.folder, 'path': str(project), 'git_dir': str(project / '.git'), 'project': 'clash'}
        path = merge_repo.location(folder)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        sh(self.root, 'init', '-q', '--bare', '--object-format=sha1', path)
        with self.assertRaises(git.GitError) as raised:
            merge_repo.ensure(folder)
        note = str(raised.exception)
        self.assertIn(path, note)
        self.assertIn('sha1', note)
        self.assertIn('sha256', note)
        self.assertIn('move', note.lower())
        self.assertEqual(sh(path, 'rev-parse', '--show-object-format'), 'sha1')
        self.assertFalse(sh(path, 'for-each-ref', '--format=%(refname)'))


if __name__ == '__main__':
    unittest.main()
