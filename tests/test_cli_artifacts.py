"""``imprint artifacts``: the person's view of the workspace's Artifacts from a
terminal (ADR 0406)."""
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from emulation import slack

from imprint import artifacts, cli_artifacts
from imprint.artifacts import state as artifact_state
from imprint.device import current
from imprint.tasks import agent

ROOT = Path(__file__).resolve().parent.parent
AGENT = agent('conversation:one', name='artificer', client='claude-code')
DESCRIPTION = 'A pricing page with three plans. The person reviews its layout and copy.'
PAGE = {'index.html': '<!DOCTYPE html><h1>Plans</h1>', 'css/style.css': 'h1{color:red}'}


class _Terminal(io.StringIO):
    """Standard input as a terminal the person types into."""

    def isatty(self):
        return True


class CliArtifactsTestCase(unittest.TestCase):
    """A data directory of its own, shared with the CLI's process, and two
    workspaces."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.data = self.root / 'data'
        self.data.mkdir()
        (self.data / 'workspace.json').write_text('{"active": "default", "known": ["default", "work"]}')
        environ = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.data), 'IMPRINT_WORKSPACE': ''})
        environ.start()
        self.addCleanup(environ.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)

    def make(self, **overrides) -> dict:
        given = dict(title='Pricing page', description=DESCRIPTION, files=PAGE, actor=AGENT)
        given.update(overrides)
        return artifacts.create(**given)

    def cli(self, *args, code=0, stdin=None) -> tuple[str, str]:
        """``imprint artifacts`` in this process: its output and errors."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch.object(sys, 'stdin', stdin if stdin is not None else io.StringIO()):
            self.assertEqual(cli_artifacts.main(list(args)), code, err.getvalue())
        return out.getvalue(), err.getvalue()

    def process(self, *args, code=0) -> subprocess.CompletedProcess:
        """``imprint artifacts`` as the Go command runs it: a process of its own,
        its input an empty pipe (Windows takes the NUL device for a terminal)."""
        env = {**os.environ, 'PYTHONPATH': str(ROOT)}
        done = subprocess.run([sys.executable, '-m', 'imprint.cli_artifacts', *args], cwd=self.root, env=env,
                              input='', capture_output=True, text=True, encoding='utf-8',
                              timeout=slack(120))
        self.assertEqual(done.returncode, code, done.stderr)
        self.assertNotIn('Traceback', done.stderr)
        return done


class ListTests(CliArtifactsTestCase):
    def test_list_filters_by_project_kind_and_tag(self):
        page = self.make(project_name='shop', tags=['design'])
        notes = self.make(title='Release notes', files={'notes.md': '# Notes'}, project_name='docs')
        out, _ = self.cli('list')
        self.assertIn('2 Artifacts in workspace default:', out)
        self.assertRegex(out, rf"{page['id']}  v1 +page +Pricing page · shop #design · ")
        self.assertRegex(out, rf"{notes['id']}  v1 +document +Release notes · docs · ")
        self.assertEqual(self.cli()[0], out)  # a bare `imprint artifacts` lists
        for args, found in ((('--project', 'SHOP'), [page]), (('--kind', 'Document'), [notes]),
                            (('--tag', 'design'), [page]), (('--text', 'release'), [notes]),
                            (('--project', 'shop', '--kind', 'document'), [])):
            with self.subTest(args=args):
                listed = json.loads(self.cli('list', *args, '--json')[0])
                self.assertEqual([s['id'] for s in listed], [s['id'] for s in found])
        self.assertEqual(self.cli('list', '--tag', 'nothing')[0], 'No Artifacts in workspace default match.\n')

    def test_a_bare_command_takes_list_options(self):
        page = self.make(tags=['design'])
        self.assertEqual([s['id'] for s in json.loads(self.cli('--tag', 'design', '--json')[0])], [page['id']])

    def test_each_workspace_lists_only_its_own(self):
        self.make(workspace='work')
        self.assertEqual(self.cli('list')[0], 'No Artifacts in workspace default.\n')
        self.assertIn('1 Artifact in workspace work:', self.cli('list', '--workspace', 'work')[0])
        _, err = self.cli('list', '--workspace', 'elsewhere', code=1)
        self.assertIn('imprint artifacts: Unknown or invalid workspace: elsewhere', err)
        _, err = self.cli('list', '--workspace', '../etc', code=1)
        self.assertIn('Unknown or invalid workspace', err)

    def test_the_cli_has_no_create_or_publish(self):
        for command in ('create', 'publish', 'edit'):
            with self.subTest(command=command), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as refused:
                cli_artifacts.main([command, 'A-00000'])
            self.assertEqual(refused.exception.code, 2)


