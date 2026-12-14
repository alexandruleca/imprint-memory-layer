"""install.sh puts the istaryo command and its imprint alias on PATH.

Runs the installer end to end against a fixture release served by a fake
curl, in a disposable HOME: both names link the release's bin/imprint, and a
second run (an update) keeps them so.
"""
import hashlib
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The release binary: records how it was called, as the installer runs it.
FAKE_IMPRINT = '#!/bin/sh\necho "$(basename "$0") $*" >> "$HOME/calls.log"\n'
FAKE_UV = '#!/bin/sh\necho "uv 0.0.0"\n'
FAKE_CURL = '''#!/bin/sh
# curl -fsSL URL -o OUT: serve the fixture release.
url=""; out=""
while [ $# -gt 0 ]; do
    case "$1" in -o) out="$2"; shift 2 ;; -*) shift ;; *) url="$1"; shift ;; esac
done
cp "$FIXTURE/$(basename "$url")" "$out"
'''


@unittest.skipUnless(platform.system() == 'Linux' and shutil.which('bash') and shutil.which('rsync'),
                     'install.sh on Linux, with rsync')
class InstallShCommandTests(unittest.TestCase):
    def test_links_istaryo_and_imprint_to_the_same_binary(self):
        arch = {'x86_64': 'amd64', 'amd64': 'amd64', 'aarch64': 'arm64', 'arm64': 'arm64'}[platform.machine().lower()]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            home, fixture, tools = work / 'home', work / 'fixture', work / 'tools'
            for path in (home, fixture, tools):
                path.mkdir()
            name = f'imprint-linux-{arch}'
            tree = work / 'tree' / name
            (tree / 'bin').mkdir(parents=True)
            (tree / 'requirements.txt').write_text('fixture\n')
            for rel, text in (('bin/imprint', FAKE_IMPRINT), ('bin/uv', FAKE_UV)):
                (tree / rel).write_text(text)
                (tree / rel).chmod(0o755)
            (tree / 'bin/istaryo').symlink_to('imprint')
            archive = fixture / f'{name}.tar.gz'
            with tarfile.open(archive, 'w:gz') as tar:
                tar.add(tree, arcname=name)
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            (fixture / 'SHA256SUMS').write_text(f'{digest}  {archive.name}\n')
            (tools / 'curl').write_text(FAKE_CURL)
            (tools / 'curl').chmod(0o755)
            env = {'HOME': str(home), 'FIXTURE': str(fixture), 'PATH': f'{tools}{os.pathsep}{os.environ["PATH"]}',
                   'IMPRINT_ASSUME_YES': '1'}

            install = home / '.local/share/imprint/bin/imprint'
            for run in ('install', 'update'):
                with self.subTest(run):
                    result = subprocess.run(['bash', str(ROOT / 'install.sh'), '--version', 'v9.9.9', '--non-interactive'],
                                            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    for command in ('istaryo', 'imprint'):
                        link = home / '.local/bin' / command
                        self.assertTrue(link.is_symlink(), f'{link} is not a link')
                        self.assertEqual(Path(os.readlink(link)), install)
                    self.assertEqual(os.readlink(install.parent / 'istaryo'), 'imprint')
            calls = (home / 'calls.log').read_text().splitlines()
            self.assertEqual(calls, ['imprint bootstrap --non-interactive', 'imprint setup'] * 2)
            # Both names run the one program.
            for command in ('istaryo', 'imprint'):
                subprocess.run([str(home / '.local/bin' / command), 'version'], env=env, check=True, timeout=30)
            self.assertEqual((home / 'calls.log').read_text().splitlines()[-2:], ['istaryo version', 'imprint version'])


if __name__ == '__main__':
    unittest.main()
