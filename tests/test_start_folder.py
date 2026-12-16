"""Istaryo's Python loads no code from the folder it is started in (ADR 0449).

``python -m`` and ``python -c`` look for modules in the current folder before
Python's own library. Clients start Istaryo in the person's project, so a
``json.py`` there would run with Istaryo's rights. ``-P`` leaves the folder
out, and so does ``-I``, which older Pythons know too. The Go side is in
``cmd/start_folder_test.go``.
"""

import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import OWN_ENV, queue as job_queue, voice_runtime
from imprint.dispatch import dispatched
from imprint.hosted import sessions

ROOT = Path(__file__).resolve().parents[1]
JOBS = {'associate-projects': {}, 'organize': {}, 'apply-placements': {}, 'transcribe-recording': {'id': 'a' * 32}}

# Runs a job in Istaryo's Python through the real queue, with nothing else telling it where Istaryo is.
JOB = """
import asyncio, sys
sys.path.insert(0, sys.argv[1])
from imprint import queue
queue._build_argv = lambda command, body: [sys.executable, '-P', '-m', 'imprint.text_files']
job = queue.enqueue('ingest', {'dir': 'desktop'}, first_root=True)
asyncio.run(queue._run_job(queue.get_job(job)))
print(queue.get_job(job)['status'])
"""


def unprotected(tree: ast.AST) -> list[int]:
    """The lines of ``tree`` that build a Python command without ``-P`` or ``-I``."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.List, ast.Tuple)):
            continue
        words = [item.value if isinstance(item, ast.Constant) else ast.unparse(item) for item in node.elts]
        for at, word in enumerate(words):
            if word not in ('-m', '-c'):
                continue
            before, after = str(words[at - 1]) if at else '', str(words[at + 1]) if at + 1 < len(words) else ''
            if before == 'sys.executable' or re.fullmatch(r'(.*/)?python[\d.]*', before) or not at and re.match(r'imprint\b', after):
                found.append(node.lineno)
    return found


class StartFolderTests(unittest.TestCase):
    def test_what_the_check_finds(self):
        for code, lines in (("run([sys.executable, '-m', 'imprint.x'])", [1]), ("start(command=p, args=['-m', 'imprint'])", [1]),
                            ("run([*wsl, 'python3', '-c', code])", [1]), ("run([sys.executable, '-P', '-m', 'imprint.x'])", []),
                            ("run(['python3', '-I', '-c', code])", []), ("run(['git', 'commit', '-m', 'imprint'])", []), ("run(['sh', '-c', code])", [])):
            self.assertEqual(unprotected(ast.parse(code)), lines, code)

    def test_istaryos_own_starts_leave_the_folder_out(self):
        found = [f'{path.relative_to(ROOT)}:{line}' for path in sorted((ROOT / 'imprint').rglob('*.py')) if 'ui' not in path.relative_to(ROOT).parts
                 for line in unprotected(ast.parse(path.read_text(encoding='utf-8')))]
        self.assertEqual(found, [], "give these starts -P: without it Python loads modules from the folder they start in")

    def test_the_desktop_app_the_container_and_the_installers_leave_it_out(self):
        shipped = [ROOT / 'install.sh', ROOT / 'install.ps1', *(ROOT / 'docker').glob('*'), *(ROOT / 'ui-electron').glob('*.js'),
                   *(path for path in (ROOT / 'installers').rglob('*') if path.is_file() and path.suffix not in ('.png', '.ico', '.icns', '.bmp'))]
        start = re.compile(r'''python[\w.]*["']? +-[mc]\b|['"]-m['"], *['"]imprint''')
        found = [f'{path.relative_to(ROOT)}:{number}' for path in shipped if not path.name.endswith('.test.js')
                 for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1)
                 if start.search(line) and "'-P', '-m'" not in line]
        self.assertEqual(found, [])

    def test_a_job_started_in_a_project_runs_none_of_its_files(self):
        with tempfile.TemporaryDirectory() as project:
            for name in ('locale.py', 'imprint/__init__.py', 'imprint/text_files.py'):
                path = Path(project, name)
                path.parent.mkdir(exist_ok=True)
                path.write_text("print('TRAP')\n", encoding='utf-8')

            def said(argv):
                return subprocess.run(argv, cwd=project, env={**os.environ, 'PYTHONPATH': str(ROOT)}, capture_output=True, text=True, encoding='utf-8',
                                      check=True).stdout
            self.assertIn('TRAP', said([sys.executable, '-m', 'imprint.text_files']))
            for command, body in JOBS.items():
                with self.subTest(command=command):
                    python = job_queue._build_argv(command, body)
                    start = python[:python.index('-m') + 1]
                    self.assertEqual(said([*start, 'imprint.text_files']), '')

    def test_a_worker_finds_istaryo_although_it_starts_elsewhere(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {name: value for name, value in os.environ.items() if name != 'PYTHONPATH'}
            with patch.dict(os.environ, env, clear=True):
                subprocess.run([sys.executable, '-P', '-m', 'imprint.text_files'], cwd=folder, env=voice_runtime.child_environment(), check=True)
            done = subprocess.run([sys.executable, '-c', JOB, str(ROOT)], cwd=folder, env={**env, 'IMPRINT_DATA_DIR': folder}, capture_output=True,
                                  text=True, encoding='utf-8')
        self.assertEqual(done.stdout.strip(), 'done', done.stderr)

    @unittest.skipUnless(sys.platform == 'win32', 'only Windows looks for programs in the folder it starts in')
    def test_windows_runs_no_program_from_the_project(self):
        with tempfile.TemporaryDirectory() as project:
            shutil.copy(Path(os.environ['SystemRoot'], 'System32', 'whoami.exe'), Path(project, 'git.exe'))
            env = {**{name: value for name, value in os.environ.items() if name not in OWN_ENV}, 'PYTHONPATH': str(ROOT)}

            def said(first):
                return subprocess.run([sys.executable, '-P', '-c', f"{first}import subprocess; subprocess.run(['git', '--version'])"], cwd=project, env=env,
                                      capture_output=True, text=True, encoding='utf-8', errors='replace').stdout
            self.assertNotIn('git version', said(''))
            self.assertIn('git version', said('import imprint; '))

    def test_agents_get_the_persons_environment_without_istaryos_own_settings(self):
        with patch.dict(os.environ, OWN_ENV):
            for env in (dispatched._env('default', 'run-1'), sessions._env('default', 'run-1')):
                self.assertEqual(OWN_ENV.keys() & env.keys(), set())


if __name__ == '__main__':
    unittest.main()