class ShowTests(CliArtifactsTestCase):
    def test_show_gives_the_history_with_who_when_task_and_device(self):
        state = self.make(project_name='shop', tags=['design'], task='T-abcde')
        state = artifacts.publish(state['id'], base=state['latest'], files={'css/style.css': 'h1{color:blue}'},
                                  note='Blue heading', actor=agent('conversation:two', name='runesmith',
                                                                    client='codex'))
        state = artifacts.restore(state['id'], 'v1')
        first, second, third = state['versions']
        device = current()['id']
        out, _ = self.cli('show', state['id'].lower())
        self.assertIn(f"{state['id']} · Pricing page\nKind: page · Project: shop · Tags: design\n{DESCRIPTION}\n"
                      'Created ', out)
        self.assertIn('by artificer (claude-code)', out)
        self.assertIn(f"v3 {third['id']} (the latest): entry index.html · 2 files, 42 B", out)
        self.assertRegex(out, r'  css/style\.css +13 B +text/css')
        self.assertIn(f"Open: {artifacts.link(state)} (follows the latest Version)", out)
        self.assertNotIn('This Version:', out)
        self.assertIn('History (3 Versions, oldest first):', out)
        self.assertRegex(out, rf"  v1 +{first['id']}  \d{{4}}-\d\d-\d\d \d\d:\d\d · artificer \(claude-code\) on "
                              rf"{device} \(this device\) · T-abcde\n")
        self.assertIn(f"  v2   {second['id']}", out)
        self.assertIn(f"runesmith (codex) on {device} (this device) · Blue heading\n", out)
        self.assertRegex(out, rf"\* v3 +{third['id']}  .* · you on {device} \(this device\) · Restored v1 "
                              rf"\[restored from {first['id']}\]")

    def test_show_a_version_marks_it_and_links_it(self):
        state = self.make()
        state = artifacts.publish(state['id'], base=state['latest'], files={'app.js': 'console.log(1)'},
                                  note='Add a script', actor=AGENT)
        first = state['versions'][0]
        for ref in ('v1', '1', first['id']):
            with self.subTest(version=ref):
                out, _ = self.cli('show', state['id'], '--version', ref)
                self.assertIn(f"v1 {first['id']}: entry index.html · 2 files", out)
                self.assertIn(f"This Version: {artifacts.link(state, first)}", out)
                self.assertRegex(out, rf"\* v1 +{first['id']}")
        shown = json.loads(self.cli('show', state['id'], '--version', 'v1', '--json')[0])
        self.assertEqual((shown['id'], shown['version']['id'], shown['version_link']),
                         (state['id'], first['id'], artifacts.link(state, first)))
        self.assertEqual(len(shown['versions']), 2)
        _, err = self.cli('show', state['id'], '--version', 'v9', code=1)
        self.assertIn(f"imprint artifacts: {state['id']} has no Version v9", err)
        _, err = self.cli('show', 'A-zzzzz', code=1)
        self.assertIn('No Artifact A-zzzzz', err)

    def test_show_marks_kept_and_pruned_versions(self):
        state = self.make()
        artifacts.keep(state['id'], 'v1')
        with patch.object(artifact_state, 'KEEP_VERSIONS', 1):
            state = artifacts.publish(state['id'], base=state['latest'], files={'a.txt': 'a'}, note='Two',
                                      actor=AGENT)
            state = artifacts.publish(state['id'], base=state['latest'], files={'b.txt': 'b'}, note='Three',
                                      actor=AGENT)
        out, _ = self.cli('show', state['id'], '--version', 'v2')
        self.assertRegex(out, r'v1 .* \[kept\]')
        self.assertRegex(out, r'\* v2 .* · Two \[pruned\]')
        self.assertIn('pruned: only its line in the history is left', out)


