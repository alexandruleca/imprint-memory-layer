"""Cross-platform write probe for the Seatbelt candidate (T-g6hp6).

Only synthetic files and a disposable Unix listener. Never launch a client
through this profile. Both clients remain gated by sandbox.unsupported.
"""

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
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


def seatbelt(root: Path, tree: Path, tmp: Path, git: Path, own: Path) -> list[str]:
    """Only paths in this test's newly created repository are suitable here."""
    paths = {'WORK': tree, 'TEMP': tmp, 'OWN': own, 'OBJECTS': git / 'objects', 'TASK': git / 'refs/heads/task',
             'LOG': git / 'logs/refs/heads/task', 'PACK': git / 'packed-refs.lock', 'LINK': tree / '.git',
             'BACK': own / 'gitdir', 'COMMON': own / 'commondir', 'CONFIG': own / 'config.worktree',
             'DATA': root / 'data', 'KEYS': root / '.ssh', 'DOCKER': root / '.docker'}
    args = ['/usr/bin/sandbox-exec']
    for name, path in paths.items():
        args.extend(('-D', f'{name}={path}'))
    return [*args, '-f', str(Path(__file__).with_name('seatbelt-probe.sb').resolve())]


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
            if sys.platform == 'darwin':
                command = [*seatbelt(root, tree, tmp, git, own), *args]
            else:
                with patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(data)}):
                    command = sandbox.wrap(args, cwd=str(tree), tmp=str(tmp))
            result = subprocess.run(command, cwd=tree, env=env, text=True, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        failed = inside([sys.executable, '-I', '-B', '-c', PROBE, json.dumps(denied, default=str), str(key), str(secret), address])
        self.assertEqual(json.loads(failed), [])
        inside(['/bin/sh', '-ec', 'echo ok > "$TMPDIR/check"; echo task > note; git add note; git commit -qm change'])
        self.assertEqual(outside('show', 'task/probe:note'), 'task')
        self.assertEqual(outside('rev-parse', 'main'), main)
        self.assertEqual((tmp / 'check').read_text().strip(), 'ok')
        self.assertFalse((repo / 'note').exists())
        print(f'{sys.platform}: allowed scratch, worktree and task/probe commit. '
              f'Refused {", ".join(denied)}, private reads and docker.sock. '
              f'Clients on PATH: {", ".join(name for name in ("grok", "opencode") if shutil.which(name)) or "none"}.')


if __name__ == '__main__':
    unittest.main()
