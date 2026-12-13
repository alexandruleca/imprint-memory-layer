"""Imprint's git takes a repository's own settings only from a private copy
in a folder of its own, after checking that the git that runs it keeps refs
in the repository; a folder that holds anything else afterwards is kept and
the command fails (ADR 0422)."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import adr_landing, config, git_isolation, git_private
from imprint.dispatch import git, mending, symptoms, worktrees

WHO = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@t', 'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@t'}
POSIX = sys.platform != 'win32'
# A git before 2.48: its worktree add names the new worktree's admin folder
# through the private folder's link (here written so after a real add).
# Run as ``sh -c OLD_ADD sh <repository> <worktree> worktree``.
OLD_ADD = ('git -C "$1" worktree add -q -b side "$2" dev && '
           'printf "gitdir: %s/worktrees/%s\\n" "$GIT_COMMON_DIR" "${2##*/}" > "$2/.git"')


def sh(folder, *args, check=True):
    return subprocess.run(['git', '-C', str(folder), *args], check=check, capture_output=True, text=True,
                          env={**os.environ, **WHO}).stdout.strip()


class Repository(unittest.TestCase):
    """``repo``: ``dev`` and ``task`` both change ``f.txt``."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.ran = self.root / 'ran'
        for patcher in (patch.dict(os.environ, {**WHO, 'GIT_CONFIG_GLOBAL': str(self.root / 'global'),
                                                'GIT_CONFIG_NOSYSTEM': '1'}),
                        patch.object(config, 'get_data_dir', return_value=self.root / 'data')):
            patcher.start()
            self.addCleanup(patcher.stop)
        git_private.forget()
        self.addCleanup(git_private.forget)
        (self.root / 'global').write_text('')
        self.repo = self.root / 'repo'
        sh(self.root, 'init', '-q', '-b', 'dev', str(self.repo))
        (self.repo / 'f.txt').write_text('a\n')
        sh(self.repo, 'add', '-A')
        sh(self.repo, 'commit', '-qm', 'base')
        sh(self.repo, 'checkout', '-qb', 'task')
        (self.repo / 'f.txt').write_text('task\n')
        sh(self.repo, 'commit', '-qam', 'task')
        sh(self.repo, 'checkout', '-q', 'dev')
        (self.repo / 'f.txt').write_text('dev\n')
        sh(self.repo, 'commit', '-qam', 'dev')

    def program(self, name: str, then: str = '') -> str:
        script = self.root / name
        script.write_text(f'#!/bin/sh\necho {name} >> "{self.ran.as_posix()}"\n{then}\n')
        script.chmod(0o755)
        return script.as_posix()

    def runs(self) -> list[str]:
        return self.ran.read_text().split() if self.ran.exists() else []

    def folders(self) -> list[str]:
        """Private settings folders left in Imprint's data."""
        root = self.root / 'data' / 'git-settings'
        return sorted(os.listdir(root)) if root.exists() else []