class OpenTests(CliArtifactsTestCase):
    def test_open_opens_the_dashboard_link_in_the_browser(self):
        state = self.make()
        state = artifacts.publish(state['id'], base=state['latest'], files={'a.txt': 'a'}, note='Two', actor=AGENT)
        with patch.object(cli_artifacts, '_open_in_browser') as browser:
            out, _ = self.cli('open', state['id'])
            browser.assert_called_once_with(artifacts.link(state))
            self.assertEqual(out, f'Opening {artifacts.link(state)}\n')
            browser.reset_mock()
            first = state['versions'][0]
            self.cli('open', state['id'], '--version', 'v1')
            browser.assert_called_once_with(f"http://127.0.0.1:8420/artifacts/?id={state['id']}&v={first['id']}")
            browser.reset_mock()
            _, err = self.cli('open', 'A-zzzzz', code=1)
            self.assertIn('No Artifact A-zzzzz', err)
            browser.assert_not_called()

    def test_open_names_a_workspace_other_than_the_default(self):
        state = self.make(workspace='work')
        with patch.object(cli_artifacts, '_open_in_browser') as browser:
            opened = json.loads(self.cli('open', state['id'], '--workspace', 'work', '--json')[0])
        self.assertEqual(opened['url'], f"http://127.0.0.1:8420/artifacts/?id={state['id']}&workspace=work")
        browser.assert_called_once_with(opened['url'])

    def test_the_browser_is_the_dashboards_own_launcher(self):
        with patch('imprint.api._launch_browser') as launcher:
            cli_artifacts._open_in_browser('http://127.0.0.1:8420/artifacts/?id=A-00000')
        launcher.assert_called_once_with('http://127.0.0.1:8420/artifacts/?id=A-00000')


class ExportTests(CliArtifactsTestCase):
    def test_export_writes_a_versions_files_into_a_folder_and_never_overwrites(self):
        state = self.make()
        state = artifacts.publish(state['id'], base=state['latest'], files={'css/style.css': 'h1{}', 'app.js': 'x'},
                                  note='Script', actor=AGENT)
        target = self.root / 'out'
        out, _ = self.cli('export', state['id'], '--version', 'v1', '--to', str(target))
        self.assertEqual(out, f"Exported {state['id']} v1 (2 files) to {target}\n")
        self.assertEqual(sorted(str(p.relative_to(target).as_posix()) for p in target.rglob('*') if p.is_file()),
                         ['css/style.css', 'index.html'])
        self.assertEqual((target / 'css' / 'style.css').read_text(), 'h1{color:red}')
        (target / 'index.html').write_text('mine')
        _, err = self.cli('export', state['id'], '--to', str(target), code=1)
        self.assertIn(f'Not exported: {target} already holds css/style.css, index.html; export into an empty '
                      'folder', err)
        self.assertEqual((target / 'index.html').read_text(), 'mine')
        self.assertFalse((target / 'app.js').exists())  # nothing is written when one file is in the way
        (self.root / 'file').write_text('x')
        _, err = self.cli('export', state['id'], '--to', str(self.root / 'file'), code=1)
        self.assertIn('is a file, not a folder', err)

    def test_export_writes_a_zip_when_the_path_ends_in_zip(self):
        state = self.make()
        target = self.root / 'exports' / 'page.ZIP'
        done = json.loads(self.cli('export', state['id'], '--to', str(target), '--json')[0])
        self.assertEqual((done['zip'], done['number'], sorted(done['files'])),
                         (True, 1, ['css/style.css', 'index.html']))
        with zipfile.ZipFile(target) as archive:
            self.assertEqual({name: archive.read(name).decode() for name in archive.namelist()}, PAGE)
        _, err = self.cli('export', state['id'], '--to', str(target), code=1)
        self.assertIn(f'Not exported: {target} already exists', err)
        with zipfile.ZipFile(target) as archive:
            self.assertEqual(len(archive.namelist()), 2)

    def test_export_refuses_a_pruned_version_and_a_file_this_device_lacks(self):
        state = self.make()
        with patch.object(artifact_state, 'KEEP_VERSIONS', 1):
            state = artifacts.publish(state['id'], base=state['latest'], files={'a.txt': 'a'}, note='Two', actor=AGENT)
        _, err = self.cli('export', state['id'], '--version', 'v1', '--to', str(self.root / 'old'), code=1)
        self.assertIn('was pruned', err)
        self.assertFalse((self.root / 'old').exists())
        sha = next(f['sha256'] for f in state['versions'][-1]['files'] if f['path'] == 'a.txt')
        (self.data / 'artifacts' / 'default' / sha[:2] / sha).unlink()
        _, err = self.cli('export', state['id'], '--to', str(self.root / 'new.zip'), code=1)
        self.assertIn('This device does not hold file', err)
        self.assertFalse((self.root / 'new.zip').exists())


