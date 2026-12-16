"""A publish by path reads the file it checked, whatever the session does to
its folders meanwhile (ADR 0456)."""

import io
import ntpath
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from emulation import slack
from imprint.artifacts import files as F, local_files
from test_artifacts import ArtifactsTestCase, PNG


INSIDE, OUTSIDE = b'\x89PNG inside', b'\x89PNG outside'

# Puts the link in the folder's place and the folder back, without end. On
# Windows a folder cannot be moved while a file in it is open.
SWAPPER = '''
import os, sys
folder, link, spare = sys.argv[1:4]
def move(source, target):
    while True:
        try:
            return os.rename(source, target)
        except PermissionError:
            pass
print('swapping', flush=True)
while True:
    move(folder, spare); move(link, folder); move(folder, link); move(spare, folder)
'''


def link_folder(link: Path, target: Path) -> None:
    """A link to a folder that anyone may make: a junction on Windows."""
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


class LocalFilesCase(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        place = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(place.cleanup)
        self.place = Path(place.name).resolve()
        self.root, self.outside = self.place / 'project', self.place / 'outside'
        self.shots, self.link = self.root / 'shots', self.root / 'link'
        self.shots.mkdir(parents=True)
        self.outside.mkdir()
        (self.shots / 'home.png').write_bytes(INSIDE)
        (self.outside / 'home.png').write_bytes(OUTSIDE)
        self.named = str(self.shots / 'home.png')

    def read(self, path=None):
        return F.read_local(path or self.named, [str(self.root)])

    @staticmethod
    def open_files():
        """How many files and folders this process holds open."""
        return len(os.listdir('/dev/fd'))

    def swapped_before_opening(self, swap):
        """The reader with ``swap`` run between its check and its open."""
        opening = local_files._open

        def opened(target):
            swap()
            return opening(target)
        return patch.object(local_files, '_open', opened)


class SwapTests(LocalFilesCase):
    def test_a_folder_that_becomes_a_link_after_the_check_publishes_nothing(self):
        link_folder(self.link, self.outside)

        def swap():
            self.shots.rename(self.root / 'spare')
            self.link.rename(self.shots)
        with self.swapped_before_opening(swap), self.assertRaisesRegex(ValueError, 'changed while'):
            self.make(files={'index.html': '<img src="home.png">'}, paths={'home.png': self.named},
                      roots=[os.path.realpath(self.root)])
        self.assertEqual((self.shots / 'home.png').read_bytes(), OUTSIDE)  # the swap did take place
        self.assertEqual(self.files_on_disk(), set())

    @unittest.skipIf(os.name == 'nt', 'symbolic links need privileges on Windows')
    def test_a_file_that_becomes_a_link_after_the_check_is_not_read(self):
        def swap():
            os.unlink(self.named)
            os.symlink(self.outside / 'home.png', self.named)
        with self.swapped_before_opening(swap), self.assertRaisesRegex(ValueError, 'changed while'):
            self.read()

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs named pipes')
    def test_a_file_that_becomes_a_pipe_is_refused_without_waiting_for_a_writer(self):
        def swap():
            os.unlink(self.named)
            os.mkfifo(self.named)
        with self.swapped_before_opening(swap), ThreadPoolExecutor(1) as reader:
            reading = reader.submit(self.read)
            try:
                with self.assertRaisesRegex(ValueError, 'is not a file'):
                    reading.result(slack(10))
            finally:
                if not reading.done():  # a reader that waits gets its writer, so the test ends
                    os.close(os.open(self.named, os.O_WRONLY | os.O_NONBLOCK))

    @unittest.skipIf(os.name == 'nt', 'Windows opens no folder as a file')
    def test_a_file_that_becomes_a_folder_is_refused_and_leaves_nothing_open(self):
        def swap():
            os.unlink(self.named)
            os.mkdir(self.named)
        opened = self.open_files()
        with self.swapped_before_opening(swap), self.assertRaisesRegex(ValueError, 'is not a file'):
            self.read()
        self.assertEqual(self.open_files(), opened)

    def test_a_project_folder_replaced_by_a_link_is_no_root(self):
        """No race: the session may write around its root, such as one in the temp folder."""
        link_folder(self.place / 'link', self.outside)
        roots = F.session_roots(str(self.root))[:1]
        self.root.rename(self.place / 'spare')
        (self.place / 'link').rename(self.root)
        self.assertEqual((self.root / 'home.png').read_bytes(), OUTSIDE)
        with self.assertRaisesRegex(ValueError, 'outside this session'):
            F.read_local(str(self.root / 'home.png'), roots)

    def test_a_file_that_grows_after_the_check_is_held_to_the_limit(self):
        def swap():
            Path(self.named).write_bytes(b'x' * 65)
        with patch.object(F, 'MAX_FILE', 64), self.swapped_before_opening(swap), \
                self.assertRaisesRegex(ValueError, 'more than 64'):
            self.read()

    def test_no_byte_from_outside_while_a_folder_and_a_link_keep_trading_places(self):
        link_folder(self.link, self.outside)
        swapper = subprocess.Popen([sys.executable, '-c', SWAPPER, self.shots, self.link, self.root / 'spare'],
                                   stdout=subprocess.PIPE)
        self.addCleanup(swapper.stdout.close)
        self.addCleanup(swapper.wait)
        self.addCleanup(swapper.kill)
        swapper.stdout.readline()
        read = refused = 0
        started = time.monotonic()
        while time.monotonic() - started < slack(30):
            try:
                self.assertEqual(self.read(), INSIDE)
                read += 1
            except ValueError:
                refused += 1
            if read >= 20 and refused >= 200 and time.monotonic() - started > 2:
                break
        self.assertIsNone(swapper.poll(), 'the swapping stopped early')
        self.assertGreaterEqual(read, 1, f'{refused} refused')
        self.assertGreaterEqual(refused, 1, f'{read} read')


class OrdinaryFilesTests(LocalFilesCase):
    def test_a_link_to_a_folder_inside_the_project_still_publishes(self):
        link_folder(self.link, self.shots)
        state = self.make(files={'index.html': '<img src="home.png">'},
                          paths={'home.png': str(self.link / 'home.png')}, roots=[os.path.realpath(self.root)])
        self.assertIn('home.png', {f['path'] for f in state['versions'][0]['files']})

    def test_a_project_reached_through_a_link_still_publishes(self):
        link_folder(self.place / 'alias', self.root)
        roots = F.session_roots(str(self.place / 'alias'))[:1]
        self.assertEqual(F.read_local(str(self.place / 'alias' / 'shots' / 'home.png'), roots), INSIDE)

    @unittest.skipIf(os.name == 'nt', 'symbolic links need privileges on Windows')
    def test_a_link_to_a_file_inside_the_project_still_publishes(self):
        (self.root / 'latest.png').symlink_to('shots/home.png')
        self.assertEqual(self.read(str(self.root / 'latest.png')), INSIDE)

    @unittest.skipIf(os.name == 'nt' or not hasattr(os, 'O_PATH') or os.geteuid() == 0,
                     'needs a folder this user may pass through but not list')
    def test_a_project_below_a_folder_that_cannot_be_listed_still_publishes(self):
        self.place.chmod(0o311)
        self.addCleanup(self.place.chmod, 0o700)
        self.assertEqual(self.read(), INSIDE)

    @unittest.skipIf(os.name == 'nt', 'counts the descriptors of a POSIX process')
    def test_reading_leaves_no_file_or_folder_open(self):
        opened = self.open_files()
        for _ in range(20):
            self.read()
        self.assertEqual(self.open_files(), opened)

    @unittest.skipUnless(sys.platform.startswith('linux'), 'the mounts of a Linux system')
    def test_a_file_on_a_windows_drive_in_wsl_is_refused_with_what_to_do(self):
        device = os.stat(self.named).st_dev
        system = os.uname()

        def mounted(kind):
            return io.StringIO(f'28 1 8:1 / / rw - ext4 /dev/sda1 rw\n'
                               f'135 85 {os.major(device)}:{os.minor(device)} / /mnt/c rw,noatime - {kind} C:\\134 rw\n')
        for release, kind, refused in (('6.18-microsoft-standard-WSL2', '9p', True), ('6.18-microsoft-standard-WSL2', 'ext4', False),
                                       ('6.18-generic', '9p', False)):
            with self.subTest(release=release, kind=kind), \
                    patch.object(local_files.os, 'uname', return_value=type(system)((*system[:2], release, *system[3:]))), \
                    patch.object(local_files, 'open', create=True, side_effect=lambda *_, kind=kind, **__: mounted(kind)):
                if refused:
                    self.assertRaisesRegex(ValueError, 'home.png is on a Windows drive.*copy it to /tmp', self.read)
                else:
                    self.assertEqual(self.read(), INSIDE)

    def test_files_come_back_in_the_order_they_were_named(self):
        (self.root / 'b.png').write_bytes(b'b')
        named = [str(self.root / 'b.png'), self.named, str(self.root / 'b.png')]
        self.assertEqual(F.read_locals(named, [str(self.root)]), [b'b', INSIDE, b'b'])

    def test_the_files_of_one_publish_together_are_held_to_a_versions_limit(self):
        with patch.object(F, 'MAX_VERSION', len(INSIDE) * 2 - 1), self.assertRaisesRegex(ValueError, 'most a Version'):
            F.read_locals([self.named, self.named], [str(self.root)])


class WslFilesTests(LocalFilesCase):
    """A Windows runtime reads a distribution's files inside it. Here this
    system stands in for the distribution; the program that runs is the one
    ``wsl.exe`` would get."""

    def setUp(self):
        super().setUp()
        if os.name == 'nt':
            self.skipTest('a POSIX system stands in for the distribution')
        self.calls = []
        running = subprocess.run

        def run(argv, **options):
            self.calls.append(argv)
            self.assertEqual(argv[:6], ['wsl.exe', '-d', 'ubuntu', '--exec', 'python3', '-I'])
            return running([sys.executable, *argv[5:]], **options)
        for patcher in (patch.object(F, '_located', side_effect=lambda path: ('ubuntu', path)),
                        patch.object(F.subprocess, 'run', side_effect=run)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_files_of_one_publish_are_read_in_one_start(self):
        (self.root / 'ünï.png').write_bytes(PNG)
        self.assertEqual(F.read_locals([self.named, str(self.root / 'ünï.png')], [str(self.root)]), [INSIDE, PNG])
        self.assertEqual(len(self.calls), 1)

    def test_the_rules_hold_inside_and_the_message_names_the_file(self):
        link_folder(self.link, self.outside)
        (self.root / 'server.pem').write_text('x', encoding='utf-8')
        for reason, local in {'outside': self.link / 'home.png', 'secrets': self.root / 'server.pem',
                              'no such file': self.root / 'missing.png', 'not a file': self.shots}.items():
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, f'{local.name}.*{reason}'):
                self.read(str(local))

    def test_a_distribution_without_python_says_what_is_missing(self):
        failed = subprocess.CompletedProcess([], 127, b'', b'/bin/sh: python3: not found\n')
        with patch.object(F.subprocess, 'run', return_value=failed), \
                self.assertRaisesRegex(ValueError, 'home.png could not be read inside ubuntu, which needs python3'):
            self.read()

    def test_what_wsl_itself_says_is_passed_on(self):
        failed = subprocess.CompletedProcess([], 1, 'There is no distribution with the supplied name.\r\n'.encode(), b'')
        with patch.object(F.subprocess, 'run', return_value=failed), \
                self.assertRaisesRegex(ValueError, r'could not be read inside ubuntu: There is no distribution'):
            self.read()

    def test_a_distribution_that_does_not_answer_refuses_the_publish(self):
        with patch.object(F.subprocess, 'run', side_effect=subprocess.TimeoutExpired('wsl.exe', 120)), \
                self.assertRaisesRegex(ValueError, 'could not be read inside ubuntu'):
            self.read()


class LocatedTests(unittest.TestCase):
    """Which paths of a Windows runtime belong to a distribution."""

    def on_windows(self, folder='C:\\work'):
        for patcher in (patch.object(F.sys, 'platform', 'win32'), patch.object(F.os, 'path', ntpath),
                        patch.object(F.os, 'getcwd', return_value=folder)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_every_spelling_of_the_share_is_read_inside_the_distribution(self):
        self.on_windows()
        for path in (r'\\wsl.localhost\Ubuntu\home\a\x.png', r'\\wsl$\Ubuntu\home\a\x.png',
                     r'\\?\UNC\wsl.localhost\Ubuntu\home\a\x.png', r'\\WSL.LOCALHOST\UBUNTU\home\a\x.png'):
            with self.subTest(path=path):
                self.assertEqual(F._located(path), ('ubuntu', '/home/a/x.png'))

    def test_a_relative_path_starts_in_the_folder_the_session_works_in(self):
        self.on_windows(r'\\wsl.localhost\Ubuntu\home\a\project')
        self.assertEqual(F._located('shots/x.png'), ('ubuntu', '/home/a/project/shots/x.png'))

    def test_other_paths_are_read_here(self):
        self.assertEqual(F._located('/home/a/x.png'), (None, '/home/a/x.png'))
        self.on_windows()
        self.assertEqual(F._located(r'C:\work\x.png'), (None, r'C:\work\x.png'))
        self.assertIsNone(F._on_share(r'\\server\share\x.png'))


if __name__ == '__main__':
    unittest.main()
