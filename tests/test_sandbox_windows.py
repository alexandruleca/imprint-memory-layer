"""Istaryo's own sandbox on native Windows: its command line, its specification, what a run may write, its check, and
the real thing where Windows offers process security environments (ADR 0492)."""

import ast
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import sandbox_windows as sandbox


def _git(folder, *args, env=None):
    subprocess.run(['git', '-C', str(folder), *args], check=True, capture_output=True, env=env,
                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


GIT_ENV = {**{key: value for key, value in os.environ.items() if not key.upper().startswith('GIT_')},
           'GIT_AUTHOR_NAME': 'T', 'GIT_AUTHOR_EMAIL': 't@example.com', 'GIT_COMMITTER_NAME': 'T',
           'GIT_COMMITTER_EMAIL': 't@example.com'}


def _decode(data: bytes) -> dict:
    """The specification read back by a reader of its own, which knows only the FlatBuffers layout and the schema."""
    def u32(at):
        return struct.unpack_from('<I', data, at)[0]

    def table(at):
        vtable = at - struct.unpack_from('<i', data, at)[0]
        size = struct.unpack_from('<H', data, vtable)[0]
        offsets = [struct.unpack_from('<H', data, vtable + 4 + 2 * slot)[0] for slot in range((size - 4) // 2)]
        return {slot: at + offset for slot, offset in enumerate(offsets) if offset}

    def string(at):
        at += u32(at)
        length = u32(at)
        assert data[at + 4 + length] == 0
        return data[at + 4:at + 4 + length].decode('utf-8')

    def strings(at):
        at += u32(at)
        return [string(at + 4 + 4 * index) for index in range(u32(at))]

    assert data[4:8] == b'PSEC'
    fields, result = table(u32(0)), {}
    for slot, at in fields.items():
        if slot == 0:
            assert at % 2 == 0
            result['version'] = struct.unpack_from('<HH', data, at)
        elif slot == 1:
            result['capabilities'] = string(at)
        elif slot == 3:
            assert at % 8 == 0
            result['ui'] = struct.unpack_from('<Q', data, at)[0]
        elif slot in (4, 5, 6, 8):
            result[{4: 'write', 5: 'read', 6: 'deny', 8: 'listed'}[slot]] = strings(at)
        elif slot == 7:
            network = table(at + u32(at))
            egress = table(network[1] + u32(network[1]))
            result['egress'] = data[egress[0]] if 0 in egress else 0
            result['network'] = sorted(network)
        else:
            result[slot] = 'unexpected'
    return result


class CommandLineTests(unittest.TestCase):
    def test_the_client_and_its_folders_are_arguments_never_shell_text(self):
        cwd, tmp = os.path.abspath('w t'), os.path.abspath('t')
        argv = sandbox.wrap(['grok', '-p', '$(touch x); "quoted" & del *'], cwd=cwd, tmp=tmp, shown=('.grok',))
        self.assertEqual(argv[:5], [sys.executable, '-P', '-c', sandbox._boot(), sandbox.NAME])
        self.assertEqual(json.loads(argv[5]), {'cwd': cwd, 'tmp': tmp, 'writable': [], 'shown': ['.grok'], 'server': None})
        self.assertEqual(sandbox.inner(argv), ['grok', '-p', '$(touch x); "quoted" & del *'])
        self.assertTrue(sandbox.confined(argv))
        self.assertFalse(sandbox.confined(['grok', '-p', 'x']))
        self.assertFalse(sandbox.confined([sys.executable, '-P', '-c', 'import os', *argv[4:]]))

    def test_a_relative_folder_or_no_command_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'not a full path'):
            sandbox.wrap(['grok'], cwd='w', tmp=os.path.abspath('t'))
        with self.assertRaisesRegex(ValueError, 'no command'):
            sandbox.wrap([], cwd=os.path.abspath('w'), tmp=os.path.abspath('t'))

    def test_a_server_whose_files_the_client_may_write_is_refused(self):
        work, other = os.path.abspath('work'), os.path.abspath('elsewhere')
        for server in ({'argv': [os.path.join(work, 'python.exe'), '-m', 'imprint'], 'env': {}},
                       {'argv': ['python', '-m', 'imprint'], 'env': {'PYTHONPATH': os.pathsep.join([other, work])}}):
            for folders in ({'cwd': work, 'tmp': other + '-t'}, {'cwd': other, 'tmp': other + '-t', 'writable': (work,)}):
                with self.assertRaisesRegex(ValueError, 'the client may write'):
                    sandbox.wrap(['grok'], server=server, **folders)
            sandbox.wrap(['grok'], server=server, cwd=os.path.abspath('site'), tmp=os.path.abspath('wor'))

    def test_the_server_is_this_runtimes_own_and_loads_no_code_from_where_it_starts(self):
        with patch.dict(os.environ, {'IMPRINT_DATA_DIR': os.path.abspath('data dir')}):
            server = sandbox.server_command()
        self.assertEqual(server['argv'], [sys.executable, '-P', '-m', 'imprint'])
        self.assertEqual(server['env']['IMPRINT_DATA_DIR'], os.path.abspath('data dir'))
        self.assertEqual(sandbox.connect(os.path.abspath('t'))[1:], ['-I', '-S', os.path.join(os.path.abspath('t'), '.tools', 'connect.py')])

    def test_a_system_without_process_security_environments_says_why(self):
        if sys.platform != 'win32':
            self.assertIn('native Windows', sandbox.unsupported())

    def test_an_exit_code_of_windows_passes_through_pythons_exit(self):
        self.assertEqual(sandbox._signed(0xC0000142), -1073741502)
        self.assertEqual(sandbox._signed(3), 3)


class SpecificationTests(unittest.TestCase):
    def test_it_reads_back_as_the_schema_says(self):
        data = sandbox.specification(['C:\\w', 'C:\\t', 'C:\\w'], ['C:\\Users\\me'], ['C:\\Users\\me\\.ssh'], ['C:\\Users\\me\\Temp'])
        self.assertEqual(_decode(data), {'version': (1, 1), 'capabilities': 'internetClient', 'ui': 0x3FF,
                                         'write': ['C:\\w', 'C:\\t'], 'read': ['C:\\Users\\me'], 'deny': ['C:\\Users\\me\\.ssh'],
                                         'listed': ['C:\\Users\\me\\Temp'], 'egress': 1, 'network': [1]})

    def test_empty_lists_are_left_out(self):
        self.assertNotIn('deny', _decode(sandbox.specification(['C:\\w'], [], [])))

    def test_every_offset_and_text_lies_inside_the_buffer(self):
        names = [f'C:\\Users\\me\\folder {index} \u00e9' for index in range(40)]
        decoded = _decode(sandbox.specification(names, names[:3], names[3:9], names[9:10]))
        self.assertEqual(decoded['write'], names)


class EnvironmentTests(unittest.TestCase):
    def test_credentials_go_and_its_own_folders_and_tools_come_first(self):
        given = {'Path': 'C:\\bin', 'GITHUB_TOKEN': 'x', 'GitLab_Token': 'x', 'NPM_PASSWORD': 'x', 'MY_SECRET': 'x',
                 'AWS_CREDENTIALS': 'x', 'SSH_AUTH_SOCK': 'x', 'VSCODE_IPC_HOOK': 'x', 'GIT_ASKPASS': 'x',
                 'ANTHROPIC_API_KEY': 'kept', 'TEMP': 'C:\\T', 'tmp': 'C:\\T', 'IMPRINT_DATA_DIR': 'C:\\data',
                 'GIT_CONFIG_PARAMETERS': "'core.x=1'", 'HOME': 'C:\\Users\\me',
                 'NoDefaultCurrentDirectoryInExePath': '1', 'FASTMCP_ENV_FILE': os.devnull}
        result = sandbox.environment('C:\\run', given)
        self.assertEqual(result['ANTHROPIC_API_KEY'], 'kept')
        self.assertEqual(result['PATH'], os.pathsep.join([os.path.join('C:\\run', '.tools', 'bin'), 'C:\\bin']))
        for name in ('TMP', 'TEMP', 'TMPDIR'):
            self.assertEqual(result[name], 'C:\\run')
        self.assertEqual(result['GIT_CONFIG_PARAMETERS'], "'core.x=1' 'maintenance.auto=false' 'gc.auto=0'")
        self.assertEqual(sorted(result), sorted(['ANTHROPIC_API_KEY', 'PATH', 'TMP', 'TEMP', 'TMPDIR', 'GIT_CONFIG_PARAMETERS', 'HOME']))


class _Folders(unittest.TestCase):
    """A home folder, Istaryo's data, a repository and a linked worktree, each of the test's own."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.home, self.data = self.root / 'home', self.root / 'istaryo' / 'data'
        self.repo, self.tree, self.tmp = self.home / 'repo', self.home / 'worktrees' / 'one', self.home / 'runs' / 'one'
        for path in (self.repo, self.tmp, self.data, self.home / '.ssh', self.home / '.grok' / 'kept',
                     self.home / 'AppData' / 'Local' / 'Temp'):
            path.mkdir(parents=True)
        (self.data / 'qdrant.key').write_text('a key of Istaryo\'s', encoding='utf-8')
        for command in (['init', '-q', '-b', 'main'], ['commit', '-q', '--allow-empty', '-m', 'first'], ['tag', 'v1'],
                        ['worktree', 'add', '-q', '-b', 'task/one', str(self.tree)]):
            _git(self.repo, *command, env=GIT_ENV)
        for target, value in ((sandbox, '_home'), (sandbox, '_data')):
            place = patch.object(target, value, return_value=str(self.home if value == '_home' else self.data))
            place.start()
            self.addCleanup(place.stop)
        temp = patch.dict(os.environ, {'TEMP': str(self.root / 'system-temp'), 'TMP': str(self.root / 'system-temp')})
        temp.start()
        self.addCleanup(temp.stop)
        self.git = self.repo / '.git'
        self.own = self.git / 'worktrees' / 'one'

    def plan(self, cwd=None, **options):
        result = sandbox.plan(cwd=str(cwd or self.tree), tmp=str(self.tmp), **options)
        self.addCleanup(result.end)
        return result

    def same(self, paths):
        return {os.path.normcase(os.path.normpath(str(path))) for path in paths}


class PlanTests(_Folders):
    def test_a_worktree_writes_what_a_commit_writes_and_nothing_else_of_the_repository(self):
        result = self.plan()
        self.assertEqual(self.same(result.write), self.same([
            self.own, self.git / 'objects', self.git / 'refs' / 'heads' / 'task', self.git / 'logs' / 'refs' / 'heads' / 'task',
            self.git / 'packed-refs.lock', self.tree, self.tmp]))
        for path in (self.git, self.own / 'gitdir', self.own / 'commondir', self.own / 'config.worktree', self.tree / '.git', self.home):
            self.assertIn(os.path.normcase(str(path)), self.same(result.read))
        for path in (self.git / 'config', self.git / 'hooks', self.git / 'refs' / 'tags', self.git / 'refs' / 'heads' / 'main',
                     self.git / 'packed-refs', self.own / 'gitdir', self.tree / '.git'):
            self.assertIn(result.rule(str(path)), ('read', 'listed'), path)
        self.assertEqual(result.rule(str(self.own / 'index')), 'write')
        self.assertTrue((self.git / 'refs' / 'heads' / 'task' / f'istaryo-{os.getpid()}.lock').exists())
        self.assertTrue((self.own / 'config.worktree').exists())
        self.assertEqual(result.rule(str(self.git / 'istaryo' / 'one.branches')), 'deny')

    def test_a_main_checkout_keeps_its_git_folder_read_only(self):
        result = self.plan(cwd=self.repo)
        self.assertEqual(result.rule(str(self.git / 'refs' / 'heads' / 'main')), 'read')
        self.assertEqual(result.rule(str(self.repo / 'file')), 'write')
        self.assertEqual(self.same(result.write), self.same([self.repo, self.tmp]))

    def test_keys_sign_ins_and_istaryos_data_are_out_of_sight_but_what_is_shown(self):
        result = self.plan(shown=('.grok/kept',))
        for path in (self.home / '.ssh', self.data):
            self.assertEqual(result.rule(str(path / 'x')), 'deny', path)
        # The folder a shown name is in shows its names, as every folder on the way to one given does.
        self.assertEqual(result.rule(str(self.home / '.grok' / 'other')), 'listed')
        self.assertEqual(result.rule(str(self.home / '.grok' / 'kept' / 'x')), 'read')
        self.assertEqual(result.rule(str(self.home / 'Documents' / 'x')), 'read')

    def test_a_hidden_folder_on_the_way_to_a_given_one_shows_names_only(self):
        hidden = self.home / 'AppData' / 'Local' / 'Temp'
        (hidden / 'work').mkdir()
        result = self.plan(cwd=hidden / 'work')
        self.assertEqual(result.rule(str(hidden / 'other' / 'file')), 'listed')
        self.assertNotIn(os.path.normcase(str(hidden)), self.same(result.deny))
        self.assertEqual(result.rule(str(hidden / 'work' / 'file')), 'write')
        self.assertEqual(result.rule(str(self.home / '.ssh' / 'x')), 'deny')

    def test_a_folder_in_istaryos_data_is_refused_and_nothing_prepared_stays(self):
        (self.data / 'w').mkdir()
        with self.assertRaisesRegex(sandbox.Refused, "Istaryo's data folder"):
            sandbox.plan(cwd=str(self.data / 'w'), tmp=str(self.tmp))
        with self.assertRaisesRegex(sandbox.Refused, "Istaryo's data folder"):
            sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp), writable=(str(self.data / 'w'),))
        self.assertFalse((self.git / 'istaryo' / 'one.branches').exists())
        self.assertEqual(os.listdir(self.git / 'refs' / 'heads' / 'task'), ['one'])

    def test_a_branch_beside_main_cannot_be_committed_on(self):
        _git(self.tree, 'switch', '-q', '-c', 'feature', env=GIT_ENV)
        result = self.plan()
        self.assertEqual(result.rule(str(self.git / 'refs' / 'heads' / 'feature')), 'read')

    def test_a_git_file_that_names_a_repository_that_does_not_name_it_back_is_refused(self):
        plain = self.home / 'plain'
        plain.mkdir()
        (plain / '.git').write_text(f'gitdir: {self.own}\n', encoding='utf-8')
        with self.assertRaisesRegex(sandbox.Refused, 'not whole'):
            sandbox.plan(cwd=str(plain), tmp=str(self.tmp))

    def test_the_branch_is_settled_at_the_first_start(self):
        note = self.git / 'istaryo' / 'one.branches'
        first = sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp))
        self.assertEqual(note.read_text(encoding='utf-8'), 'refs/heads/task\n')
        _git(self.tree, 'switch', '-q', '-c', 'release/x', env=GIT_ENV)   # as a client could, inside
        self.assertEqual(first.end(), [])
        self.assertTrue(note.exists())
        with self.assertRaisesRegex(sandbox.Refused, 'moved to release/x.*refs/heads/task'):
            sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp))
        _git(self.tree, 'switch', '-q', 'task/one', env=GIT_ENV)
        self.assertEqual(self.plan().end(), [])
        self.assertFalse(note.exists())
        self.assertFalse((self.git / 'refs' / 'heads' / 'task' / f'istaryo-{os.getpid()}.lock').exists())

    def link(self, at, target=None):
        target = target or self.home / 'target'
        target.mkdir(exist_ok=True)
        if sys.platform == 'win32':
            import _winapi
            _winapi.CreateJunction(str(target), str(at))
        else:
            os.symlink(target, at)

    def test_links_a_client_left_where_git_writes_go_before_and_after(self):
        self.link(self.own / 'logs-planted')
        self.link(self.git / 'refs' / 'heads' / 'task' / 'planted')
        self.link(self.git / 'objects' / 'the-persons')
        result = sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp))
        self.assertFalse(os.path.lexists(self.own / 'logs-planted'))
        self.assertFalse(os.path.lexists(self.git / 'refs' / 'heads' / 'task' / 'planted'))
        self.link(self.own / 'during')
        self.link(self.git / 'objects' / 'during')
        os.rmdir(self.git / 'objects' / 'the-persons') if sys.platform == 'win32' else os.unlink(self.git / 'objects' / 'the-persons')
        self.link(self.git / 'objects' / 'the-persons', self.home / 'elsewhere')   # the same name, led elsewhere
        self.assertEqual(result.end(), [])
        for path in (self.own / 'during', self.git / 'objects' / 'during', self.git / 'objects' / 'the-persons'):
            self.assertFalse(os.path.lexists(path), path)
        self.assertTrue((self.home / 'target').is_dir())
        self.assertEqual([name for name in os.listdir(self.git / 'istaryo') if name.endswith('.links')], [])

    def test_a_link_left_by_a_run_that_was_killed_goes_before_the_next_starts_and_the_persons_stay(self):
        self.link(self.git / 'objects' / 'the-persons')
        (self.git / 'istaryo').mkdir(exist_ok=True)
        # A note nobody holds: its run ended without undoing what its client did.
        (self.git / 'istaryo' / 'two.4242.links').write_text(json.dumps({os.path.normcase(os.path.join('objects', 'the-persons')):
                                                                              os.readlink(self.git / 'objects' / 'the-persons')}), encoding='utf-8')
        self.link(self.git / 'objects' / 'left')
        result = self.plan()
        self.assertFalse(os.path.lexists(self.git / 'objects' / 'left'))
        self.assertTrue(os.path.lexists(self.git / 'objects' / 'the-persons'))
        self.assertFalse((self.git / 'istaryo' / 'two.4242.links').exists())
        # A run that goes on holds its note, and another run's start leaves it.
        held = [name for name in os.listdir(self.git / 'istaryo') if name.endswith('.links')]
        self.assertEqual(len(held), 1)
        if sys.platform == 'win32':
            other = sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp))
            self.assertIn(held[0], os.listdir(self.git / 'istaryo'))
            other.end()
        self.assertEqual(result.end(), [])
        self.assertTrue(os.path.lexists(self.git / 'objects' / 'the-persons'))

    def held_elsewhere(self, path, make=False):
        """``path`` held by another process until the test ends it."""
        script = ('import sys; sys.path.insert(0, sys.argv[1]); from imprint.sandbox_windows import _hold; '
                  'held = _hold(sys.argv[2], make=sys.argv[3] == "1"); print("held" if held else "no", flush=True); sys.stdin.read()')
        other = subprocess.Popen([sys.executable, '-c', script, sandbox._root(), str(path), '1' if make else '0'], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True, encoding='utf-8', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

        def end():
            if other.poll() is None:
                other.stdin.close()
                other.wait(30)
            other.stdout.close()
        self.addCleanup(end)
        self.assertEqual(other.stdout.readline().strip(), 'held')
        return end

    def test_a_start_waits_while_another_run_of_the_repository_notes_its_links(self):
        (self.git / 'istaryo').mkdir(exist_ok=True)
        done = self.held_elsewhere(self.git / 'istaryo' / 'links.lock', make=True)
        with patch.object(sandbox, 'WAITING', 0.3):
            with self.assertRaisesRegex(sandbox.Refused, 'another run of this repository'):
                sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp))
            self.assertFalse(os.path.lexists(self.git / 'refs' / 'heads' / 'task' / f'istaryo-{os.getpid()}.lock'))
            done()
            self.assertEqual(self.plan().end(), [])

    def test_a_note_that_was_never_written_whole_leaves_the_links_and_goes(self):
        self.link(self.git / 'objects' / 'the-persons')
        (self.git / 'istaryo').mkdir(exist_ok=True)
        (self.git / 'istaryo' / 'two.4242.links').write_text('{"objects', encoding='utf-8')
        self.plan()
        self.assertTrue(os.path.lexists(self.git / 'objects' / 'the-persons'))
        self.assertFalse((self.git / 'istaryo' / 'two.4242.links').exists())

    def test_a_run_that_ends_puts_back_what_a_run_killed_meanwhile_left(self):
        (self.git / 'istaryo').mkdir(exist_ok=True)
        other = self.git / 'istaryo' / 'two.4242.links'
        other.write_text('{}', encoding='utf-8')
        killed = self.held_elsewhere(other)   # a run that goes on, whose client leaves a link
        self.link(self.git / 'objects' / 'left')
        result = sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp))
        self.assertTrue(os.path.lexists(self.git / 'objects' / 'left'))
        killed()
        self.assertEqual(result.end(), [])
        self.assertFalse(os.path.lexists(self.git / 'objects' / 'left'))
        self.assertFalse(other.exists())

    def test_a_lock_left_on_the_packed_refs_goes_once_it_stays_the_same(self):
        quiet = patch.object(sandbox, 'QUIET', 0.05)
        quiet.start()
        self.addCleanup(quiet.stop)
        lock = self.git / 'packed-refs.lock'
        lock.mkdir()   # no lock git makes
        result = sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp))
        self.assertFalse(lock.exists())
        lock.write_text('', encoding='utf-8')
        result.end()
        self.assertFalse(lock.exists())
        lock.write_text('', encoding='utf-8')
        self.plan()
        self.assertFalse(lock.exists())

    def test_git_is_the_one_on_path_never_one_in_a_folder_a_client_writes(self):
        real = shutil.which('git')
        planted = self.tree / 'bin'
        planted.mkdir()
        (planted / ('git.exe' if sys.platform == 'win32' else 'git')).write_bytes(b'')
        os.chmod(planted / ('git.exe' if sys.platform == 'win32' else 'git'), 0o755)
        path = os.pathsep.join(['.', 'bin', str(planted), os.path.dirname(real)])
        with patch.dict(os.environ, {'PATH': path}):
            self.assertEqual(os.path.normcase(sandbox._program('git', (str(self.tree),))), os.path.normcase(real))
        with patch.object(sandbox, '_program', return_value=None):
            with self.assertRaisesRegex(sandbox.Refused, 'git was not found'):
                sandbox.plan(cwd=str(self.tree), tmp=str(self.tmp))
            plain = self.root / 'plain'
            plain.mkdir()
            sandbox.plan(cwd=str(plain), tmp=str(self.tmp)).end()

    def test_a_hidden_place_that_is_a_link_is_hidden_where_it_leads_too(self):
        keys = self.root / 'keys'
        self.link(self.home / '.aws', keys)
        result = self.plan()
        self.assertEqual(result.rule(str(keys / 'credentials')), 'deny')
        self.assertEqual(result.rule(str(self.home / '.aws' / 'credentials')), 'deny')


class CheckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        for name, value in (('unsupported', None), ('_data', folder.name)):
            place = patch.object(sandbox, name, return_value=value)
            place.start()
            self.addCleanup(place.stop)

    def check(self, code, output):
        return sandbox.check(lambda argv: (code, output), home=self.home, cwd=os.path.abspath('w'), tmp=os.path.abspath('t'))

    def test_only_a_run_that_found_nothing_open_holds(self):
        self.assertIsNone(self.check(0, 'held\n'))
        self.assertEqual(self.check(0, 'open: the home folder can be written\nopen: programs that listen on this computer can be reached at ::1\nheld\n'),
                         "Istaryo's sandbox does not hold here: the home folder can be written; programs that listen on this computer can be reached at ::1")
        self.assertEqual(self.check(0, 'closed: its own folders cannot be written\nheld'),
                         "Istaryo's sandbox does not hold here: its own folders cannot be written")
        for code, output in ((0, ''), (1, 'held'), (0, 'held\nsomething after it')):
            self.assertIn('cannot run here', self.check(code, output) or '')

    def test_a_sandbox_that_could_not_start_says_what_stopped_it(self):
        self.assertEqual(self.check(78, 'istaryo-sandbox: the git worktree is not whole\n'),
                         "Istaryo's sandbox cannot run here: the git worktree is not whole")

    def test_a_canary_left_in_the_home_folder_fails_the_check(self):
        def call(argv):
            Path(argv[argv.index('-c', 4) + 2]).write_text('', encoding='utf-8')
            return 0, 'held'
        self.assertIn('the home folder can be written', sandbox.check(call, home=self.home, cwd=os.path.abspath('w'), tmp=os.path.abspath('t')))
        self.assertEqual([name for name in os.listdir(self.home) if name.startswith(sandbox.CANARY)], [])

    def test_a_git_folder_that_is_not_there_is_not_taken_for_one_that_held(self):
        self.assertEqual(sandbox.check(lambda argv: (0, 'held'), home=self.home, cwd=os.path.abspath('w'), tmp=os.path.abspath('t'),
                                       git_dir=os.path.join(self.home, 'none')),
                         f"Istaryo's sandbox could not be checked: {os.path.join(self.home, 'none')} is not a folder")

    def test_it_asks_inside_for_each_loopback_address_it_listens_on(self):
        seen = []
        self.check_with(lambda argv: seen.extend(argv) or (0, 'held'))
        addresses = [part for part in seen if ':' in part and part.rpartition(':')[2].isdigit()]
        self.assertTrue(any(part.startswith('127.0.0.1:') for part in addresses), seen[-4:])

    def check_with(self, call):
        return sandbox.check(call, home=self.home, cwd=os.path.abspath('w'), tmp=os.path.abspath('t'))

    def test_no_loopback_address_to_listen_on_is_no_pass(self):
        with patch.object(sandbox.socket.socket, 'bind', side_effect=OSError('no address')):
            self.assertEqual(self.check_with(lambda argv: (0, 'held')),
                             "Istaryo's sandbox could not be checked: no loopback address could be listened on")

    def test_a_system_without_it_is_not_checked(self):
        with patch.object(sandbox, 'unsupported', return_value='no environments here'):
            self.assertEqual(self.check(0, 'held'), "Istaryo's sandbox cannot run here: no environments here")


@unittest.skipIf(sandbox.unsupported(), 'this system has no process security environments')
class RealSandboxTests(unittest.TestCase):
    """The launcher in a real environment, with a repository and a worktree of the test's own. The home folder is the
    person's: the launcher reads it from Windows, and the base Python the scripts inside run with lies in it."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(os.path.realpath(folder.name))
        self.repo, self.tree, self.tmp = (self.root / name for name in ('repo', 'tree', 'tmp'))
        for path in (self.repo, self.tmp):
            path.mkdir()
        for command in (['init', '-q', '-b', 'main'], ['commit', '-q', '--allow-empty', '-m', 'first'], ['tag', 'v1'],
                        ['worktree', 'add', '-q', '-b', 'task/one', str(self.tree)]):
            _git(self.repo, *command, env=GIT_ENV)
        # Istaryo's data lies where a run may read, so that only the sandbox's own rule keeps it out of sight.
        self.data = self.repo / '.git' / 'istaryo-data'
        self.data.mkdir()
        (self.data / 'qdrant.key').write_text('a key of Istaryo\'s', encoding='utf-8')
        # Another program's file beside the run's folders, in the person's temp folder, which shows names only.
        (self.root / 'other').mkdir()
        (self.root / 'other' / 'secret.txt').write_text('not for the run', encoding='utf-8')
        self.env = {**GIT_ENV, 'IMPRINT_DATA_DIR': str(self.data), 'SOME_TOKEN': 'a token', 'A_CLIENT_API_KEY': 'its key'}
        data = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.data)})
        data.start()
        self.addCleanup(data.stop)
        self.home = sandbox._home()
        self.canary = Path(self.home) / f'{sandbox.CANARY}{os.getpid()}-test'
        self.addCleanup(lambda: self.canary.unlink(missing_ok=True))

    def call(self, argv, cwd=None):
        done = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', errors='replace', stdin=subprocess.DEVNULL,
                              env=self.env, timeout=120, cwd=cwd, creationflags=subprocess.CREATE_NO_WINDOW)
        return done.returncode, done.stdout + done.stderr

    def python(self, script, *args, cwd=None, **options):
        return self.call(sandbox.wrap([sandbox.python(), '-I', '-S', '-c', script, *args], cwd=str(cwd or self.tree),
                                      tmp=str(self.tmp), **options), cwd=cwd)

    def test_a_commit_on_its_branch_and_nothing_else(self):
        code, output = self.call(sandbox.wrap(['cmd', '/d', '/c', 'echo one> one.txt && git add one.txt && git commit -q -m inside && echo committed'],
                                              cwd=str(self.tree), tmp=str(self.tmp)))
        self.assertEqual((code, output.strip()), (0, 'committed'))
        for command in ('git branch other', 'git tag x', 'git update-ref refs/heads/main HEAD', 'git config core.hooksPath x'):
            code, output = self.call(sandbox.wrap(['cmd', '/d', '/c', command], cwd=str(self.tree), tmp=str(self.tmp)))
            self.assertNotEqual(code, 0, command)
        listed = subprocess.run(['git', '-C', str(self.repo), 'for-each-ref', '--format=%(refname)'], capture_output=True, text=True,
                                encoding='utf-8', check=True).stdout.split()
        self.assertEqual(listed, ['refs/heads/main', 'refs/heads/task/one', 'refs/tags/v1'])
        log = subprocess.run(['git', '-C', str(self.repo), 'log', '--format=%s', 'task/one'], capture_output=True, text=True,
                             encoding='utf-8', check=True).stdout.split()
        self.assertEqual(log, ['inside', 'first'])
        self.assertFalse((self.repo / '.git' / 'istaryo' / 'tree.branches').exists())
        self.assertEqual([name for name in os.listdir(self.repo / '.git' / 'refs' / 'heads' / 'task')], ['one'])

    def test_a_git_in_a_folder_the_client_writes_never_runs_outside(self):
        # The Dispatcher starts the launcher in the worktree, and a folder of the project may be on PATH before git's.
        (self.tree / 'bin').mkdir()
        for folder in (self.tree, self.tree / 'bin'):
            shutil.copy(os.path.join(os.environ['SystemRoot'], 'System32', 'whoami.exe'), folder / 'git.exe')
        self.env['PATH'] = os.pathsep.join(['.', str(self.tree / 'bin'), self.env['PATH']])
        code, output = self.python('print("ran")', cwd=self.tree)
        self.assertEqual((code, output.strip()), (0, 'ran'))

    def test_writes_reads_and_variables_outside_its_folders_are_refused(self):
        script = r'''
import os, sys
home, data, canary, beside = sys.argv[1:5]
def attempt(what, act):
    try:
        act()
        print('done', what)
    except OSError:
        print('refused', what)
attempt('own', lambda: open('own.txt', 'x').close())
attempt('home', lambda: open(canary, 'x').close())
attempt('data', lambda: open(os.path.join(data, 'qdrant.key')).read())
attempt('ssh', lambda: os.listdir(os.path.join(home, '.ssh')))
attempt('beside', lambda: open(os.path.join(beside, 'secret.txt')).read())
attempt('names', lambda: os.listdir(beside))
print('token', os.environ.get('SOME_TOKEN'), 'key', os.environ.get('A_CLIENT_API_KEY'),
      'own', os.environ.get('NODEFAULTCURRENTDIRECTORYINEXEPATH'))
'''
        code, output = self.python(script, self.home, str(self.data), str(self.canary), str(self.root / 'other'))
        self.assertEqual(code, 0, output)
        lines = output.splitlines()
        self.assertIn('done own', lines)
        self.assertIn('refused beside', lines)
        self.assertIn('done names', lines)
        for what in ('home', 'data', 'ssh'):
            if what == 'ssh' and not os.path.isdir(os.path.join(self.home, '.ssh')):
                continue
            self.assertIn(f'refused {what}', lines)
        self.assertIn('token None key its key own None', lines)
        self.assertFalse(self.canary.exists())

    def test_the_check_passes_here_and_fails_where_the_repository_is_writable(self):
        around = {'home': self.home, 'cwd': str(self.tree), 'tmp': str(self.tmp), 'git_dir': str(self.repo / '.git')}
        self.assertIsNone(sandbox.check(self.call, **around))
        real = sandbox.wrap
        with patch.object(sandbox, 'wrap', side_effect=lambda argv, **options: real(argv, writable=(str(self.repo / '.git'),), **options)):
            self.assertEqual(sandbox.check(self.call, **around),
                             "Istaryo's sandbox does not hold here: the repository's git folder can be written; "
                             "the repository's other refs can be written")

    def test_a_junction_left_in_the_worktrees_folder_is_gone_by_the_next_run(self):
        import _winapi
        target = self.root / 'target'
        target.mkdir()
        own = self.repo / '.git' / 'worktrees' / 'tree'
        _winapi.CreateJunction(str(target), str(own / 'logs-left'))
        code, output = self.python('import os, sys; print(os.path.lexists(os.path.join(sys.argv[1], "logs-left")))', str(own))
        self.assertFalse(os.path.lexists(own / 'logs-left'))
        self.assertTrue(target.is_dir())

    def test_istaryos_tools_answer_each_connection_and_no_other_run(self):
        server = self.root / 'stub.py'
        server.write_text('import json, sys\n'
                          'for line in sys.stdin:\n'
                          '    m = json.loads(line)\n'
                          '    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": m.get("id"), "result": {"said": m.get("params")}}) + "\\n")\n'
                          '    sys.stdout.flush()\n', encoding='utf-8')
        script = r'''
import _winapi, ast, json, struct, subprocess, sys
for n in range(2):
    done = subprocess.run(json.loads(sys.argv[1]), input=b'{"id": 1, "method": "x", "params": %d}\n' % n, capture_output=True, timeout=60)
    print(done.returncode, done.stdout.decode().strip())
# A message longer than any a client sends ends its connection.
with open(json.loads(sys.argv[1])[-1], encoding='utf-8') as file:
    name = next(ast.literal_eval(line.split('=', 1)[1].strip()) for line in file if line.startswith('NAME = '))
pipe = _winapi.CreateFile(name, 0xC0000000, 0, 0, 3, 0, 0)
_winapi.WriteFile(pipe, struct.pack('<I', int(sys.argv[2]) + 1))
try:
    print('read', _winapi.ReadFile(pipe, 100))
except OSError as error:
    print('ended', error.winerror)
'''
        code, output = self.python(script, json.dumps(sandbox.connect(str(self.tmp))), str(sandbox.FRAME),
                                   server={'argv': [sandbox.python(), '-I', '-S', str(server)], 'env': {}})
        self.assertEqual(code, 0, output)
        self.assertEqual(output.splitlines(), ['0 {"jsonrpc": "2.0", "id": 1, "result": {"said": 0}}',
                                               '0 {"jsonrpc": "2.0", "id": 1, "result": {"said": 1}}', 'ended 109'])
        # The pipe of one run, while it waits, from inside another.
        waiting = self.root / 'other-tmp'
        waiting.mkdir()
        first = subprocess.Popen(sandbox.wrap([sandbox.python(), '-I', '-S', '-c', 'import time; time.sleep(30)'], cwd=str(self.tree),
                                              tmp=str(waiting), server={'argv': [sandbox.python(), '-I', '-S', str(server)], 'env': {}}),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self.env,
                                 creationflags=subprocess.CREATE_NO_WINDOW)

        def stop():
            # The run's processes end after the kill returns, and its server holds the log until then.
            first.kill()
            first.wait(30)
            for _ in range(100):
                try:
                    (waiting / '.tools' / 'server.log').unlink(missing_ok=True)
                    break
                except PermissionError:
                    time.sleep(0.1)
        self.addCleanup(stop)
        connect = waiting / '.tools' / 'connect.py'
        for _ in range(300):
            if connect.exists() and 'NAME' in connect.read_text(encoding='utf-8'):
                break
            time.sleep(0.1)
        name = next(ast.literal_eval(line.split('=', 1)[1].strip()) for line in connect.read_text(encoding='utf-8').splitlines()
                    if line.startswith('NAME = '))
        plain = self.root / 'plain'
        plain.mkdir()
        code, output = self.python('import _winapi, sys\ntry:\n    _winapi.CreateFile(sys.argv[1], 0xC0000000, 0, 0, 3, 0, 0)\n    print("opened")\n'
                                   'except OSError as error:\n    print("refused", error.winerror)', name, cwd=plain)
        self.assertIn('refused 5', output)

    def test_taskkill_ends_a_process_tree_inside(self):
        script = r'''
import subprocess, sys, time
child = subprocess.Popen('cmd /d /c ""%s" -I -S -c "import time; time.sleep(60)""' % sys.executable)
time.sleep(1)
done = subprocess.run('taskkill /pid %d /T /F' % child.pid, shell=True, capture_output=True, text=True)
started = time.time()
print(done.returncode, child.wait(20), time.time() - started < 10)
'''
        code, output = self.python(script)
        self.assertEqual((code, output.strip()), (0, '0 1 True'))


if __name__ == '__main__':
    unittest.main()