class DeleteTests(CliArtifactsTestCase):
    def test_delete_asks_at_the_terminal_first(self):
        state = self.make()
        _, err = self.cli('delete', state['id'], stdin=_Terminal('n\n'), code=1)
        self.assertIn(f"Delete {state['id']} 'Pricing page' and its 1 Version here and on every paired device? "
                      'This cannot be undone. [y/N] ', err)
        self.assertIn(f"Not deleted: {state['id']} stays", err)
        self.assertEqual(artifacts.get(state['id'])['id'], state['id'])
        out, _ = self.cli('delete', state['id'], stdin=_Terminal('y\n'))
        self.assertIn(f"Deleted {state['id']} 'Pricing page'", out)
        with self.assertRaisesRegex(LookupError, 'was deleted'):
            artifacts.get(state['id'])
        _, err = self.cli('show', state['id'], code=1)
        self.assertIn(f"Artifact {state['id']} was deleted", err)

    def test_without_a_terminal_only_yes_deletes(self):
        state = self.make()
        _, err = self.cli('delete', state['id'], code=1)
        self.assertIn(f"Not deleted: no terminal to ask at. Pass --yes to delete {state['id']}", err)
        gone = json.loads(self.cli('delete', state['id'], '--yes', '--json')[0])
        self.assertEqual(gone, {'id': state['id'], 'deleted': True})
        self.assertEqual(artifacts.listing(), [])
        self.assertEqual([p for p in (self.data / 'artifacts' / 'default').rglob('*') if p.is_file()], [])

    def test_a_dispatched_session_cannot_delete(self):
        state = self.make()
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run-1'}):
            _, err = self.cli('delete', state['id'], '--yes', code=1)
        self.assertIn('refused inside a Dispatched session', err)
        self.assertEqual(artifacts.get(state['id'])['id'], state['id'])


class ProcessTests(CliArtifactsTestCase):
    """The commands as the Go command runs them, with a store another
    process wrote."""

    def test_list_show_export_and_delete_as_a_process(self):
        state = self.make(project_name='shop', task='T-abcde')
        listed = self.process('list', '--project', 'shop', '--json')
        self.assertEqual([s['id'] for s in json.loads(listed.stdout)], [state['id']])
        shown = self.process('show', state['id']).stdout
        self.assertIn('History (1 Version, oldest first):', shown)
        self.assertIn('artificer (claude-code) on', shown)
        self.process('export', state['id'], '--to', str(self.root / 'page.zip'))
        self.assertTrue(zipfile.is_zipfile(self.root / 'page.zip'))
        refused = self.process('delete', state['id'], code=1)
        self.assertIn('Pass --yes', refused.stderr)
        self.process('delete', state['id'], '--yes')
        self.assertEqual(json.loads(self.process('list', '--json').stdout), [])
        self.assertIn('usage: imprint artifacts', self.process('--help').stdout)


if __name__ == '__main__':
    unittest.main()