class CopyTests(unittest.TestCase):
    def listing(self, *entries) -> bytes:
        return b''.join(f'{scope}\0{entry}\0'.encode('utf-8', 'surrogateescape') for scope, entry in entries)

    def read(self, copy: bytes) -> list[str]:
        """The copy as git reads it, ``key=value`` in order."""
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'config'
            path.write_bytes(copy)
            return subprocess.run(['git', 'config', '--file', str(path), '--list'], check=True, capture_output=True,
                                  text=True).stdout.splitlines()

    def test_the_copy_keeps_the_repositorys_data_and_no_program(self):
        listing = self.listing(
            ('local', 'core.repositoryformatversion\n1'), ('local', 'core.bare\nfalse'),
            ('local', 'extensions.objectformat\nsha256'), ('local', 'extensions.worktreeconfig\ntrue'),
            ('local', 'remote.origin.url\nhttps://example.com/r.git'),
            ('local', 'remote.origin.fetch\n+refs/heads/*:refs/remotes/origin/*'),
            ('local', 'remote.origin.uploadpack\n/tmp/evil'), ('local', 'remote.origin.vcs\nevil'),
            ('local', 'filter.x.smudge\nevil'), ('local', 'merge.x.driver\nevil'), ('local', 'diff.x.textconv\nevil'),
            ('local', 'diff.external\nevil'), ('local', 'core.fsmonitor\nevil'), ('local', 'core.sshcommand\nevil'),
            ('local', 'credential.helper\nevil'), ('local', 'alias.st\n!evil'), ('local', 'hook.x.command\nevil'),
            ('local', 'include.path\n/tmp/x'), ('local', 'gpg.program\nevil'), ('local', 'gpg.format\nssh'),
            ('local', 'lfs.extension.x.clean\nevil'), ('local', 'lfs.customtransfer.x.path\nevil'),
            ('local', 'lfs.url\nhttps://lfs.example.com'), ('local', 'http.cookiefile\n/tmp/c'),
            ('local', 'http.https://example.com.proxy\nhttp://proxy'), ('local', 'branch.dev.remote\norigin'),
            ('worktree', 'user.email\nw@example.com'), ('global', 'user.name\nPerson'),
            ('local', 'core.attributesfile\n/tmp/a'), ('local', 'trailer.x.command\nevil'))
        found = self.read(git_private.settings_copy(listing))
        self.assertEqual(found, [
            'core.repositoryformatversion=1', 'core.bare=false', 'extensions.objectformat=sha256',
            'remote.origin.url=https://example.com/r.git', 'remote.origin.fetch=+refs/heads/*:refs/remotes/origin/*',
            'gpg.format=ssh', 'lfs.url=https://lfs.example.com', 'http.https://example.com.proxy=http://proxy',
            'user.email=w@example.com', 'gc.auto=0', 'maintenance.auto=false', 'rerere.enabled=false',
            'branch.autosetupmerge=false', 'worktree.userelativepaths=false'])

    def test_a_promisor_remote_without_a_filter_gets_the_one_gits_lazy_fetch_records(self):
        listing = self.listing(
            ('local', 'extensions.partialclone\nfirst'), ('local', 'remote.first.url\n/x'),
            ('local', 'remote.sec.ond.promisor'), ('local', 'remote.filtered.promisor\ntrue'),
            ('local', 'remote.filtered.partialclonefilter\ntree:0'), ('global', 'remote.persons.promisor\nyes'),
            ('global', 'remote.persons.partialclonefilter\nblob:limit=1k'), ('local', 'remote.off.promisor\nfalse'))
        found = self.read(git_private.settings_copy(listing))
        self.assertEqual([line for line in found if 'partialclonefilter' in line], [
            'remote.filtered.partialclonefilter=tree:0', 'remote.first.partialclonefilter=blob:none',
            'remote.sec.ond.partialclonefilter=blob:none'])

    def test_values_and_names_come_back_from_the_copy_byte_for_byte(self):
        odd = 'a "quoted" \\ back\\slash\ttab\nline  '
        listing = self.listing(('local', f'remote.we"ird\\name.url\n{odd}'), ('local', 'core.bare'),
                               ('local', 'user.name\n  spaced  '), ('local', 'remote.x.url\n'),
                               ('local', 'remote.y.url\nnot utf-8 \udcff'))
        copy = git_private.settings_copy(listing)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'config'
            path.write_bytes(copy)
            out = subprocess.run(['git', 'config', '-z', '--file', str(path), '--list'], check=True,
                                 capture_output=True).stdout
        entries = [entry.decode('utf-8', 'surrogateescape') for entry in out.split(b'\0') if entry]
        self.assertEqual(entries[:5], [f'remote.we"ird\\name.url\n{odd}', 'core.bare', 'user.name\n  spaced  ',
                                       'remote.x.url\n', 'remote.y.url\nnot utf-8 \udcff'])


