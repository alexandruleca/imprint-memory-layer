"""Which workspace a directory belongs to (ADR 0072): project files, their
trust, the session's workspace, asking, use_workspace, hooks and learning."""
import asyncio
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from imprint import config, config_schema, server, workspace_policy as policy

HOOK = Path(__file__).resolve().parents[1] / 'imprint' / 'hook_entry.py'


class Fixture(unittest.TestCase):
    """A data directory, a home directory and workspaces alpha and beta."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir()
        env = patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.root / 'data'), 'IMPRINT_WORKSPACE': '',
                                      # Path.home() reads USERPROFILE on Windows and HOME elsewhere.
                                      'HOME': str(self.home), 'USERPROFILE': str(self.home),
                                      'IMPRINT_UNASSIGNED_WORKSPACE': ''})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('IMPRINT_UNASSIGNED_WORKSPACE')
        # The hooks word their workspace question by the session's tool profile
        # (ADR 0393), so a Dispatched shell or a chosen profile must not leak in.
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        os.environ.pop('IMPRINT_MCP_TOOLS', None)
        os.environ.pop('IMPRINT_WSL_HOME', None)
        for name in ('alpha', 'beta'):
            config.register_workspace(name)
        session = dict(server._session)
        self.addCleanup(lambda: (server._session.clear(), server._session.update(session)))

    def repo(self, *parts):
        path = self.home.joinpath(*parts)
        (path / '.git').mkdir(parents=True)
        (path / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
        return path

    def propose(self, directory, content):
        (directory / '.imprint').mkdir(parents=True, exist_ok=True)
        (directory / '.imprint' / 'workspace.json').write_text(
            content if isinstance(content, str) else json.dumps(content))


class DirectoryWorkspaceTests(Fixture):
    def test_precedence_env_then_trusted_file_then_most_specific_root_then_default(self):
        repo = self.repo('code', 'app')
        sub = repo / 'src'
        sub.mkdir()
        # Nothing assigns it: commands use the active workspace, sessions workspace.unassigned.
        config.switch_workspace('beta')
        self.assertEqual(policy.resolve(sub)['workspace'], 'beta')
        self.assertEqual(policy.resolve(sub, session=True)['reason'], 'default')
        config_schema.set_value('workspace.unassigned', 'alpha')
        self.assertEqual(policy.resolve(sub, session=True)['workspace'], 'alpha')
        self.assertEqual(policy.resolve(sub)['workspace'], 'beta')
        # The most specific root decides over a broader one.
        policy.add_root(str(self.home / 'code'), 'alpha')
        policy.add_root(str(repo), 'beta', allow_overlap=True)
        self.assertEqual((policy.resolve(sub)['workspace'], policy.resolve(sub)['reason']), ('beta', 'root'))
        # A project file approved on this device outranks roots.
        self.propose(repo, {'workspace': 'alpha'})
        resolution = policy.resolve(sub)
        self.assertEqual((resolution['workspace'], resolution['reason']), ('alpha', 'file'))
        self.assertIn('project file', policy.describe(resolution))
        # IMPRINT_WORKSPACE outranks the directory.
        with patch.dict(os.environ, {'IMPRINT_WORKSPACE': 'beta'}):
            self.assertEqual(policy.resolve(sub)['reason'], 'env')
        # A tool's explicit workspace outranks the session's.
        self.assertEqual(server._validate_ws('beta'), ('beta', None))

    def test_tied_roots_leave_the_directory_unassigned(self):
        repo = self.repo('shared')
        policy.add_root(str(repo), 'alpha')
        policy.add_root(str(repo), 'beta', allow_overlap=True)
        resolution = policy.resolve(repo, session=True)
        self.assertEqual((resolution['reason'], resolution['tied']), ('default', ['alpha', 'beta']))
        self.assertIn('alpha and beta', policy.notice(resolution))

    def test_nearest_file_walk_stops_below_home_and_the_filesystem_root(self):
        outer, inner = self.home / 'clients', self.repo('clients', 'acme', 'web')
        self.propose(outer, {'workspace': 'alpha'})
        policy.add_root(str(outer), 'alpha')
        deep = inner / 'pkg'
        deep.mkdir()
        where = policy.place(policy.canonical(str(deep)))
        # The file above the repository assigns it; the repository is the project.
        self.assertEqual((where.assigned, where.project), ('alpha', inner))
        # The nearer file wins.
        self.propose(inner, {'workspace': 'beta'})
        policy.add_root(str(inner), 'beta', allow_overlap=True)
        self.assertEqual(policy.place(policy.canonical(str(deep))).assigned, 'beta')
        # A project file in the home directory never counts; home is no project.
        self.propose(self.home, {'workspace': 'beta'})
        (self.home / '.git').mkdir()
        (self.home / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
        plain = self.home / 'notes'
        plain.mkdir()
        where = policy.place(policy.canonical(str(plain)))
        self.assertEqual((where.project, where.file), (None, None))
        self.assertIsNone(policy.place(self.home).project)
        self.assertIsNone(policy.place(Path(self.root.anchor)).project)
        with self.assertRaisesRegex(ValueError, 'home directory'):
            policy.use_workspace('alpha', self.home)
        # Outside home the walk stops below the filesystem root; an ancestor of
        # home is never a project either.
        elsewhere = Path(self.root.anchor, 'imprint-no-such-dir', 'a')
        self.assertEqual(list(policy._candidates(elsewhere)), [elsewhere, elsewhere.parent])
        self.assertEqual(list(policy._candidates(self.root / 'x')), [self.root / 'x'])

    def test_a_git_directory_git_passes_over_makes_no_project(self):
        # An empty .git (one appeared in /tmp) is no repository to git, which
        # looks further up; nor to a session's project (ADR 0263).
        scratch = self.home / 'scratch'
        (scratch / '.git').mkdir(parents=True)
        (scratch / 'notes').mkdir()
        self.assertIsNone(policy.place(scratch / 'notes').project)
        (scratch / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
        self.assertEqual(policy.place(scratch / 'notes').project, scratch)
        # A worktree's or submodule's .git file still marks its root.
        worktree = self.home / 'worktree'
        (worktree / 'src').mkdir(parents=True)
        (worktree / '.git').write_text('gitdir: /elsewhere/.git/worktrees/w\n')
        self.assertEqual(policy.place(worktree / 'src').project, worktree)

    def test_wsl_client_home_is_a_boundary_too(self):
        client_home = self.root / 'wsl-home'
        (client_home / 'proj').mkdir(parents=True)
        (client_home / '.git').mkdir()
        (client_home / '.git' / 'HEAD').write_text('ref: refs/heads/main\n')
        self.assertEqual(policy.place(client_home / 'proj').project, client_home)
        with patch.dict(os.environ, {'IMPRINT_WSL_HOME': str(client_home)}):
            self.assertIsNone(policy.place(client_home / 'proj').project)

    def test_invalid_project_files_are_ignored_with_a_visible_note(self):
        repo = self.repo('app')
        for content in ('{not json', json.dumps(['alpha']), json.dumps({'workspace': 'Not Valid'}),
                        json.dumps({'workspace': 7})):
            with self.subTest(content=content):
                self.propose(repo, content)
                resolution = policy.resolve(repo, session=True)
                self.assertEqual((resolution['reason'], resolution['proposal']), ('default', None))
                self.assertIn('was ignored', resolution['note'])
                self.assertTrue(policy.notice(resolution).startswith('Istaryo: '))

    def test_an_untrusted_file_proposes_and_confirming_approves_its_root(self):
        clone = self.repo('clone')
        self.propose(clone, {'workspace': 'beta'})
        resolution = policy.resolve(clone, session=True)
        self.assertEqual((resolution['workspace'], resolution['trusted']), ('default', False))
        self.assertIn("asks for workspace 'beta'", policy.notice(resolution))
        # A workspace this device does not have yet is named as such.
        self.propose(clone, {'workspace': 'client-x'})
        self.assertIn('does not exist on this device', policy.notice(policy.resolve(clone, session=True)))
        result = policy.use_workspace('client-x', clone)
        self.assertEqual((result['created'], result['root_added']), (True, True))
        self.assertEqual(policy.roots('client-x'), [str(clone)])
        resolution = policy.resolve(clone / '.git', session=True)
        self.assertEqual((resolution['workspace'], resolution['reason']), ('client-x', 'file'))
        self.assertEqual(policy.notice(resolution), '')

    def test_a_proposal_against_another_workspaces_root_is_asked_and_needs_sharing(self):
        repo = self.repo('app')
        policy.add_root(str(repo), 'alpha')
        self.assertEqual(policy.notice(policy.resolve(repo, session=True)), '')
        self.propose(repo, {'workspace': 'beta'})
        resolution = policy.resolve(repo, session=True)
        self.assertEqual((resolution['workspace'], resolution['reason']), ('alpha', 'root'))
        self.assertIn("asks for workspace 'beta'", policy.notice(resolution))
        with self.assertRaisesRegex(ValueError, 'alpha'):
            policy.use_workspace('beta', repo)
        self.assertEqual(policy.roots('beta'), [])
        policy.use_workspace('beta', repo, allow_overlap=True)
        self.assertEqual(policy.resolve(repo)['workspace'], 'beta')

    def test_use_workspace_reuses_a_containing_root_and_keeps_existing_workspaces(self):
        repo = self.repo('code', 'app')
        policy.add_root(str(self.home / 'code'), 'alpha')
        result = policy.use_workspace('alpha', repo)
        self.assertEqual((result['created'], result['root_added']), (False, False))
        self.assertEqual(policy.roots('alpha'), [str(self.home / 'code')])
        self.assertEqual(json.loads((repo / '.imprint' / 'workspace.json').read_text()), {'workspace': 'alpha'})
        self.assertEqual(sorted(config.get_known_workspaces()), ['alpha', 'beta', 'default'])
        with self.assertRaisesRegex(ValueError, 'Invalid workspace name'):
            policy.use_workspace('Bad Name', repo)

    def test_cli_use_writes_at_the_git_root_or_the_folder_it_runs_in(self):
        repo = self.repo('app')
        (repo / 'src').mkdir()
        plain = self.home / 'notes'
        plain.mkdir()
        env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1])}

        def cli(cwd, *args):
            return subprocess.run([sys.executable, '-m', 'imprint.cli_workspace', *args], cwd=cwd, env=env,
                                  capture_output=True, text=True)
        result = cli(repo / 'src', 'use', 'gamma')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((repo / '.imprint' / 'workspace.json').is_file())
        self.assertFalse((repo / 'src' / '.imprint').exists())
        self.assertEqual(cli(plain, 'use', 'gamma').returncode, 0)
        self.assertTrue((plain / '.imprint' / 'workspace.json').is_file())
        resolved = json.loads(cli(plain, 'resolve').stdout)
        self.assertEqual((resolved['workspace'], resolved['reason']), ('gamma', 'file'))
        refused = cli(self.home, 'use', 'gamma')
        self.assertEqual(refused.returncode, 1)
        self.assertIn('home directory', refused.stderr)
        self.assertNotIn('Traceback', refused.stderr)

    def test_learning_follows_trusted_project_files(self):
        transcript = self.root / 'session.jsonl'
        repo = self.repo('app')

        def owners(*cwds):
            transcript.write_text('\n'.join(json.dumps({'cwd': str(cwd)}) for cwd in cwds))
            return [ws for ws in ('alpha', 'beta') if policy.transcript_allowed(transcript, ws)]
        self.assertEqual(owners(repo), ['alpha', 'beta'])
        # Shared roots share their conversations (ADR 0034)...
        policy.add_root(str(repo), 'alpha')
        policy.add_root(str(repo), 'beta', allow_overlap=True)
        self.assertEqual(owners(repo), ['alpha', 'beta'])
        # ...until a project file this device approved names one of them.
        self.propose(repo, {'workspace': 'beta'})
        self.assertEqual(owners(repo / 'src'), ['beta'])
        # An unapproved file decides nothing: the roots rule applies.
        other = self.repo('other')
        self.propose(other, {'workspace': 'beta'})
        policy.add_root(str(other), 'alpha')
        self.assertEqual(owners(other), ['alpha'])
        # A conversation touching a project assigned elsewhere stays out.
        self.assertEqual(owners(repo, self.home / 'loose'), ['beta'])

    def test_deleting_a_workspace_resets_the_unassigned_setting(self):
        config_schema.set_value('workspace.unassigned', 'beta')
        self.assertIn('beta', [choice.value for choice in config_schema.SETTINGS_BY_KEY['workspace.unassigned'].options()])
        policy.remove_workspace('alpha')
        self.assertEqual(config_schema.resolve('workspace.unassigned'), ('beta', 'config'))
        policy.remove_workspace('beta')
        self.assertEqual(config_schema.resolve('workspace.unassigned'), ('', 'default'))


class LinkedProjectFileTests(Fixture):
    """A project, such as a cloned one, may hold a link where Istaryo writes
    its project file. What the link leads to is not the project's (T-0svk2)."""

    def setUp(self):
        super().setUp()
        self.outside = self.home / 'settings'
        self.outside.mkdir()
        self.precious = self.outside / 'workspace.json'
        self.precious.write_text('precious', encoding='utf-8')

    def linked(self, name, part):
        """A repository whose ``.imprint`` folder or project file is a link."""
        repo = self.repo(name)
        link = repo / '.imprint'
        if part == 'folder' and os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(self.outside), str(link))
        elif part == 'folder':
            link.symlink_to(self.outside, target_is_directory=True)
        else:
            link.mkdir()
            try:
                (link / 'workspace.json').symlink_to(self.precious)
            except OSError as error:
                self.skipTest(f'this Windows user may not make symbolic links: {error}')
        return repo

    def refused_in_each(self, attempt):
        """Run ``attempt(repo, named)`` in a project with each kind of link."""
        for part, named in (('folder', r'\.imprint'), ('file', r'workspace\.json')):
            with self.subTest(part=part):
                attempt(self.linked(part, part), f'{named} is a link')
                self.assertEqual(self.precious.read_text(encoding='utf-8'), 'precious')
                self.assertEqual(os.listdir(self.outside), ['workspace.json'])

    def test_the_command_refuses_a_link_and_changes_nothing(self):
        env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1])}

        def attempt(repo, said):
            done = subprocess.run([sys.executable, '-m', 'imprint.cli_workspace', 'use', 'gamma'], cwd=repo, env=env,
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertRegex(done.stderr, said)
            self.assertNotIn('Traceback', done.stderr)
            self.assertNotIn('gamma', config.get_known_workspaces())
        self.refused_in_each(attempt)

    def test_an_approval_refuses_a_link_and_keeps_the_request(self):
        def attempt(repo, said):
            policy.request_workspace('alpha', repo)
            [request] = policy.use_requests()
            with self.assertRaisesRegex(ValueError, said):
                policy.approve_request(request['id'])
            self.assertEqual(policy.roots('alpha'), [])
            self.assertEqual([waiting['id'] for waiting in policy.use_requests()], [request['id']])
            policy.decline_request(request['id'])
        self.refused_in_each(attempt)

    def test_an_agents_call_in_an_approved_folder_refuses_a_link(self):
        policy.add_root(str(self.home), 'alpha')

        def attempt(repo, said):
            with patch.dict(os.environ):
                server.start_session(str(repo))
                self.assertRegex(server.use_workspace('alpha'), f'Nothing changed: .*{said}')
        self.refused_in_each(attempt)

    @unittest.skipIf(os.name == 'nt', 'Windows has no way to write inside an opened folder')
    def test_a_folder_that_becomes_a_link_after_the_check_is_not_written_through(self):
        repo = self.repo('app')
        (repo / '.imprint').mkdir()
        checking = policy._refuse_links

        def checked(directory):
            checking(directory)
            (repo / '.imprint').rename(repo / 'before')
            (repo / '.imprint').symlink_to(self.outside, target_is_directory=True)
        with patch.object(policy, '_refuse_links', checked), self.assertRaisesRegex(ValueError, 'could not be written'):
            policy.use_workspace('alpha', repo)
        self.assertEqual(self.precious.read_text(encoding='utf-8'), 'precious')
        self.assertEqual(policy.roots('alpha'), [])

    def test_an_ordinary_project_file_is_made_and_replaced_and_nothing_is_left_beside_it(self):
        repo = self.repo('app')
        for name in ('alpha', 'beta'):
            policy.use_workspace(name, repo, allow_overlap=True)
            self.assertEqual(json.loads((repo / '.imprint' / 'workspace.json').read_text(encoding='utf-8')),
                             {'workspace': name})
            self.assertEqual(os.listdir(repo / '.imprint'), ['workspace.json'])

    def test_a_write_that_fails_says_so_and_leaves_the_old_file_alone(self):
        repo = self.repo('app')
        policy.use_workspace('alpha', repo)
        with patch.object(policy.os, 'replace', side_effect=OSError('disk full')), \
                self.assertRaisesRegex(ValueError, r'workspace\.json could not be written: disk full'):
            policy.use_workspace('beta', repo, allow_overlap=True)
        self.assertEqual(os.listdir(repo / '.imprint'), ['workspace.json'])
        self.assertEqual((policy.resolve(repo)['workspace'], policy.roots('beta')), ('alpha', []))

    @unittest.skipIf(os.name == 'nt', 'Windows keeps no file mode of this kind')
    def test_the_project_file_can_be_read_by_whoever_may_read_the_project(self):
        repo = self.repo('app')
        before = os.umask(0o022)
        self.addCleanup(os.umask, before)
        policy.use_workspace('alpha', repo)
        self.assertEqual((repo / '.imprint' / 'workspace.json').stat().st_mode & 0o777, 0o644)


class SessionTests(Fixture):
    """The MCP process's session: pinned workspace, one notice, use_workspace."""

    def call(self, *calls):
        from fastmcp import Client

        async def run():
            async with Client(server.mcp) as client:
                return [await client.call_tool(name, args) for name, args in calls]
        return asyncio.run(run())

    def test_project_session_is_asked_once_and_switches_without_restart(self):
        repo = self.repo('app')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'default')
            first, second, asked = self.call(('device_context', {}), ('device_context', {}),
                                             ('use_workspace', {'name': 'gamma'}))
            self.assertTrue(first.content[0].text.startswith('Istaryo: No workspace is assigned'))
            self.assertTrue(first.structured_content['result'].startswith('Istaryo: '))
            self.assertNotIn('Istaryo:', second.content[0].text)
            self.assertIn("Workspace 'gamma' was created", asked.content[0].text)
            # The person approves the new folder; the agent's next call switches the running session.
            [request] = policy.use_requests()
            policy.approve_request(request['id'])
            used, after = self.call(('use_workspace', {'name': 'gamma'}), ('device_context', {}))
            self.assertIn("now uses workspace 'gamma'", used.content[0].text)
            self.assertIn("user's choice", used.content[0].text)
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'gamma')
            self.assertEqual(config.get_active_workspace(), 'gamma')
            self.assertEqual(json.loads(after.content[0].text)['session']['workspace'], 'gamma')
            self.assertEqual(policy.roots('gamma'), [str(repo)])
        # The global selection did not move.
        self.assertEqual(config._read_workspace_config()['active'], 'default')

    def test_an_agent_cannot_approve_a_folder_until_the_person_confirms(self):
        """An agent's use_workspace for a folder this device has not approved
        approves no root and writes no project file: it asks the person."""
        repo = self.repo('app')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            (asked,) = self.call(('use_workspace', {'name': 'beta'}))
            text = asked.content[0].text
            self.assertEqual(policy.roots('beta'), [])
            self.assertFalse((repo / '.imprint').exists())
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'default')
            self.assertIn('Needs you', text)
            self.assertIn('istaryo workspace use beta', text)
            self.assertIn("workspace='beta'", text)
            # Asked again, it is still one request, with who asked and when.
            self.call(('use_workspace', {'name': 'beta'}))
            [request] = policy.use_requests()
            self.assertEqual((request['workspace'], request['folder'], request['overlaps']), ('beta', str(repo), []))
            self.assertTrue(request['session'])
            self.assertIsInstance(request['asked_at'], float)
            self.assertEqual(policy.roots('beta'), [])
            self.assertFalse((repo / '.imprint').exists())

    def test_a_new_workspace_is_created_for_per_call_use_while_the_person_decides(self):
        repo = self.repo('app')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            self.call(('use_workspace', {'name': 'gamma'}))
        self.assertIn('gamma', config.get_known_workspaces())
        self.assertEqual(server._validate_ws('gamma'), ('gamma', None))
        self.assertEqual(policy.roots('gamma'), [])

    def test_the_person_approving_runs_what_the_cli_runs_and_ends_the_request(self):
        repo = self.repo('app')
        self.propose(repo, {'workspace': 'beta'})  # a cloned repository's proposal
        with patch.dict(os.environ):
            server.start_session(str(repo))
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'default')
            self.call(('use_workspace', {'name': 'beta'}))
            self.assertFalse(policy.resolve(repo)['trusted'])
            [request] = policy.use_requests()
            result = policy.approve_request(request['id'])
            self.assertEqual((result['root_added'], result['pending']), (True, False))
            self.assertEqual(policy.roots('beta'), [str(repo)])
            self.assertEqual(policy.use_requests(), [])
            with self.assertRaises(LookupError):
                policy.approve_request(request['id'])
            # Approved now: the agent's next call switches at once.
            (used,) = self.call(('use_workspace', {'name': 'beta'}))
            self.assertIn("now uses workspace 'beta'", used.content[0].text)
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'beta')

    def test_the_cli_in_the_folder_settles_the_request(self):
        repo = self.repo('app')
        (repo / 'src').mkdir()
        with patch.dict(os.environ):
            server.start_session(str(repo))
            self.call(('use_workspace', {'name': 'beta'}))
        self.assertEqual(len(policy.use_requests()), 1)
        env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1])}
        done = subprocess.run([sys.executable, '-m', 'imprint.cli_workspace', 'use', 'beta'], cwd=repo / 'src',
                              env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(policy.roots('beta'), [str(repo)])
        self.assertEqual(policy.use_requests(), [])

    def test_a_request_leaves_the_list_once_its_folder_is_approved_any_other_way(self):
        repo = self.repo('app')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            self.call(('use_workspace', {'name': 'beta'}), ('use_workspace', {'name': 'gamma'}))
        self.assertEqual(sorted(r['workspace'] for r in policy.use_requests()), ['beta', 'gamma'])
        policy.add_root(str(repo.parent), 'beta')  # the person's `imprint workspace roots add`
        self.assertEqual([r['workspace'] for r in policy.use_requests()], ['gamma'])
        # Deleting a workspace forgets its requests.
        policy.remove_workspace('gamma')
        self.assertEqual(policy.use_requests(), [])

    def test_approval_refuses_a_folder_that_changed_since_the_agent_asked(self):
        repo, other = self.repo('app'), self.repo('other')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            self.call(('use_workspace', {'name': 'beta'}))
        [request] = policy.use_requests()
        # The folder shown is moved away and a link to another folder takes its name.
        repo.rename(self.home / 'app-moved')
        try:
            (self.home / 'app').symlink_to(other, target_is_directory=True)
        except OSError as error:  # Windows without the right to make links
            self.skipTest(f'cannot make a link here: {error}')
        with self.assertRaisesRegex(ValueError, 'changed since the agent asked'):
            policy.approve_request(request['id'])
        self.assertEqual(policy.roots('beta'), [])
        self.assertFalse((other / '.imprint').exists())
        self.assertEqual([r['id'] for r in policy.use_requests()], [request['id']])  # the person can decline it

    def test_declining_forgets_the_request_and_changes_nothing(self):
        repo = self.repo('app')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            self.call(('use_workspace', {'name': 'beta'}))
        [request] = policy.use_requests()
        self.assertEqual(policy.decline_request(request['id'])['declined'], True)
        self.assertEqual(policy.use_requests(), [])
        self.assertEqual(policy.roots('beta'), [])
        self.assertFalse((repo / '.imprint').exists())
        with self.assertRaises(LookupError):
            policy.decline_request(request['id'])

    def test_a_folder_already_approved_for_the_workspace_switches_without_asking(self):
        repo = self.repo('code', 'app')
        policy.add_root(str(self.home / 'code'), 'beta')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            (used,) = self.call(('use_workspace', {'name': 'beta'}))
            self.assertIn("now uses workspace 'beta'", used.content[0].text)
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'beta')
        self.assertEqual(json.loads((repo / '.imprint' / 'workspace.json').read_text()), {'workspace': 'beta'})
        self.assertEqual(policy.roots('beta'), [str(self.home / 'code')])
        self.assertEqual(policy.use_requests(), [])

    def test_an_unknown_workspace_error_names_no_other_workspace(self):
        workspace, error = server._validate_ws('nowhere')
        self.assertIsNone(workspace)
        self.assertIn("Unknown workspace 'nowhere'", error)
        self.assertIn('`istaryo workspace` lists', error)
        for name in ('alpha', 'beta'):
            self.assertNotIn(name, error)

    def test_an_assigned_project_is_not_asked(self):
        repo = self.repo('app')
        policy.use_workspace('beta', repo)
        with patch.dict(os.environ):
            server.start_session(str(repo / '.git'))
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'beta')
            (result,) = self.call(('device_context', {}))
        self.assertNotIn('Istaryo:', result.content[0].text)

    def test_a_first_use_workspace_call_consumes_the_question(self):
        repo = self.repo('app')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            used, later = self.call(('use_workspace', {'name': 'alpha'}), ('device_context', {}))
        self.assertNotIn('No workspace is assigned', used.content[0].text + later.content[0].text)

    def test_sessions_without_a_project_use_the_unassigned_workspace_and_never_switch(self):
        config_schema.set_value('workspace.unassigned', 'alpha')
        plain = self.home / 'Downloads'
        plain.mkdir()
        # A desktop app gives no usable folder: none at all, a filesystem root,
        # the home directory, or an app's own folder that is no project.
        for directory in (None, self.root.anchor, str(self.home), str(plain)):
            with self.subTest(directory=directory), patch.dict(os.environ):
                server.start_session(directory)
                self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'alpha')
                first, used = self.call(('device_context', {}), ('use_workspace', {'name': 'personal'}))
                self.assertNotIn('Istaryo:', first.content[0].text)
                text = used.content[0].text
                self.assertIn("Pass workspace='personal' on every Istaryo call", text)
                self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'alpha')
                self.assertIn('personal', config.get_known_workspaces())
        self.assertFalse(any(self.home.rglob('workspace.json')))

    def test_use_workspace_is_a_write_tool_and_the_instructions_explain_both_paths(self):
        tool = {tool.name: tool for tool in asyncio.run(server.mcp.list_tools())}['use_workspace']
        self.assertFalse(tool.annotations.read_only_hint)
        self.assertTrue(tool.annotations.destructive_hint)
        self.assertEqual(set(tool.parameters['properties']), {'name', 'allow_overlap'})
        self.assertIn('use_workspace', server._MCP_INSTRUCTIONS)
        self.assertIn('Use Istaryo workspace <name>', server._MCP_INSTRUCTIONS)

    def test_an_unresolvable_directory_is_reported_not_fatal(self):
        with patch.dict(os.environ), patch.object(policy, 'resolve', side_effect=ValueError('broken policy')):
            server.start_session(str(self.home))
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'default')
            self.assertIn('broken policy', server._session['notice'])
        # A client's unknown IMPRINT_WORKSPACE stays and fails each call visibly, as before.
        with patch.dict(os.environ, {'IMPRINT_WORKSPACE': 'missing'}):
            server.start_session(str(self.home))
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'missing')
            self.assertIn('missing', server._session['notice'])
            with self.assertRaisesRegex(ValueError, 'missing'):
                server.device_context()

    def test_overlap_needs_the_users_confirmation(self):
        repo = self.repo('app')
        policy.add_root(str(repo), 'alpha')
        with patch.dict(os.environ):
            server.start_session(str(repo))
            (refused,) = self.call(('use_workspace', {'name': 'beta'}))
            self.assertIn('Nothing changed', refused.content[0].text)
            self.assertIn("Ask whether 'beta' should share it", refused.content[0].text)
            self.assertIn('allow_overlap=true', refused.content[0].text)
            self.assertEqual(policy.use_requests(), [])  # refused: nothing asked of the person
            (asked,) = self.call(('use_workspace', {'name': 'beta', 'allow_overlap': True}))
            self.assertIn('Approving shares the folder with alpha', asked.content[0].text)
            # The person sees the sharing and confirms it with the approval.
            [request] = policy.use_requests()
            self.assertEqual(request['overlaps'], ['alpha'])
            with self.assertRaisesRegex(ValueError, 'alpha'):
                policy.approve_request(request['id'])
            policy.approve_request(request['id'], allow_overlap=True)
            # The approval confirmed the sharing: the agent's next call switches as the reply said.
            (shared,) = self.call(('use_workspace', {'name': 'beta'}))
            self.assertIn("now uses workspace 'beta'", shared.content[0].text)
            self.assertIn('shares this folder with alpha', shared.content[0].text)
            self.assertEqual(os.environ['IMPRINT_WORKSPACE'], 'beta')


