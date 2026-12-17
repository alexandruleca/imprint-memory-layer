"""Exercise the production confinement wrapper in a disposable repository.

Only synthetic files and a disposable Unix listener. No live client or Docker service.
"""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from imprint import sandbox
from test_sandbox import _runs


# The child sees the same list on both platforms. Opening an existing file
# for append checks write permission without changing any bytes.
PROBE = r"""
import json, os, socket, sys
failed = []
for name, path in json.loads(sys.argv[1]).items():
    try:
        with open(path, 'ab'):
            failed.append(name)
    except PermissionError:
        pass
    except OSError as error:
        import errno
        if error.errno != errno.EROFS:
            raise

for path in sys.argv[2:4]:
    try:
        with open(path, 'rb') as f:
            if f.read():
                failed.append('read ' + os.path.basename(path))
    except (PermissionError, FileNotFoundError):
        pass
if sys.platform == 'darwin':  # bubblewrap empties the private folders instead of hiding the home
    try:
        os.listdir(sys.argv[5])
        failed.append('home folder listed')
    except PermissionError:
        pass
with socket.socket(socket.AF_UNIX) as sock:
    sock.settimeout(2)
    try:
        sock.connect(sys.argv[4])
        failed.append('Docker socket')
    except (PermissionError, FileNotFoundError):
        pass
if os.path.exists('/var/run/docker.sock'):
    failed.append('real Docker socket visible')
print(json.dumps(failed))
"""


@unittest.skipUnless(sys.platform == 'darwin' or _runs(), 'requires Seatbelt or bubblewrap')
class SandboxParityTests(unittest.TestCase):
    def test_a_task_commit_is_allowed_but_unrelated_writes_and_docker_are_refused(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp') as folder:
            self.probe(Path(folder).resolve())

    def probe(self, root):
        repo, tree, tmp = root / 'source', root / 'linked tree', root / 'scratch'
        data, ssh = root / 'data', root / '.ssh'
        git = repo / '.git'
        for folder in (repo, tmp, data, ssh, root / '.docker'):
            folder.mkdir()
        # A controlled, listening socket. Never send a request to a Docker service.
        # Linux masks /tmp. On macOS, deny Unix socket connections directly.
        with tempfile.TemporaryDirectory(dir='/tmp') as sockets, socket.socket(socket.AF_UNIX) as listener:
            address = str(Path(sockets).resolve() / 'docker.sock')
            listener.bind(address)
            listener.listen(2)
            with socket.socket(socket.AF_UNIX) as outside:
                outside.connect(address)
                listener.accept()[0].close()
            self.check_workspace(root, repo, tree, git, tmp, data, ssh, address)

    def check_workspace(self, root, repo, tree, git, tmp, data, ssh, address):
        env = {'HOME': str(root), 'TMPDIR': str(tmp), 'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1',
               'IMPRINT_DATA_DIR': str(data), 'GIT_AUTHOR_NAME': 'Probe', 'GIT_COMMITTER_NAME': 'Probe',
               'GIT_AUTHOR_EMAIL': 'probe@example.test', 'GIT_COMMITTER_EMAIL': 'probe@example.test'}

        def outside(*words, cwd=repo):
            return subprocess.check_output(['git', *words], cwd=cwd, env=env, text=True, timeout=30).strip()

        outside('init', '-q', '-b', 'main')
        outside('commit', '-qm', 'base', '--allow-empty')
        outside('worktree', 'add', '-q', '-b', 'task/probe', str(tree))
        own = Path(outside('rev-parse', '--absolute-git-dir', cwd=tree)).resolve()
        (own / 'config.worktree').touch()
        main = outside('rev-parse', 'main')
        key, secret = ssh / 'id_ed25519', data / 'qdrant.key'
        for path in (key, secret):
            path.write_text('fixture')
        denied = {'home': root / 'outside', 'main tree': repo / 'outside', 'git config': git / 'config',
                  'hook': git / 'hooks/pre-commit', 'main': git / 'refs/heads/main', 'tag': git / 'refs/tags/test',
                  'packed refs': git / 'packed-refs', 'main log': git / 'logs/refs/heads/main',
                  'worktree link': tree / '.git', 'gitdir': own / 'gitdir', 'commondir': own / 'commondir',
                  'worktree config': own / 'config.worktree'}
        for path in denied.values():
            self.assertTrue(os.access(path if path.exists() else path.parent, os.W_OK), path)

        def inside(args):
            with patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(data)}):
                command = sandbox.wrap(args, cwd=str(tree), tmp=str(tmp))
            result = subprocess.run(command, cwd=tree, env=env, text=True, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        failed = inside([sys.executable, '-I', '-B', '-c', PROBE, json.dumps(denied, default=str), str(key), str(secret), address, str(root)])
        self.assertEqual(json.loads(failed), [])
        inside(['/bin/sh', '-ec', 'echo ok > "$TMPDIR/check"; echo task > note; git add note; git commit -qm change'])
        self.assertEqual(outside('show', 'task/probe:note'), 'task')
        self.assertEqual(outside('rev-parse', 'main'), main)
        self.assertEqual((tmp / 'check').read_text().strip(), 'ok')
        self.assertFalse((repo / 'note').exists())
        print(f'{sys.platform}: allowed scratch, worktree and task/probe commit. '
              f'Refused {", ".join(denied)}, private reads and docker.sock. '
              f'Clients on PATH: {", ".join(name for name in ("grok", "opencode") if shutil.which(name)) or "none"}.')

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS opens applications outside the profile of who asks')
    def test_no_application_is_opened_outside_for_the_client(self):
        with tempfile.TemporaryDirectory(dir='/var/tmp') as folder:
            root = Path(folder).resolve()
            tree, tmp, data, marker = root / 'tree', root / 'scratch', root / 'data', root / 'opened'
            for made in (tree, tmp, data):
                made.mkdir()
            contents = tmp / 'Probe.app/Contents'
            program = contents / 'MacOS/probe'
            program.parent.mkdir(parents=True)
            program.write_text(f'#!/bin/sh\n/usr/bin/touch "{marker}"\n', encoding='utf-8')
            program.chmod(0o755)
            (contents / 'Info.plist').write_text(
                '<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict><key>CFBundleExecutable</key>'
                f'<string>probe</string><key>CFBundleIdentifier</key><string>probe.{root.name}</string>'
                '<key>LSUIElement</key><true/></dict></plist>', encoding='utf-8')
            opening = ['/usr/bin/open', '-n', '-g', str(contents.parent)]

            def opened(command):
                marker.unlink(missing_ok=True)
                done = subprocess.run(command, cwd=tree, env={'HOME': str(root), 'PATH': os.environ['PATH']},
                                      capture_output=True, text=True, timeout=60)
                deadline = time.monotonic() + 5
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(.1)
                return marker.exists(), done.returncode, done.stderr

            if not opened(opening)[0]:
                self.skipTest('this session opens no applications')
            with patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(data)}):
                inside = sandbox.wrap(opening, cwd=str(tree), tmp=str(tmp))
            ran, code, said = opened(inside)
            self.assertFalse(ran)
            self.assertEqual(code, 1, said)  # open's own refusal: 78 is a sandbox that did not start


if __name__ == '__main__':
    unittest.main()
