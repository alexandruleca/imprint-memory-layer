"""Artifacts: Versions each Workspace keeps (ADR 0406), and how agents
publish them through MCP (ADR 0410)."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import artifacts, artifacts_tool, config, tasks
from imprint.artifacts import files as F, store
from imprint.tasks import USER, agent


GITHUB_TOKEN = 'ghp_' + 'A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8'
PNG = b'\x89PNG\r\n\x1a\n' + b'\0' * 64
AGENT = agent('conversation:one', name='artificer', client='claude-code')
OTHER = agent('conversation:two', name='runesmith', client='codex')
DESCRIPTION = 'A pricing page with three plans. The person reviews its layout and copy.'


class ArtifactsTestCase(unittest.TestCase):
    """A data directory of its own, one device, and two workspaces."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.object(store, '_device', return_value='device-a'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': ''})):
            patcher.start()
            self.addCleanup(patcher.stop)
        # Run from a Dispatched session, the fixtures are not one: set_value would refuse them.
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)  # patch.dict puts it back
        os.environ.pop('IMPRINT_SHARE_TOKEN', None)  # restored with the environment
        config.register_workspace('work')

    def make(self, **overrides):
        given = dict(title='Pricing page', description=DESCRIPTION,
                     files={'index.html': '<!DOCTYPE html><h1>Plans</h1>', 'style.css': 'h1{color:red}'},
                     actor=AGENT)
        given.update(overrides)
        return artifacts.create(**given)

    def files_on_disk(self, workspace='default'):
        folder = config.artifacts_files_dir(workspace)
        return {path.name for path in folder.rglob('*') if path.is_file()} if folder.exists() else set()