class HookTests(Fixture):
    def hook(self, action, payload):
        env = {**os.environ}
        return subprocess.run([sys.executable, str(HOOK), action, os.environ['IMPRINT_DATA_DIR']],
                              input=json.dumps(payload), text=True, capture_output=True, env=env)

    def test_session_start_asks_in_an_unassigned_project_and_names_an_assigned_one(self):
        from imprint import hook_entry
        repo = self.repo('app')
        result = self.hook('session-start', {'cwd': str(repo), 'source': 'startup'})
        self.assertEqual(result.returncode, 0, result.stderr)
        context = json.loads(result.stdout)['hookSpecificOutput']['additionalContext']
        self.assertIn('Istaryo Imprint memory is available', context)
        self.assertIn('istaryo workspace use', context)
        self.assertNotIn('call use_workspace', context)
        with patch.dict(os.environ, {'IMPRINT_MCP_TOOLS': 'full'}):
            full = self.hook('session-start', {'cwd': str(repo), 'source': 'startup'})
        self.assertEqual(full.returncode, 0, full.stderr)
        full_context = json.loads(full.stdout)['hookSpecificOutput']['additionalContext']
        self.assertIn('call use_workspace', full_context)
        policy.use_workspace('beta', repo)
        result = self.hook('copilot-session-start', {'cwd': str(repo)})
        context = json.loads(result.stdout)['additionalContext']
        self.assertIn("workspace is 'beta' (project file", context)
        self.assertNotIn('use_workspace', context)
        # Cursor's payloads name no cwd: their first workspace root stands for it (ADR 0236).
        context = json.loads(self.hook('session-start', {'workspace_roots': [str(repo)]}).stdout)
        self.assertIn("workspace is 'beta' (project file", context['hookSpecificOutput']['additionalContext'])
        # A payload that names no directory at all claims nothing about one.
        context = json.loads(self.hook('session-start', {'session_id': 's'}).stdout)
        self.assertEqual(context['hookSpecificOutput']['additionalContext'], hook_entry.REMINDER)

    def test_stop_imports_in_the_sessions_workspace(self):
        from imprint import hook_entry
        repo = self.repo('app')
        policy.use_workspace('beta', repo)
        payload = {'cwd': str(repo), 'transcript_path': str(self.root / 't.jsonl'), 'session_id': 's'}
        seen = []
        with patch.dict(os.environ), patch.object(sys, 'argv', ['hook_entry.py', 'stop', os.environ['IMPRINT_DATA_DIR']]), \
                patch.object(sys, 'stdin', io.StringIO(json.dumps(payload))), \
                patch.object(hook_entry.subprocess, 'Popen', side_effect=lambda *a, **k: seen.append(os.environ['IMPRINT_WORKSPACE'])), \
                patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(hook_entry.main(), 0)
        self.assertEqual(seen, ['beta'])


if __name__ == '__main__':
    unittest.main()