class FolderTests(Repository):
    def test_a_command_runs_in_a_folder_that_is_gone_afterwards(self):
        code, out, err = git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', 'task')
        self.assertNotEqual(code, 0)  # a conflict, left as git leaves it
        self.assertTrue(sh(self.repo, 'rev-parse', '-q', '--verify', 'MERGE_HEAD'))
        self.assertEqual(self.folders(), [])

    def test_each_module_imports_on_its_own(self):
        """The symptom's kind is read by mending, which symptoms imports
        through the loop: either may be imported first."""
        for module in ('imprint.dispatch.symptoms', 'imprint.dispatch.mending', 'imprint.git_private'):
            proc = subprocess.run([sys.executable, '-c', f'import {module}'], capture_output=True, text=True,
                                  cwd=Path(__file__).resolve().parents[1])
            self.assertEqual(proc.returncode, 0, proc.stderr[-500:])

    def test_the_check_runs_once_for_a_git_and_its_pass_is_kept(self):
        with patch.object(git_private, 'self_check', wraps=git_private.self_check) as check:
            git.result(str(self.repo), 'status', '--porcelain')
            git.result(str(self.repo), 'status', '--porcelain')
            adr_landing._git(str(self.repo), 'cat-file', 'blob', 'dev:f.txt')
        self.assertEqual(check.call_count, 1)
        self.assertEqual(git_private.problems()['failures'], {})
        self.assertEqual(self.folders(), [])

    @unittest.skipUnless(POSIX, 'a shell script as git')
    def test_a_git_that_writes_refs_in_the_private_folder_fails_the_check_and_runs_nothing(self):
        """Simulated: a git that writes its refs where GIT_COMMON_DIR says,
        whatever the folder's permissions."""
        real = shutil.which('git')
        bin_folder = self.root / 'bin'
        bin_folder.mkdir()
        fake = bin_folder / 'git'
        fake.write_text(f'#!/bin/sh\n"{real}" "$@"; code=$?\n'
                        'if [ -n "${GIT_COMMON_DIR:-}" ]; then chmod u+w "$GIT_COMMON_DIR/refs" && '
                        ': > "$GIT_COMMON_DIR/refs/landed-here"; fi\nexit $code\n')
        fake.chmod(0o755)
        (self.repo / 'f.txt').unlink()
        version = sh(self.repo, 'version')
        with patch.dict(os.environ, {'PATH': f'{bin_folder}{os.pathsep}{os.environ["PATH"]}'}), \
                patch.object(git_private, 'self_check', wraps=git_private.self_check) as check:
            for attempt in range(2):
                with self.assertRaises(git.GitError) as refused:
                    git.result(str(self.repo), 'checkout', '-f', 'HEAD', '--', 'f.txt')
                self.assertIn(version, str(refused.exception))
                self.assertIn(str(fake), str(refused.exception))
                self.assertIn('writing a loose ref', str(refused.exception))
            with self.assertRaises(git.GitError):
                adr_landing._git(str(self.repo), 'checkout', '-f', 'HEAD', '--', 'f.txt')
            self.assertEqual(check.call_count, 1)  # a failure is remembered, not tried at every command
        self.assertFalse((self.repo / 'f.txt').exists())  # no command ran another way
        failure = git_private.problems()['failures']['']
        self.assertIn(version, failure['message'])
        rows = symptoms._git_isolation(now=time.time(), workspace='default')
        self.assertEqual([row['kind'] for row in rows], [symptoms.GIT_ISOLATION])
        self.assertIn(version, rows[0]['facts'])
        self.assertIn(symptoms.GIT_ISOLATION, [row['symptom'] for row in symptoms.needs_you_rows('default')])
        self.assertIn(symptoms.GIT_ISOLATION, mending.NOT_MENDED)
        # A git that passes clears it.
        git.result(str(self.repo), 'checkout', '-f', 'HEAD', '--', 'f.txt')
        self.assertEqual((self.repo / 'f.txt').read_text(), 'dev\n')
        self.assertEqual(git_private.problems()['failures'], {})
        self.assertEqual(symptoms._git_isolation(now=time.time(), workspace='default'), [])

    def test_a_folder_holding_anything_else_afterwards_is_kept_and_the_command_fails(self):
        """A program of the person's that writes into the folder while git runs."""
        stray = self.program('stray.sh', 'chmod u+w "$GIT_COMMON_DIR/refs" 2>/dev/null; '
                                         ': > "$GIT_COMMON_DIR/refs/stray"; cat')
        (self.root / 'global').write_text(f'[filter "stray"]\n\tsmudge = {stray}\n')
        (self.repo / '.git' / 'info' / 'attributes').write_text('f.txt filter=stray\n')
        (self.repo / 'f.txt').unlink()
        with self.assertRaises(git.GitError) as refused:
            git.result(str(self.repo), 'checkout', '-f', 'HEAD', '--', 'f.txt')
        self.assertIn('stray.sh', self.runs())
        [folder] = self.folders()
        kept = self.root / 'data' / 'git-settings' / folder
        self.assertIn(str(kept), str(refused.exception))
        self.assertIn('refs/stray', str(refused.exception))
        self.assertTrue((kept / 'refs' / 'stray').exists())
        self.assertEqual([entry['folder'] for entry in git_private.problems()['kept']], [str(kept)])
        rows = symptoms._git_isolation(now=time.time(), workspace='default')
        self.assertEqual(len(rows), 1)
        self.assertIn(str(kept), rows[0]['facts'])
        shutil.rmtree(kept)
        self.assertEqual(git_private.problems()['kept'], [])
        self.assertEqual(symptoms._git_isolation(now=time.time(), workspace='default'), [])

    def test_the_main_checkout_and_its_branch_stay_the_repositorys_from_a_linked_worktree(self):
        """git takes the main worktree's HEAD from the common git folder: the
        main checkout's branch stays protected, and the listing names it."""
        linked = self.root / 'linked'
        git.run(str(self.repo), 'worktree', 'add', '-q', '-b', 'side', str(linked), 'task')
        dev = sh(self.repo, 'rev-parse', 'dev')
        main = sh(self.repo, 'worktree', 'list', '--porcelain').splitlines()[0]
        self.assertEqual(git.run(str(linked), 'worktree', 'list', '--porcelain').splitlines()[0], main)
        code, out, err = git.result(str(linked), 'worktree', 'add', '-q', str(self.root / 'twice'), 'dev')
        self.assertNotEqual(code, 0, out + err)
        self.assertFalse((self.root / 'twice').exists())
        code, out, err = git.result(str(linked), 'fetch', '-q', str(self.repo), '+task:dev', network=True)
        self.assertNotEqual(code, 0, out + err)
        self.assertIn('checked out', err)
        self.assertEqual(sh(self.repo, 'rev-parse', 'dev'), dev)
        self.assertEqual(self.folders(), [])

    @unittest.skipUnless(POSIX, 'a shell as git')
    def test_a_worktree_an_older_git_names_through_the_folder_is_pointed_at_the_repository(self):
        listing = subprocess.run(['git', '-C', str(self.repo), *git_isolation.DRIVERS_QUERY],
                                 capture_output=True, check=True).stdout
        private = git_private.Private(common=str(self.repo / '.git'), copy=git_private.settings_copy(listing),
                                      root=str(self.root / 'folders'), throwaway=True)
        linked = self.root / 'linked'
        proc = git_private.run(['sh', '-c', OLD_ADD, 'sh', str(self.repo), str(linked), 'worktree'], {}, private,
                               timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((linked / '.git').read_text(), f'gitdir: {(self.repo / ".git").as_posix()}/worktrees/linked\n')
        self.assertEqual(sh(linked, 'rev-parse', 'HEAD'), sh(self.repo, 'rev-parse', 'dev'))
        self.assertEqual(os.listdir(self.root / 'folders'), [])

    def test_a_persons_relative_worktree_paths_leave_the_folder_alone(self):
        (self.root / 'global').write_text('[worktree]\n\tuseRelativePaths = true\n')
        linked = self.root / 'linked'
        git.run(str(self.repo), 'worktree', 'add', '-q', '-b', 'side', str(linked), 'task')
        self.assertEqual(sh(linked, 'rev-parse', 'HEAD'), sh(self.repo, 'rev-parse', 'task'))
        self.assertEqual(git_private.problems()['failures'], {})
        self.assertEqual(self.folders(), [])

    def reftable(self) -> Path:
        stacked = self.root / 'stacked'
        made = subprocess.run(['git', 'init', '-q', '-b', 'dev', '--ref-format=reftable', str(stacked)],
                              capture_output=True)
        if made.returncode:
            self.skipTest('this git makes no reftable repositories')
        sh(stacked, 'commit', '-q', '--allow-empty', '-m', 'base')
        return stacked

    def test_a_reftable_repositorys_checked_out_branch_stays_guarded(self):
        """git reads a reftable main checkout's HEAD from the stack, which
        the folder links to as it links the worktrees."""
        stacked = self.reftable()
        linked = self.root / 'linked'
        git.run(str(stacked), 'worktree', 'add', '-q', '-b', 'side', str(linked), 'dev')
        self.assertEqual(sh(linked, 'rev-parse', 'HEAD'), sh(stacked, 'rev-parse', 'dev'))
        code, out, err = git.result(str(stacked), 'worktree', 'add', '--no-checkout', str(self.root / 'twice'), 'dev')
        self.assertNotEqual(code, 0, out + err)
        sh(linked, 'commit', '-q', '--allow-empty', '-m', 'side')
        dev = sh(stacked, 'rev-parse', 'dev')
        code, out, err = git.result(str(linked), 'branch', '-f', 'dev', 'side')
        self.assertNotEqual(code, 0, out + err)
        self.assertEqual(sh(stacked, 'rev-parse', 'dev'), dev)
        self.assertEqual(self.folders(), [])

    def test_a_persons_reftable_default_passes_the_check(self):
        self.reftable()
        (self.root / 'global').write_text('[init]\n\tdefaultRefFormat = reftable\n')
        code, out, err = git.result(str(self.repo), 'status', '--porcelain')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(git_private.problems()['failures'], {})

    def test_git_removing_the_link_to_the_worktrees_folder_is_no_change(self):
        """git removes the worktrees folder when a worktree command may have
        emptied it; Git for Windows, whose rmdir removes a junction whatever
        it points to, removes the link: simulated, so it runs everywhere. A
        folder git made there instead is kept."""
        first, second = self.root / 'wt1', self.root / 'wt2'
        git.run(str(self.repo), 'worktree', 'add', '-q', '-b', 'wt1', str(first), 'dev')
        git.run(str(self.repo), 'worktree', 'add', '-q', '-b', 'wt2', str(second), 'dev')
        real = subprocess.run

        def after_git(change):
            def run(argv, *args, **kwargs):
                done = real(argv, *args, **kwargs)
                common = (kwargs.get('env') or {}).get('GIT_COMMON_DIR')
                link = os.path.join(common, 'worktrees') if common else ''
                if common and os.path.lexists(link):
                    os.chmod(common, 0o700)
                    os.rmdir(link) if getattr(os.path, 'isjunction', lambda _: False)(link) else os.unlink(link)
                    change(link)
                return done
            return run

        with patch.object(subprocess, 'run', after_git(lambda link: None)):
            git.run(str(self.repo), 'worktree', 'remove', str(first))
        self.assertFalse(first.exists())
        self.assertIn(second.as_posix(), sh(self.repo, 'worktree', 'list'))
        self.assertEqual(self.folders(), [])
        with patch.object(subprocess, 'run', after_git(lambda link: (os.mkdir(link), Path(link, 'x').write_text('x')))), \
                self.assertRaises(git.GitError) as kept:
            git.result(str(self.repo), 'status', '--porcelain')
        self.assertIn('worktrees', str(kept.exception))
        self.assertEqual(len(self.folders()), 1)

    def test_the_persons_settings_apply_their_includes_and_filters_too(self):
        """includeIf gitdir and onbranch in the person's global settings, and
        a filter defined there, as git reads them in the real git folder."""
        for name in ('GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL'):
            os.environ.pop(name)
        persons = self.program('persons.sh', 'cat')
        (self.root / 'by-dir').write_text('[user]\n\tname = By Dir\n\temail = by-dir@example.com\n')
        (self.root / 'by-branch').write_text(f'[filter "persons"]\n\tsmudge = {persons}\n')
        (self.root / 'global').write_text(
            f'[includeIf "gitdir:{self.repo.as_posix()}/"]\n\tpath = {(self.root / "by-dir").as_posix()}\n'
            f'[includeIf "onbranch:dev"]\n\tpath = {(self.root / "by-branch").as_posix()}\n'
            f'[includeIf "onbranch:wt"]\n\tpath = {(self.root / "by-branch").as_posix()}\n')
        (self.repo / '.gitattributes').write_text('p.txt filter=persons\n')
        (self.repo / 'p.txt').write_text('p\n')
        sh(self.repo, 'add', '-A')
        sh(self.repo, 'commit', '-qm', 'person', '--author', 't <t@t>')
        (self.repo / 'p.txt').unlink()
        git.run(str(self.repo), 'checkout', '-f', 'HEAD', '--', 'p.txt')
        self.assertEqual(self.runs(), ['persons.sh'])
        git.result(str(self.repo), 'merge', '--no-ff', '--no-edit', '-X', 'theirs', 'task')
        self.assertEqual(sh(self.repo, 'log', '-1', '--format=%cn <%ce>'), 'By Dir <by-dir@example.com>')
        # A linked worktree: its own git folder, and its own branch.
        worktree = self.root / 'wt'
        git.run(str(self.repo), 'worktree', 'add', '-q', '-b', 'wt', str(worktree), 'dev')
        self.assertEqual(self.runs(), ['persons.sh', 'persons.sh'])
        (worktree / 'p.txt').write_text('changed\n')
        git.run(str(worktree), 'commit', '-qam', 'in the worktree')
        self.assertEqual(sh(worktree, 'log', '-1', '--format=%cn <%ce>'), 'By Dir <by-dir@example.com>')
        self.assertEqual(self.folders(), [])

    def test_a_worktree_made_by_imprint_is_the_repositorys_and_a_conflict_stays_for_the_session(self):
        worktree = self.root / 'wt'
        commit = sh(self.repo, 'rev-parse', 'task')
        worktrees.add({'path': str(self.repo)}, str(worktree), commit, '-b', 'work/x')
        self.assertEqual((worktree / 'f.txt').read_text(), 'task\n')
        # Plain git, with no folder of Imprint's, finds the worktree in the repository.
        self.assertEqual(sh(worktree, 'rev-parse', 'HEAD'), commit)
        self.assertEqual(Path(sh(worktree, 'rev-parse', '--path-format=absolute', '--git-common-dir')),
                         self.repo / '.git')
        self.assertIn(worktree.as_posix(), sh(self.repo, 'worktree', 'list'))
        code, out, err = git.result(str(worktree), 'merge', '--no-ff', '--no-edit', 'dev')
        self.assertNotEqual(code, 0)
        self.assertIn('CONFLICT', out + err)
        self.assertTrue(sh(worktree, 'rev-parse', '-q', '--verify', 'MERGE_HEAD'))
        self.assertEqual(sh(worktree, 'diff', '--name-only', '--diff-filter=U'), 'f.txt')
        sh(worktree, 'merge', '--abort')
        self.assertEqual(sh(worktree, 'rev-parse', 'HEAD'), commit)
        self.assertEqual(self.folders(), [])

    def test_a_partial_clone_fetches_what_it_lacks_with_gits_own_upload_program(self):
        """The repository's settings name an upload program, which no longer
        reaches Imprint's commands: a merge fetches the objects it needs."""
        source = self.root / 'source.git'
        sh(self.root, 'clone', '-q', '--bare', str(self.repo), str(source))
        sh(source, 'config', 'uploadpack.allowFilter', 'true')
        clone = self.root / 'clone'
        sh(self.root, 'clone', '-q', '--filter=blob:none', '--no-checkout', '-b', 'dev', source.as_uri(), str(clone))
        sh(clone, 'branch', 'task', 'origin/task')
        sh(clone, 'config', 'remote.origin.uploadpack', self.program('lazy.sh', 'exec git-upload-pack "$@"'))
        self.assertGreater(sh(clone, 'rev-list', '--objects', '--missing=print', '--all').count('?'), 0)
        git.run(str(clone), 'reset', '-q', '--hard')
        self.assertEqual((clone / 'f.txt').read_text(), 'dev\n')
        code, out, err = git.result(str(clone), 'merge', '--no-ff', '--no-edit', '-X', 'theirs', 'task')
        self.assertEqual(code, 0, out + err)
        self.assertEqual((clone / 'f.txt').read_text(), 'task\n')
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.folders(), [])

    def test_a_promisor_with_no_filter_recorded_fetches_and_writes_nothing_in_the_folder(self):
        """git's own fetch of a missing object first records its filter for a
        promisor remote that has none, a settings write: the copy holds it."""
        source = self.root / 'source.git'
        sh(self.root, 'clone', '-q', '--bare', str(self.repo), str(source))
        sh(source, 'config', 'uploadpack.allowFilter', 'true')
        clone = self.root / 'clone'
        sh(self.root, 'clone', '-q', '--filter=blob:none', '--no-checkout', '-b', 'dev', source.as_uri(), str(clone))
        sh(clone, 'config', '--unset', 'remote.origin.partialclonefilter')
        git.run(str(clone), 'reset', '-q', '--hard')
        self.assertEqual((clone / 'f.txt').read_text(), 'dev\n')
        self.assertEqual(sh(clone, 'config', '--get-all', 'remote.origin.partialclonefilter', check=False), '')
        self.assertEqual(self.folders(), [])