class CreateAndPublishTests(ArtifactsTestCase):
    def test_create_keeps_the_first_version_and_its_files_once(self):
        state = self.make(project_name='demo', tags=['Design', 'design'])
        self.assertRegex(state['id'], r'^A-[0-9a-hjkmnp-tv-z]{5}$')
        self.assertEqual((state['kind'], state['number'], state['project'], state['tags']), ('page', 1, 'demo', ['design']))
        version = state['versions'][0]
        self.assertEqual(version['entry'], 'index.html')
        self.assertEqual(version['by']['name'], 'artificer')
        self.assertEqual({f['path'] for f in version['files']}, {'index.html', 'style.css'})
        self.assertEqual(self.files_on_disk(), {f['sha256'] for f in version['files']})
        self.assertTrue(config.artifacts_db_path('default').exists())

    def test_publish_carries_files_over_and_removes_the_ones_set_to_none(self):
        state = self.make()
        state = artifacts.publish(state['id'], base=state['latest'], files={'app.js': 'console.log(1)', 'style.css': None},
                                  note='Script instead of style', actor=AGENT)
        self.assertEqual(state['number'], 2)
        self.assertEqual({f['path'] for f in artifacts.version_of(state, None)['files']}, {'index.html', 'app.js'})
        self.assertEqual(artifacts.version_of(state, 'v2')['parent'], state['versions'][0]['id'])

    def test_a_publish_from_a_version_that_is_no_longer_the_latest_is_refused(self):
        first = self.make()
        artifacts.publish(first['id'], base=first['latest'], files={'style.css': 'h1{}'}, note='One', actor=AGENT)
        with self.assertRaisesRegex(artifacts.Conflict, 'newer Version'):
            artifacts.publish(first['id'], base=first['latest'], files={'style.css': 'h2{}'}, note='Two', actor=OTHER)
        for vague in ('', 'latest', 'LATEST'):
            with self.subTest(base=vague), self.assertRaisesRegex(artifacts.Conflict, 'Name the Version you read'):
                artifacts.publish(first['id'], base=vague, files={'style.css': 'h2{}'}, note='Two', actor=OTHER)
            with self.subTest(base=vague), self.assertRaisesRegex(artifacts.Conflict, 'Name the Version you read'):
                artifacts.edit(first['id'], base=vague, edits=[{'old': 'Plans', 'new': 'x'}], note='Two', actor=OTHER)

    def test_a_change_note_title_and_description_are_required(self):
        with self.assertRaisesRegex(ValueError, 'title is required'):
            self.make(title=' ')
        with self.assertRaisesRegex(ValueError, 'description is required'):
            self.make(description='A page.')
        state = self.make()
        with self.assertRaisesRegex(ValueError, 'note is required'):
            artifacts.publish(state['id'], base=state['latest'], files={'style.css': 'h1{}'}, actor=AGENT)
        with self.assertRaisesRegex(ValueError, 'one line'):
            artifacts.publish(state['id'], base=state['latest'], files={'style.css': 'h1{}'}, note='a\nb', actor=AGENT)

    def test_edit_replaces_text_that_occurs_exactly_once(self):
        state = self.make()
        state = artifacts.edit(state['id'], base=state['latest'], edits=[{'old': 'Plans', 'new': 'Pricing'}],
                               note='Heading', actor=AGENT)
        _, _, _, data = artifacts.read_file(state['id'])
        self.assertEqual(data.decode(), '<!DOCTYPE html><h1>Pricing</h1>')
        with self.assertRaisesRegex(ValueError, 'is not in index.html'):
            artifacts.edit(state['id'], base=state['latest'], edits=[{'old': 'Plans', 'new': 'x'}], note='x', actor=AGENT)
        with self.assertRaisesRegex(ValueError, 'occurs 2 times'):
            artifacts.edit(state['id'], base=state['latest'], edits=[{'old': 'h1', 'new': 'h2'}], note='x', actor=AGENT)

    def test_kind_comes_from_the_entry_and_must_fit_it(self):
        self.assertEqual(self.make(files={'notes.md': '# Notes'})['kind'], 'document')
        self.assertEqual(self.make(files={'flow.mmd': 'graph TD; a-->b'})['kind'], 'diagram')
        self.assertEqual(self.make(files={'main.py': 'print(1)'})['kind'], 'code')
        with self.assertRaisesRegex(ValueError, 'Name the entry file'):
            self.make(files={'a.css': 'x', 'b.css': 'y'})
        with self.assertRaisesRegex(ValueError, 'not available yet'):
            self.make(kind='canvas')
        with self.assertRaisesRegex(ValueError, 'not an image'):
            self.make(files={'notes.md': '# Notes'}, kind='image')

    def test_a_kind_given_stays_while_the_entry_does(self):
        state = self.make(files={'flow.md': 'graph TD; a-->b'}, kind='diagram')
        state = artifacts.edit(state['id'], base=state['latest'], edits=[{'old': 'a-->b', 'new': 'a-->c'}],
                               note='Arrow', actor=AGENT)
        self.assertEqual(state['kind'], 'diagram')
        state = artifacts.publish(state['id'], base=state['latest'], files={'notes.txt': 'x'}, note='Notes',
                                  actor=AGENT)
        self.assertEqual(state['kind'], 'diagram')
        state = artifacts.publish(state['id'], base=state['latest'], files={'index.html': '<p></p>'},
                                  entry='index.html', note='A page now', actor=AGENT)
        self.assertEqual(state['kind'], 'page')

    def test_file_paths_inside_an_artifact_stay_relative_and_plain(self):
        for bad in ('../x.html', '/abs.html', 'a\\b.html', '.hidden/x.html', 'a//b.html', 'a b.html'):
            with self.subTest(path=bad), self.assertRaises(ValueError):
                self.make(files={bad: '<p>x</p>'}, entry=bad)


class ConcurrencyAndPruningTests(ArtifactsTestCase):
    def test_two_versions_made_from_one_base_on_two_devices_keep_the_same_number(self):
        state = self.make()
        base = state['latest']
        uid = state['uid']
        mine = artifacts.publish(state['id'], base=base, files={'style.css': 'h1{color:blue}'}, note='Blue', actor=AGENT)
        # The other device published from the same base before the two met:
        # its event arrives as it was written there.
        with store.writing('default') as conn:
            store.append(conn, uid, 'published', {
                'version': 'vtheirs00001', 'number': 2, 'parent': base, 'note': 'Green', 'task': None,
                'entry': 'index.html', 'kind': 'page', 'files': artifacts.version_of(mine, 'v1')['files']},
                {**OTHER, 'device': 'device-b'})
            state = store.project(conn, uid)
        twos = [v for v in state['versions'] if v['number'] == 2]
        self.assertEqual(len(twos), 2)
        self.assertEqual(state['latest'], state['versions'][-1]['id'])
        with self.assertRaisesRegex(LookupError, '2 Versions numbered 2'):
            artifacts.version_of(state, 'v2')
        self.assertEqual(artifacts.version_of(state, 'vtheirs00001')['note'], 'Green')
        nxt = artifacts.publish(state['id'], base=state['latest'], files={'style.css': 'h1{}'}, note='Merged', actor=AGENT)
        self.assertEqual(nxt['number'], 3)

    def test_only_the_newest_fifty_versions_keep_their_files_unless_kept(self):
        state = self.make(files={'index.html': '<p>0</p>'})
        first = state['latest']
        artifacts.keep(state['id'], first)
        for number in range(1, artifacts.KEEP_VERSIONS + 2):
            state = artifacts.publish(state['id'], base=state['latest'], files={'index.html': f'<p>{number}</p>'},
                                      note=f'Step {number}', actor=AGENT)
        pruned = [v['number'] for v in state['versions'] if v['pruned']]
        self.assertEqual(pruned, [2])  # v1 is kept; v2 is the 52nd newest
        self.assertTrue(artifacts.version_of(state, first)['kept'])
        on_disk = self.files_on_disk()
        self.assertNotIn(artifacts.version_of(state, 'v2')['files'][0]['sha256'], on_disk)
        self.assertIn(artifacts.version_of(state, 'v1')['files'][0]['sha256'], on_disk)
        with self.assertRaisesRegex(LookupError, 'pruned'):
            artifacts.read_file(state['id'], 'v2')
        self.assertEqual(len(state['versions']), artifacts.KEEP_VERSIONS + 2)  # the history keeps every line


class PersonOnlyTests(ArtifactsTestCase):
    def test_a_file_that_cannot_be_removed_yet_leaves_the_change_standing(self):
        state = self.make()
        with patch.object(Path, 'unlink', side_effect=PermissionError('in use')), \
                self.assertLogs('imprint.artifacts.store', 'WARNING'):
            artifacts.delete(state['id'])  # the change committed before its files were released
        with self.assertRaisesRegex(LookupError, 'was deleted'):
            artifacts.get(state['id'])

    def test_only_the_winning_thumbnail_keeps_its_file(self):
        state = self.make()
        first, second = PNG + b'1', PNG + b'2'
        artifacts.set_thumbnail(state['id'], state['latest'], first, actor=AGENT)
        state = artifacts.set_thumbnail(state['id'], state['latest'], second, actor=OTHER)
        self.assertEqual(state['versions'][-1]['thumbnail'], F.digest(first))
        self.assertTrue(store.has_file('default', F.digest(first)))
        self.assertFalse(store.has_file('default', F.digest(second)))

    def test_agents_cannot_delete_keep_or_restore(self):
        state = self.make()
        for action in (lambda: artifacts.delete(state['id'], actor=AGENT),
                       lambda: artifacts.keep(state['id'], 'v1', actor=AGENT),
                       lambda: artifacts.restore(state['id'], 'v1', actor=AGENT)):
            with self.assertRaises(PermissionError):
                action()

    def test_restore_publishes_a_copy_and_delete_removes_files_and_listing(self):
        state = self.make()
        state = artifacts.publish(state['id'], base=state['latest'], files={'style.css': 'h1{}'}, note='Plain', actor=AGENT)
        state = artifacts.restore(state['id'], 'v1')
        latest = artifacts.version_of(state, None)
        self.assertEqual((latest['number'], latest['note'], latest['by']['kind']), (3, 'Restored v1', 'user'))
        self.assertEqual(latest['files'], artifacts.version_of(state, 'v1')['files'])
        artifacts.delete(state['id'], actor=USER)
        self.assertEqual(artifacts.listing(), [])
        self.assertEqual(self.files_on_disk(), set())
        with self.assertRaisesRegex(LookupError, 'was deleted'):
            artifacts.get(state['id'])

    def test_workspaces_keep_their_artifacts_apart(self):
        self.make()
        self.make(workspace='work', title='Work page')
        self.assertEqual([s['title'] for s in artifacts.listing(workspace='work')], ['Work page'])
        self.assertEqual([s['title'] for s in artifacts.listing()], ['Pricing page'])