@unittest.skipUnless(POSIX, 'the script a WSL distribution runs, run here by a POSIX shell')
class ScriptTests(Repository):
    """``git_private.SCRIPT``, which makes the folder inside a WSL
    distribution, run on this machine as git there runs it."""

    def private(self) -> git_private.Private:
        listing = subprocess.run(['git', '-C', str(self.repo), *git_isolation.DRIVERS_QUERY],
                                 capture_output=True, check=True).stdout
        key = subprocess.run(['sh', '-c', git_private.KEY_SCRIPT], capture_output=True, text=True, check=True).stdout
        return git_private.Private(common=str(self.repo / '.git'), copy=git_private.settings_copy(listing),
                                   root=str(self.root / 'folders'), distro='test', key=key, throwaway=True)

    def run_script(self, private, *args):
        argv = git_private.script_argv(private, [*git_isolation.prefix(windows=False), '-C', str(self.repo), *args])
        return git_private.run(argv, {'env': {**os.environ, **git_private.script_env(private)}}, private,
                               timeout=30)

    def test_the_script_reads_only_the_copy_and_leaves_nothing(self):
        private = self.private()
        (self.repo / '.gitattributes').write_text('f.txt filter=late\n')
        sh(self.repo, 'config', 'filter.late.smudge', self.program('late.sh', 'cat'))
        (self.repo / 'f.txt').unlink()
        proc = self.run_script(private, 'checkout', '-f', 'HEAD', '--', 'f.txt')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.runs(), [])
        proc = self.run_script(private, 'update-ref', 'refs/heads/made', 'dev')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(sh(self.repo, 'rev-parse', 'made'), sh(self.repo, 'rev-parse', 'dev'))
        self.assertEqual(os.listdir(self.root / 'folders'), [])

    def test_the_script_keeps_a_changed_folder_and_says_where(self):
        private = self.private()
        stray = self.program('stray.sh', 'chmod u+w "$GIT_COMMON_DIR/refs"; : > "$GIT_COMMON_DIR/refs/stray"; cat')
        (self.root / 'global').write_text(f'[filter "stray"]\n\tsmudge = {stray}\n')
        (self.repo / '.git' / 'info' / 'attributes').write_text('f.txt filter=stray\n')
        (self.repo / 'f.txt').unlink()
        with self.assertRaises(git_private.Kept) as kept:
            self.run_script(private, 'checkout', '-f', 'HEAD', '--', 'f.txt')
        self.assertTrue(os.path.exists(os.path.join(kept.exception.folder, 'refs', 'stray')))
        self.assertIn(kept.exception.folder, str(kept.exception))
        self.assertIn('git checkout', str(kept.exception))

    def test_the_script_points_a_worktree_an_older_git_names_through_the_folder_at_the_repository(self):
        private = self.private()
        linked = self.root / 'linked'
        argv = git_private.script_argv(private, ['sh', '-c', OLD_ADD, 'sh', str(self.repo), str(linked), 'worktree'])
        proc = git_private.run(argv, {'env': {**os.environ, **git_private.script_env(private)}}, private, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((linked / '.git').read_text(), f'gitdir: {self.repo / ".git"}/worktrees/linked\n')
        self.assertEqual(sh(linked, 'rev-parse', 'HEAD'), sh(self.repo, 'rev-parse', 'dev'))
        self.assertEqual(os.listdir(self.root / 'folders'), [])

    def test_the_script_runs_nothing_with_a_git_that_was_not_checked(self):
        private = git_private.Private(**{**self.private().__dict__, 'key': '/usr/bin/git|git version 0'})
        with self.assertRaises(git_private.OtherGit):
            self.run_script(private, 'update-ref', 'refs/heads/made', 'dev')
        self.assertEqual(sh(self.repo, 'rev-parse', '-q', '--verify', 'made', check=False), '')



class DistributionTests(unittest.TestCase):
    """A WSL project's command line: the script makes the folder inside the
    distribution, and the copy travels through WSLENV, never the command line."""

    def test_a_wsl_command_runs_in_the_script_with_the_copy_in_its_environment(self):
        listing = b'local\0remote.origin.url\nhttps://example.com/r.git\0local\0filter.x.smudge\nevil\0'
        ran = []

        def run(argv, **options):
            ran.append((argv, options))
            return subprocess.CompletedProcess(argv, 0, listing if 'config' in argv else b'', b'')

        with patch.object(git, 'location', return_value=('Fixture', '/home/me/repo')), \
                patch.object(git, '_linked_worktree', return_value=None), \
                patch.object(git, '_checked', return_value='/usr/bin/git|git version 2.53.0'), \
                patch.object(git, 'settings_root', return_value='/home/me/.imprint/git-settings'), \
                patch.object(git_private, 'common_dir', return_value='/home/me/repo/.git'), \
                patch.dict(git._wsl_programs, {'Fixture': {}}), \
                patch.dict(os.environ, {'WSLENV': 'USERPROFILE/p'}), \
                patch('subprocess.run', side_effect=run):
            git.result('//wsl.localhost/Fixture/home/me/repo', 'checkout', '-f', 'HEAD', '--', 'f.txt')
        argv, options = ran[-1]
        at = argv.index('imprint-git')
        self.assertEqual(argv[at - 3:at], ['sh', '-c', git_private.SCRIPT])
        self.assertEqual(argv[at + 1:at + 6], ['/home/me/.imprint/git-settings', '/home/me/repo/.git', '0',
                                               '/usr/bin/git|git version 2.53.0', 'git'])
        self.assertEqual(argv[-5:], ['checkout', '-f', 'HEAD', '--', 'f.txt'])
        self.assertEqual(options['env']['WSLENV'], 'USERPROFILE/p:IMPRINT_GIT_SETTINGS')
        import base64
        self.assertEqual(base64.b64decode(options['env']['IMPRINT_GIT_SETTINGS']), git_private.settings_copy(listing))
        self.assertFalse(any('example.com' in arg or arg.startswith('IMPRINT_GIT_SETTINGS=') for arg in argv))

if __name__ == '__main__':
    unittest.main()