class IntakeTests(ArtifactsTestCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'project'
        (self.root / 'shots').mkdir(parents=True)
        (self.root / 'shots' / 'home.png').write_bytes(PNG)
        (self.root / '.secret').mkdir()
        (self.root / '.secret' / 'a.png').write_bytes(PNG)
        (self.root / 'server.pem').write_text('x')
        self.outside = Path(folder.name) / 'elsewhere.png'
        self.outside.write_bytes(PNG)

    def test_files_by_path_come_only_from_the_allowed_roots(self):
        state = self.make(files={'index.html': '<img src="home.png">'},
                          paths={'home.png': str(self.root / 'shots' / 'home.png')}, roots=[os.path.realpath(self.root)])
        self.assertIn('home.png', {f['path'] for f in state['versions'][0]['files']})
        refused = {'hidden folder': self.root / '.secret' / 'a.png', 'secrets': self.root / 'server.pem',
                   'outside': self.outside, 'no such file': self.root / 'missing.png'}
        for reason, local in refused.items():
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.make(paths={'x.png': str(local)}, files={'index.html': '<p></p>'}, roots=[os.path.realpath(self.root)])

    def test_a_filesystem_root_or_the_home_folder_is_no_root(self):
        here = Path(__file__).resolve()
        repository = here.parents[1]
        for root in (here.anchor, str(Path.home()), str(Path.home().parent)):
            with self.subTest(root=root), self.assertRaisesRegex(ValueError, 'outside'):
                F.read_local(str(here), [root])
        self.assertEqual(F.read_local(str(here), [str(repository)]), here.read_bytes())

    def test_the_session_roots_are_its_project_folder_and_the_temp_folders(self):
        with patch('tempfile.gettempdir', return_value='/var/folders/ab/T'):
            roots = F.session_roots('/work/demo')
        self.assertEqual(roots[:2], [os.path.realpath('/work/demo'), os.path.realpath('/var/folders/ab/T')])
        if os.name == 'posix':
            self.assertIn(os.path.realpath('/tmp'), roots)  # agents write there whatever TMPDIR says

    def test_on_macos_the_users_own_temp_folder_counts_without_tmpdir(self):
        # An MCP client may start the server with a minimal environment and no TMPDIR: the server's
        # temp folder is then /tmp, while agents write to the per-user folder TMPDIR names.
        with patch('tempfile.gettempdir', return_value='/tmp'), patch.object(F.sys, 'platform', 'darwin'), \
                patch.object(F.os, 'confstr', create=True, return_value='/var/folders/ab/xyz/T/') as confstr:
            roots = F.session_roots('/work/demo')
        confstr.assert_called_once_with(F.DARWIN_USER_TEMP_DIR)
        self.assertIn(os.path.realpath('/var/folders/ab/xyz/T/'), roots)
        with patch('tempfile.gettempdir', return_value='/tmp'), patch.object(F.sys, 'platform', 'darwin'), \
                patch.object(F.os, 'confstr', create=True, side_effect=OSError('not here')):
            self.assertEqual(F.session_roots('/work/demo')[:2], [os.path.realpath('/work/demo'), os.path.realpath('/tmp')])

    def test_the_mcp_tool_reads_files_from_the_project_folder_not_the_clients_start_folder(self):
        from imprint import server
        with patch.dict(server._session, {'directory': '/', 'project_dir': str(self.root)}, clear=True), \
                patch.object(F, 'session_roots', wraps=F.session_roots) as roots:
            for _ in range(2):
                text = server.artifact_edit('create', title='Home shot', description=DESCRIPTION,
                                            paths={'home.png': str(self.root / 'shots' / 'home.png')}, workspace='default')
                self.assertTrue(text.startswith('Created'), text)
        roots.assert_called_once_with(str(self.root))

    def test_a_session_settles_its_roots_as_it_starts(self):
        from imprint import server, workspace_policy
        elsewhere = self.root.parent / 'elsewhere'
        resolution = {'workspace': 'default', 'project_dir': str(self.root)}
        for found in ({'return_value': resolution}, {'side_effect': ValueError('unreadable')}):
            with self.subTest(found=found), patch.dict(server._session, clear=True), patch.dict(os.environ), \
                    patch.object(workspace_policy, 'resolve', **found), \
                    patch.object(workspace_policy, 'notice', return_value=''), \
                    patch('tempfile.gettempdir', return_value=str(self.root)):
                server.start_session(str(self.root))
                with patch('tempfile.gettempdir', return_value=str(elsewhere)):  # what the session does later
                    self.assertEqual(server._file_roots()[0], os.path.realpath(self.root))
                    self.assertNotIn(os.path.realpath(elsewhere), server._file_roots())

    @unittest.skipIf(os.name == 'nt', 'symbolic links need privileges on Windows')
    def test_a_link_inside_the_root_to_a_file_outside_is_refused(self):
        (self.root / 'link.png').symlink_to(self.outside)
        with self.assertRaisesRegex(ValueError, 'outside'):
            self.make(paths={'x.png': str(self.root / 'link.png')}, files={'index.html': '<p></p>'}, roots=[os.path.realpath(self.root)])

    def test_a_text_file_with_a_credential_refuses_the_publish(self):
        with self.assertRaisesRegex(ValueError, r'app\.js holds what looks like a credential'):
            self.make(files={'index.html': '<p></p>', 'app.js': f'const token = "{GITHUB_TOKEN}"'})
        self.assertEqual(artifacts.listing(), [])
        self.assertEqual(self.files_on_disk(), set())
        with self.assertRaisesRegex(ValueError, r'shot\.png holds what looks like a credential'):
            self.make(files={'index.html': '<p></p>', 'shot.png': f'token={GITHUB_TOKEN}'})
        state = self.make(files={'index.html': '<p>token</p>'})
        with self.assertRaisesRegex(ValueError, 'index.html holds what looks like a credential'):
            artifacts.edit(state['id'], base=state['latest'], edits=[{'old': 'token', 'new': GITHUB_TOKEN}],
                           note='Leak', actor=AGENT)
        self.assertEqual(artifacts.get(state['id'])['number'], 1)

    def test_the_credential_scan_runs_before_the_store_is_locked(self):
        import sqlite3
        state = self.make()
        locked = []

        def scan(texts):
            probe = sqlite3.connect(config.artifacts_db_path('default'), timeout=0)
            try:
                probe.execute('BEGIN IMMEDIATE')
                probe.execute('ROLLBACK')
            except sqlite3.OperationalError:
                locked.append(sorted(texts))
            finally:
                probe.close()

        with patch.object(F, 'refuse_credentials', side_effect=scan):
            state = artifacts.publish(state['id'], base=state['latest'], files={'style.css': 'h1{}'}, note='One',
                                      actor=AGENT)
            artifacts.edit(state['id'], base=state['latest'], edits=[{'old': 'Plans', 'new': 'Pricing'}],
                           note='Two', actor=AGENT)
        self.assertEqual(locked, [])

    def test_limits_on_files_and_versions(self):
        with patch.object(F, 'MAX_FILES', 3), self.assertRaisesRegex(ValueError, 'at most 3'):
            self.make(files={f'{n}.html': 'x' for n in range(4)}, entry='0.html')
        with patch.object(F, 'MAX_FILE', 10), self.assertRaisesRegex(ValueError, 'a file may hold at most'):
            self.make(files={'index.html': 'x' * 11})
        with patch.object(F, 'MAX_VERSION', 15), self.assertRaisesRegex(ValueError, 'at most 15'):
            self.make(files={'index.html': 'x' * 10, 'b.css': 'y' * 10})


class ToolTests(ArtifactsTestCase):
    def test_results_give_both_links_and_the_held_task(self):
        with patch.object(artifacts_tool, 'held_task', return_value='T-abcde'):
            text = artifacts_tool.change('create', title='Pricing page', description=DESCRIPTION,
                                         files={'index.html': '<p>x</p>'}, actor=AGENT, roots=[],
                                         session_project='demo', workspace='default')
        state = artifacts.listing()[0]
        self.assertIn(f'Created {state["id"]} v1', text)
        self.assertIn(f'http://127.0.0.1:8420/artifacts/?id={state["id"]} (follows the latest Version)', text)
        self.assertIn(f'&v={state["latest"]}', text)
        self.assertIn('Recorded with T-abcde', text)
        self.assertEqual(state['versions'][0]['task'], 'T-abcde')
        self.assertEqual(state['project'], 'demo')

    def test_the_held_task_is_the_one_the_session_still_holds(self):
        task = tasks.create(title='Make the page', project='demo', actor=AGENT, acceptance=['It exists'],
                            status='Ready')['id']
        tasks.claim(task, actor=AGENT)
        self.assertEqual(artifacts_tool.held_task(AGENT['session'], 'default'), task)
        self.assertIsNone(artifacts_tool.held_task(OTHER['session'], 'default'))

    def test_read_actions_and_refusals_read_as_text(self):
        state = self.make()
        self.assertIn('Pricing page', artifacts_tool.read('list', workspace='default'))
        self.assertIn('Description:', artifacts_tool.read('get', artifact=state['id'], workspace='default'))
        self.assertIn('<h1>Plans</h1>', artifacts_tool.read('read', artifact=state['id'], workspace='default'))
        conflict = artifacts_tool.change('publish', artifact=state['id'], base='v9', files={'a.css': ''}, note='x',
                                         actor=AGENT, roots=[], session_project=None, workspace='default')
        self.assertTrue(conflict.startswith('Conflict:'))
        self.assertIn('No Artifact A-zzzzz', artifacts_tool.read('get', artifact='A-zzzzz', workspace='default'))

    def test_the_mcp_tools_are_registered_with_their_annotations(self):
        from imprint import server
        tools = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}
        self.assertTrue(tools['artifacts'].annotations.read_only_hint)
        self.assertFalse(tools['artifact_edit'].annotations.read_only_hint)
        self.assertFalse(tools['artifact_edit'].annotations.destructive_hint)
        self.assertIn('artifacts', server._CORE_TOOLS)
        self.assertIn('artifact_edit', server._CORE_TOOLS)



class StdioTests(unittest.IsolatedAsyncioTestCase):
    async def test_an_agent_creates_edits_and_reads_an_artifact_over_stdio_in_the_core_profile(self):
        import sys
        from fastmcp import Client
        from fastmcp.client.transports import StdioTransport

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            cwd = Path(folder) / 'project'
            cwd.mkdir()
            (cwd / 'shot.png').write_bytes(PNG)
            # StdioTransport keeps only a small default env: without the runner's
            # temp folder, a custom TMPDIR leaves shot.png outside the child's roots.
            temp = tempfile.gettempdir()
            env = {'IMPRINT_DATA_DIR': str(Path(folder) / 'data'), 'IMPRINT_MCP_TOOLS': 'core', 'IMPRINT_WORKSPACE': '',
                   'IMPRINT_DISPATCH_RUN': '', 'CLAUDE_CODE_SESSION_ID': 'stdio-test',
                   'PYTHONPATH': str(Path(__file__).resolve().parents[1]),
                   'TMPDIR': temp, 'TMP': temp, 'TEMP': temp}
            transport = StdioTransport(sys.executable, ['-m', 'imprint'], env=env, cwd=str(cwd))
            async with Client(transport) as client:
                created = await client.call_tool('artifact_edit', {
                    'action': 'create', 'title': 'Pricing page', 'description': DESCRIPTION,
                    'files': {'index.html': '<!DOCTYPE html><h1>Plans</h1><img src="shot.png">'},
                    'paths': {'shot.png': str(cwd / 'shot.png')}})
                text = created.content[0].text
                self.assertRegex(text, r'^Created A-\w{5} v1')
                artifact = text.split()[1]
                base = text.split('base="')[1].split('"')[0]
                edited = await client.call_tool('artifact_edit', {
                    'action': 'edit', 'artifact': artifact, 'base': base, 'note': 'Heading',
                    'edits': [{'old': 'Plans', 'new': 'Pricing'}]})
                self.assertIn(f'Published {artifact} v2', edited.content[0].text)
                read = await client.call_tool('artifacts', {'action': 'read', 'artifact': artifact})
                self.assertIn('<h1>Pricing</h1>', read.content[0].text)
                listed = await client.call_tool('artifacts', {'action': 'versions', 'artifact': artifact})
                self.assertIn('Heading', listed.content[0].text)

if __name__ == '__main__':
    unittest.main()
