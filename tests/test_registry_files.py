"""Skills and personas in the clients' own folders (ADRs 0169, 0171): the
fewest folders that reach every connected client, a manifest of what Imprint
wrote, edits made there taken back, nothing Imprint did not write touched,
and personas as Codex's TOML agents in its folder."""
import json
import os
import tempfile
import time
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

from imprint import config, registry, registry_files

from tests.test_registry import persona, skill
from dashboard_client import dashboard_client


class RegistryFilesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.data = root / 'data'
        self.home = root / 'home'
        for patcher in (patch.dict(os.environ),
                        patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(registry, '_device', return_value='device-a'),
                        patch.object(registry, 'BUILTINS', root / 'no-builtins')):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        os.environ.pop('IMPRINT_WORKSPACE', None)
        self.claude_skills = self.home / '.claude' / 'skills'
        self.claude_agents = self.home / '.claude' / 'agents'
        self.shared = self.home / '.agents' / 'skills'
        self.codex_agents = self.home / '.codex' / 'agents'
        self.cursor_agents = self.home / '.cursor' / 'agents'
        self.cursor_skills = self.home / '.cursor' / 'skills'
        self.claude = {'name': 'claude-code', 'label': 'Claude Code', 'connected': True,
                       'skills': [str(self.claude_skills)], 'personas': [str(self.claude_agents)]}
        self.codex = {'name': 'codex', 'label': 'Codex', 'connected': True, 'skills': [str(self.shared)],
                      'personas': [str(self.codex_agents)], 'persona_format': 'codex'}
        # Cursor's coverage list stays the fewest-folders input; its own folder
        # is also required wherever it is connected (ADR 0300).
        self.cursor = {'name': 'cursor', 'label': 'Cursor', 'connected': True,
                       'skills': [str(self.shared), str(self.cursor_skills), str(self.claude_skills),
                                  str(self.home / '.codex' / 'skills')],
                       'require_skills': [str(self.cursor_skills)],
                       'personas': [str(self.cursor_agents), str(self.claude_agents)]}
        self.clients = [self.claude, self.codex, self.cursor]

    def apply(self, clients=None):
        return registry_files.apply(self.clients if clients is None else clients)

    def manifest(self, folder):
        return json.loads((folder / registry_files.MANIFEST).read_text())['items']

    def test_the_fewest_folders_reach_every_connected_client(self):
        plan = registry_files.plan
        self.assertEqual(plan(self.clients), {'skill': [str(self.claude_skills), str(self.shared),
                                                        str(self.cursor_skills)],
                                              'persona': [str(self.claude_agents), str(self.codex_agents)]})
        # Cursor alone keeps today's ~/.agents/skills and always gets its own (ADR 0300).
        self.assertEqual(plan([self.cursor])['skill'], [str(self.shared), str(self.cursor_skills)])
        self.assertEqual(plan([self.cursor, self.claude])['skill'],
                         [str(self.claude_skills), str(self.cursor_skills)])
        # Personas the same way: Cursor reads Claude Code's agents, not Codex's TOML.
        self.assertEqual(plan([self.cursor])['persona'], [str(self.cursor_agents)])
        self.assertEqual(plan([self.cursor, self.claude])['persona'], [str(self.claude_agents)])
        self.assertEqual(plan([self.cursor, self.codex])['persona'], [str(self.codex_agents), str(self.cursor_agents)])
        self.assertEqual(plan([{**self.claude, 'connected': False}, self.codex]),
                         {'skill': [str(self.shared)], 'persona': [str(self.codex_agents)]})
        self.assertEqual(registry_files.readers('skill', self.shared, self.clients), ['Codex', 'Cursor'])
        self.assertEqual(registry_files.readers('skill', self.cursor_skills, self.clients), ['Cursor'])
        self.assertEqual(registry_files.readers('persona', self.claude_agents, self.clients), ['Claude Code', 'Cursor'])
        # A CLI that gave one folder as a string; a format this runtime does not know reads none.
        self.assertEqual(plan([{**self.claude, 'personas': str(self.claude_agents)}])['persona'],
                         [str(self.claude_agents)])
        self.assertEqual(plan([{**self.codex, 'persona_format': 'yaml'}])['persona'], [])

    def test_items_are_written_byte_for_byte_with_a_manifest(self):
        item = registry.create('skill', skill(**{'scripts/run.sh': 'echo hi\r\n'}))
        role = registry.create('persona', persona())
        report = self.apply()
        for folder in (self.claude_skills, self.shared, self.cursor_skills):
            self.assertEqual((folder / 'deploy' / 'scripts' / 'run.sh').read_bytes(), b'echo hi\r\n')
            self.assertEqual(self.manifest(folder), {'deploy': {'id': item['id'], 'hash': item['hash']}})
        self.assertEqual((self.claude_agents / 'reviewer.md').read_text(), persona()['PERSONA.md'])
        self.assertEqual(self.manifest(self.claude_agents), {'reviewer': {'id': role['id'], 'hash': role['hash']}})
        self.assertTrue((self.codex_agents / 'reviewer.toml').is_file())
        self.assertEqual(len(report['written']), 5)
        self.assertEqual(report['problems'], [])
        self.assertEqual(registry_files.last_report()['written'], report['written'])
        again = self.apply()
        self.assertEqual((again['written'], again['removed'], again['taken']), ([], [], []))

    def test_what_imprint_did_not_write_is_left_alone_and_can_be_adopted(self):
        theirs = self.claude_skills / 'deploy'
        theirs.mkdir(parents=True)
        (theirs / 'SKILL.md').write_text(skill(body='Their own')['SKILL.md'])
        lint = self.shared / 'lint'
        lint.mkdir(parents=True)
        (lint / 'SKILL.md').write_text(skill(name='lint', description='Lint it')['SKILL.md'])
        registry.create('skill', skill())
        report = self.apply()
        self.assertIn('Their own', (theirs / 'SKILL.md').read_text())
        self.assertEqual([p['path'] for p in report['problems']], [str(theirs)])
        self.assertFalse((self.claude_skills / registry_files.MANIFEST).exists())
        self.assertIn('deploy', self.manifest(self.shared))
        found = {(f['name'], f['folder']) for f in registry_files.found(self.clients)}
        self.assertEqual(found, {('deploy', str(self.claude_skills)), ('lint', str(self.shared))})
        adopted = registry_files.adopt(str(lint), 'skill', self.clients)
        self.assertEqual((adopted['name'], adopted['origin']), ('lint', 'adopted'))
        self.assertEqual(self.manifest(self.shared)['lint']['id'], adopted['id'])
        self.assertTrue((self.claude_skills / 'lint' / 'SKILL.md').is_file())
        with self.assertRaises(KeyError):
            registry_files.adopt(str(self.home / 'elsewhere'), 'skill', self.clients)

    def test_a_folder_already_holding_the_same_item_is_managed_from_then_on(self):
        item = registry.create('skill', skill())
        same = self.claude_skills / 'deploy'
        same.mkdir(parents=True)
        # Byte for byte: Windows' text mode would write CRLF, a different item.
        (same / 'SKILL.md').write_text(skill()['SKILL.md'], newline='')
        report = self.apply()
        self.assertNotIn(str(same), report['written'])
        self.assertEqual(self.manifest(self.claude_skills)['deploy']['id'], item['id'])
        self.assertEqual(registry_files.found(self.clients), [])

    def test_an_edit_made_in_a_client_reaches_the_registry_and_the_other_folders(self):
        item = registry.create('skill', skill())
        self.apply()
        edited = self.claude_skills / 'deploy' / 'SKILL.md'
        edited.write_text(skill(body='Edited in Claude Code')['SKILL.md'])
        (edited.parent / 'notes.md').write_text('more')
        future = time.time() + 60
        os.utime(edited, (future, future))
        report = self.apply()
        self.assertEqual(report['taken'], [str(edited.parent)])
        self.assertIn('Edited in Claude Code', registry.get(item['id'])['files']['SKILL.md'])
        self.assertEqual((self.shared / 'deploy' / 'notes.md').read_text(), 'more')
        self.assertEqual(registry.history(item['id'])[0]['hash'], item['hash'])

    def test_an_edit_that_is_not_valid_yet_is_left_in_place(self):
        item = registry.create('skill', skill())
        self.apply()
        edited = self.claude_skills / 'deploy' / 'SKILL.md'
        edited.write_text('---\nname: deploy\n---\nhalf done')
        report = self.apply()
        self.assertEqual(edited.read_text(), '---\nname: deploy\n---\nhalf done')
        self.assertIn('description', report['problems'][0]['problem'])
        self.assertEqual(registry.get(item['id'])['hash'], item['hash'])
        edited.write_text(skill(body='Done now')['SKILL.md'])
        self.apply()
        self.assertIn('Done now', registry.get(item['id'])['files']['SKILL.md'])

    def test_a_newer_change_elsewhere_wins_over_an_older_edit_here_which_stays_in_history(self):
        item = registry.create('skill', skill())
        self.apply()
        edited = self.claude_skills / 'deploy' / 'SKILL.md'
        edited.write_text(skill(body='Old edit')['SKILL.md'])
        past = item['updated_at'] - 3600
        os.utime(edited, (past, past))
        newer = {**registry.export([item['id']])[0], 'files': skill(body='From the laptop'),
                 'updated_at': time.time() + 10}
        registry.import_records([newer])
        report = self.apply()
        self.assertEqual(report['kept'], [str(edited.parent)])
        self.assertIn('From the laptop', edited.read_text())
        self.assertIn('Old edit', registry.history(item['id'])[0]['files']['SKILL.md'])

    def test_a_renamed_skill_moves_to_its_new_folder(self):
        item = registry.create('skill', skill())
        self.apply()
        edited = self.claude_skills / 'deploy' / 'SKILL.md'
        edited.write_text(skill(name='ship')['SKILL.md'])
        self.apply()
        self.assertEqual(registry.get(item['id'])['name'], 'ship')
        for folder in (self.claude_skills, self.shared):
            self.assertFalse((folder / 'deploy').exists())
            self.assertTrue((folder / 'ship' / 'SKILL.md').is_file())
            self.assertEqual(list(self.manifest(folder)), ['ship'])

    def test_removed_items_and_folders_no_client_reads_are_cleaned(self):
        kept = registry.create('skill', skill())
        gone = registry.create('skill', skill(name='old', description='Old one'))
        self.apply()
        (self.claude_skills / 'deploy').joinpath('SKILL.md').unlink()  # Removed in the client: written again.
        registry.update(gone['id'], state='retired')
        report = self.apply()
        self.assertTrue((self.claude_skills / 'deploy' / 'SKILL.md').is_file())
        self.assertFalse((self.claude_skills / 'old').exists())
        self.assertIn(str(self.shared / 'old'), report['removed'])
        # Codex and Cursor disconnected: the shared folder is no one's now.
        mine = self.shared / 'mine'
        mine.mkdir()
        (mine / 'SKILL.md').write_text('the user\'s own')
        self.apply([self.claude])
        self.assertFalse((self.shared / 'deploy').exists())
        self.assertFalse((self.shared / registry_files.MANIFEST).exists())
        self.assertEqual((mine / 'SKILL.md').read_text(), 'the user\'s own')
        self.assertEqual(registry_files._known(), [('skill', str(self.claude_skills), 'markdown')])
        registry.update(kept['id'], state='disabled')
        self.apply([])
        self.assertFalse((self.claude_skills / 'deploy').exists())
        self.assertEqual(registry_files._known(), [])

    def test_nothing_is_written_or_removed_when_the_clients_cannot_be_listed(self):
        registry.create('skill', skill())
        self.apply()
        # A failed WSL registrations read makes imprint clients --json exit
        # nonzero; apply must leave known folders alone, WSL ones included.
        clients = self.wsl_clients()
        with patch.object(registry_files, '_running', return_value=['Ubuntu']):
            self.apply(clients)
            wsl_skill = self.wsl['cursor'] / 'deploy' / 'SKILL.md'
            self.assertTrue(wsl_skill.is_file())
            with patch.object(registry_files, '_clients', side_effect=RuntimeError('imprint clients failed')):
                with self.assertRaises(RuntimeError):
                    registry_files.apply()
                self.assertIsNone(registry_files.apply_quietly())
            self.assertTrue(wsl_skill.is_file())
        self.assertTrue((self.claude_skills / 'deploy' / 'SKILL.md').is_file())

    def test_a_folder_another_installation_manages_is_left_to_it(self):
        self.claude_skills.mkdir(parents=True)
        (self.claude_skills / registry_files.MANIFEST).write_text(json.dumps(
            {'imprint': 1, 'kind': 'skill', 'runtime': '/elsewhere/data', 'items': {}}))
        registry.create('skill', skill())
        report = self.apply()
        self.assertFalse((self.claude_skills / 'deploy').exists())
        self.assertIn('another Istaryo installation', report['problems'][0]['problem'])
        self.assertTrue((self.shared / 'deploy').exists())

    def test_a_manifest_cannot_point_outside_its_folder(self):
        registry.create('skill', skill())
        self.apply()
        victim = self.home / 'victim'
        victim.mkdir()
        (victim / 'keep.txt').write_text('x')
        doc = json.loads((self.claude_skills / registry_files.MANIFEST).read_text())
        doc['items']['../../victim'] = {'id': '0' * 32, 'hash': 'x'}
        (self.claude_skills / registry_files.MANIFEST).write_text(json.dumps(doc))
        self.apply()
        self.assertTrue((victim / 'keep.txt').exists())
        self.assertEqual(list(self.manifest(self.claude_skills)), ['deploy'])

    # ── Cursor's own folder (ADR 0300) ─────────────────────────────

    def test_cursor_gets_its_own_folder_and_the_users_skills_there_are_left_alone(self):
        theirs = self.cursor_skills / 'git-branch-naming'
        theirs.mkdir(parents=True)
        (theirs / 'SKILL.md').write_text(skill(name='git-branch-naming', description='Name branches')['SKILL.md'])
        clash = self.cursor_skills / 'lint'
        clash.mkdir()
        (clash / 'SKILL.md').write_text(skill(name='lint', body='Their lint')['SKILL.md'])
        item = registry.create('skill', skill())
        registry.create('skill', skill(name='lint', description='Lint it'))
        report = self.apply([self.claude, self.cursor])
        self.assertEqual([(f['folder'], f['clients']) for f in report['folders'] if f['kind'] == 'skill'],
                         [(str(self.claude_skills), ['Claude Code', 'Cursor']),
                          (str(self.cursor_skills), ['Cursor'])])
        self.assertTrue((self.cursor_skills / 'deploy' / 'SKILL.md').is_file())
        self.assertEqual(set(self.manifest(self.cursor_skills)), {'deploy'})
        self.assertIn('Their lint', (clash / 'SKILL.md').read_text())
        self.assertEqual([p['path'] for p in report['problems']], [str(clash)])
        found = {(f['name'], f['folder']) for f in registry_files.found([self.claude, self.cursor])}
        self.assertEqual(found, {('git-branch-naming', str(self.cursor_skills)), ('lint', str(self.cursor_skills))})
        # An edit made in Cursor's folder comes back.
        edited = self.cursor_skills / 'deploy' / 'SKILL.md'
        edited.write_text(skill(body='Edited in Cursor')['SKILL.md'])
        future = time.time() + 60
        os.utime(edited, (future, future))
        report = self.apply([self.claude, self.cursor])
        self.assertEqual(report['taken'], [str(edited.parent)])
        self.assertIn('Edited in Cursor', registry.get(item['id'])['files']['SKILL.md'])
        self.assertIn('Edited in Cursor', (self.claude_skills / 'deploy' / 'SKILL.md').read_text())

    def test_a_cursor_only_upgrade_keeps_todays_folder_and_adds_its_own(self):
        # Before ADR 0300, Cursor alone wrote ~/.agents/skills. The required
        # ~/.cursor/skills target must not retire that managed destination.
        legacy = {**self.cursor, 'skills': [str(self.shared)], 'require_skills': []}
        item = registry.create('skill', skill())
        self.apply([legacy])
        self.assertTrue((self.shared / 'deploy' / 'SKILL.md').is_file())
        self.assertFalse(self.cursor_skills.exists())
        report = self.apply([self.cursor])
        self.assertTrue((self.shared / 'deploy' / 'SKILL.md').is_file())
        self.assertTrue((self.cursor_skills / 'deploy' / 'SKILL.md').is_file())
        self.assertNotIn(str(self.shared / 'deploy'), report['removed'])
        self.assertEqual(self.manifest(self.shared)['deploy']['id'], item['id'])
        self.assertEqual(self.manifest(self.cursor_skills)['deploy']['id'], item['id'])

    # ── WSL profiles' homes (ADR 0301) ─────────────────────────────

    def wsl_clients(self, distribution='Ubuntu'):
        """What `imprint clients --json` reports on a Windows runtime with
        Cursor, Claude Code and Codex registered in a WSL profile and no
        Cursor on Windows itself."""
        home = self.home.parent / 'wsl' / distribution / 'home' / 'alex'
        self.wsl = {'cursor': home / '.cursor' / 'skills', 'claude': home / '.claude' / 'skills',
                    'shared': home / '.agents' / 'skills', 'claude_agents': home / '.claude' / 'agents',
                    'cursor_agents': home / '.cursor' / 'agents', 'codex_agents': home / '.codex' / 'agents',
                    'codex_skills': home / '.codex' / 'skills'}

        def profile(label, skills, personas, require_skills=None):
            entry = {'distribution': distribution, 'label': f'{label} in WSL {distribution}',
                     'skills': [str(f) for f in skills], 'personas': [str(f) for f in personas]}
            if require_skills:
                entry['require_skills'] = [str(f) for f in require_skills]
            return [entry]
        return [{**self.claude, 'wsl': profile('Claude Code', [self.wsl['claude']], [self.wsl['claude_agents']])},
                {**self.codex, 'wsl': profile('Codex', [self.wsl['shared']], [self.wsl['codex_agents']])},
                {**self.cursor, 'connected': False, 'require_skills': [],
                 'wsl': profile('Cursor', [self.wsl['shared'], self.wsl['cursor'], self.wsl['claude'],
                                          self.wsl['codex_skills']],
                               [self.wsl['cursor_agents'], self.wsl['claude_agents']],
                               require_skills=[self.wsl['cursor']])}]

    def test_board_switch_hides_only_board_skills_in_local_and_wsl_profiles_without_a_marker(self):
        from imprint import board_device, config_schema
        clients = self.wsl_clients()
        folders = (self.shared, self.claude_skills, self.wsl['cursor'], self.wsl['claude'], self.wsl['shared'])
        registry.create('skill', skill())
        with patch.object(registry, 'BUILTINS', Path(registry.__file__).parent / 'builtin_skills'), \
                patch.object(registry_files, '_running', return_value=['Ubuntu']), \
                patch.object(registry_files, '_clients', return_value=clients):
            before = registry.manifest()
            self.apply(clients)
            for enabled in (True, False, True):
                config_schema.set_value('tasks.enabled', str(enabled))
                for folder in folders:
                    for name in board_device.SKILLS:
                        self.assertEqual((folder / name / 'SKILL.md').is_file(), enabled, folder)
                    self.assertTrue((folder / 'deploy' / 'SKILL.md').is_file())
                self.assertEqual(registry.manifest(), before)

    def test_a_wsl_profiles_home_is_written_through_the_windows_runtime(self):
        clients = self.wsl_clients()
        item = registry.create('skill', skill())
        registry.create('persona', persona())
        with patch.object(registry_files, '_running', return_value=['ubuntu']):
            report = self.apply(clients)
        for folder in (self.wsl['cursor'], self.wsl['claude'], self.wsl['shared'], self.claude_skills, self.shared):
            self.assertTrue((folder / 'deploy' / 'SKILL.md').is_file(), folder)
            self.assertEqual(self.manifest(folder), {'deploy': {'id': item['id'], 'hash': item['hash']}})
        # No Cursor on Windows: its own folder there gets nothing.
        self.assertFalse(self.cursor_skills.exists())
        self.assertTrue((self.wsl['claude_agents'] / 'reviewer.md').is_file())
        self.assertTrue((self.wsl['codex_agents'] / 'reviewer.toml').is_file())
        folders = {f['folder']: f for f in report['folders']}
        self.assertEqual(folders[str(self.wsl['cursor'])]['clients'], ['Cursor in WSL Ubuntu'])
        self.assertEqual(folders[str(self.wsl['cursor'])]['distribution'], 'Ubuntu')
        self.assertNotIn('distribution', folders[str(self.claude_skills)])
        self.assertEqual((report['problems'], report['waiting']), ([], []))
        known = json.loads((self.data / registry_files.KNOWN).read_text())
        self.assertEqual({e['folder'] for e in known if e.get('wsl') == 'Ubuntu'},
                         {str(f) for f in (self.wsl['cursor'], self.wsl['claude'], self.wsl['shared'],
                                           self.wsl['claude_agents'], self.wsl['codex_agents'])})
        # Expanding is idempotent: the CLI's list and an expanded one plan alike.
        self.assertEqual(registry_files.plan(registry_files.expand(clients)),
                         registry_files.plan(registry_files.expand(registry_files.expand(clients))))

    def test_an_edit_made_in_a_wsl_folder_comes_back_and_the_users_own_stay(self):
        clients = self.wsl_clients()
        item = registry.create('skill', skill())
        theirs = self.wsl['claude'] / 'lint'
        theirs.mkdir(parents=True)
        (theirs / 'SKILL.md').write_text(skill(name='lint', body='Their lint')['SKILL.md'])
        registry.create('skill', skill(name='lint', description='Lint it'))
        with patch.object(registry_files, '_running', return_value=['Ubuntu']):
            report = self.apply(clients)
            self.assertIn('Their lint', (theirs / 'SKILL.md').read_text())
            self.assertEqual([p['path'] for p in report['problems']], [str(theirs)])
            self.assertNotIn('lint', self.manifest(self.wsl['claude']))
            found = {(f['name'], f['folder'], tuple(f['clients'])) for f in registry_files.found(clients)}
            self.assertEqual(found, {('lint', str(self.wsl['claude']),
                                      ('Claude Code in WSL Ubuntu', 'Cursor in WSL Ubuntu'))})
            edited = self.wsl['cursor'] / 'deploy' / 'SKILL.md'
            edited.write_text(skill(body='Edited in Cursor in WSL')['SKILL.md'])
            future = time.time() + 60
            os.utime(edited, (future, future))
            report = self.apply(clients)
        self.assertEqual(report['taken'], [str(edited.parent)])
        self.assertIn('Edited in Cursor in WSL', registry.get(item['id'])['files']['SKILL.md'])
        for folder in (self.claude_skills, self.wsl['claude'], self.wsl['shared']):
            self.assertIn('Edited in Cursor in WSL', (folder / 'deploy' / 'SKILL.md').read_text())

    def test_a_stopped_distribution_is_left_untouched_until_it_runs(self):
        clients = self.wsl_clients()
        item = registry.create('skill', skill())
        with patch.object(registry_files, '_running', return_value=['Ubuntu']):
            self.apply(clients)
        registry.update(item['id'], state='disabled')
        native = [{k: v for k, v in c.items() if k != 'wsl'} for c in clients]
        for running in ([], None, ['Debian']):  # None: WSL cannot say which run.
            with patch.object(registry_files, '_running', return_value=running):
                report = self.apply(clients)
                # Disconnected meanwhile: still nothing is read or removed there.
                self.apply(native)
                self.assertEqual(registry_files.found(clients), [])
            self.assertFalse((self.claude_skills / 'deploy').exists())
            self.assertTrue((self.wsl['cursor'] / 'deploy' / 'SKILL.md').is_file())
            self.assertIn({'kind': 'skill', 'folder': str(self.wsl['cursor']), 'distribution': 'Ubuntu'},
                          report['waiting'])
            self.assertIn(('skill', str(self.wsl['cursor']), 'markdown'), registry_files._known())
        # Running again, its folders no connected client reads are cleaned.
        with patch.object(registry_files, '_running', return_value=['Ubuntu']):
            report = self.apply(native)
        self.assertFalse((self.wsl['cursor'] / 'deploy').exists())
        self.assertIn(str(self.wsl['cursor'] / 'deploy'), report['removed'])
        self.assertEqual(registry_files._known(), [])

    def test_wsl_is_not_asked_without_a_wsl_folder_and_a_share_path_names_its_distribution(self):
        registry.create('skill', skill())
        with patch.object(registry_files, '_running', side_effect=AssertionError('asked WSL')):
            self.apply()
        self.assertEqual(registry_files._distribution('\\\\wsl.localhost\\Ubuntu-26.04\\home\\a\\.cursor\\skills', {}),
                         'Ubuntu-26.04')
        self.assertEqual(registry_files._distribution('\\\\wsl$\\Debian\\home\\a', {}), 'Debian')
        self.assertIsNone(registry_files._distribution(str(self.claude_skills), {}))

    def test_a_sync_arrival_and_skill_edit_reach_the_wsl_homes(self):
        from imprint import commands, skills_tool
        clients = self.wsl_clients()
        with patch.object(commands, 'clients', return_value=clients), \
                patch.object(registry_files, '_running', return_value=['Ubuntu']):
            registry.create('skill', skill())
            registry_files.apply_quietly()  # What a sync arrival runs.
            self.assertTrue((self.wsl['cursor'] / 'deploy' / 'SKILL.md').is_file())
            skills_tool.create('skill', name='review', description='Review a diff', instructions='Read it.')
        self.assertTrue((self.wsl['cursor'] / 'review' / 'SKILL.md').is_file())
        self.assertTrue((self.wsl['shared'] / 'review' / 'SKILL.md').is_file())

    def test_a_private_non_default_wsl_users_home_is_reached_as_that_user(self):
        """A registration with --user is written as that Linux identity.

        UNC paths run as the distribution's default user, so a private home
        for bob is unreachable that way. Discovery carries bob; apply uses
        wsl_user_fs as bob (ADR 0301)."""
        from imprint import wsl_user_fs
        fs_root = self.home.parent / 'wsl-fs' / 'Ubuntu'
        bob_skills = fs_root / 'home' / 'bob' / '.cursor' / 'skills'
        unc = r'\\wsl.localhost\Ubuntu\home\bob\.cursor\skills'
        # Ordinary path I/O cannot see bob's private home (no local UNC mount).
        # os.path.exists: on Windows a stat of a UNC path that has no such user can raise
        # (WinError 1326) instead of answering False.
        self.assertFalse(os.path.exists(unc))
        wsl_user_fs.local_roots['Ubuntu'] = fs_root
        self.addCleanup(wsl_user_fs.local_roots.clear)
        # run() calls wsl.exe on Windows; here the distribution is the local tree on every OS.
        local = patch.object(wsl_user_fs, 'run', side_effect=wsl_user_fs._run_local)
        local.start()
        self.addCleanup(local.stop)
        clients = [{'name': 'cursor', 'label': 'Cursor', 'connected': False, 'skills': [],
                    'require_skills': [], 'personas': [],
                    'wsl': [{'distribution': 'Ubuntu', 'user': 'bob',
                             'label': 'Cursor in WSL Ubuntu (bob)',
                             'skills': [unc], 'require_skills': [unc], 'personas': []}]}]
        expanded = registry_files.expand(clients)
        self.assertEqual([(c.get('distribution'), c.get('user')) for c in expanded if c.get('distribution')],
                         [('Ubuntu', 'bob')])
        item = registry.create('skill', skill())
        with patch.object(registry_files, '_running', return_value=['Ubuntu']):
            report = self.apply(clients)
            self.assertTrue((bob_skills / 'deploy' / 'SKILL.md').is_file())
            self.assertEqual(self.manifest(bob_skills), {'deploy': {'id': item['id'], 'hash': item['hash']}})
            folders = {f['folder']: f for f in report['folders']}
            self.assertEqual(folders[unc]['user'], 'bob')
            self.assertEqual(folders[unc]['distribution'], 'Ubuntu')
            known = json.loads((self.data / registry_files.KNOWN).read_text())
            self.assertEqual([(e['wsl'], e.get('user'), e['folder']) for e in known],
                             [('Ubuntu', 'bob', unc)])
            # An edit made as bob comes back; the default user's UNC view still sees nothing.
            edited = bob_skills / 'deploy' / 'SKILL.md'
            edited.write_text(skill(body='Edited as bob')['SKILL.md'])
            future = time.time() + 60
            os.utime(edited, (future, future))
            report = self.apply(clients)
        self.assertEqual(report['taken'], [str(Path(unc) / 'deploy')])
        self.assertIn('Edited as bob', registry.get(item['id'])['files']['SKILL.md'])
        self.assertFalse(os.path.exists(unc))
        # A skill of bob's that Imprint did not write stays and is listed for adoption.
        theirs = bob_skills / 'lint'
        theirs.mkdir()
        (theirs / 'SKILL.md').write_text(skill(name='lint', body='Bob lint')['SKILL.md'])
        with patch.object(registry_files, '_running', return_value=['Ubuntu']):
            found = {(f['name'], f['folder']) for f in registry_files.found(clients)}
        self.assertEqual(found, {('lint', unc)})

    def test_named_user_wsl_helper_failures_land_in_problems(self):
        """A wsl.exe / real-_HELPER failure is OSError: that profile's folders
        land in problems and the rest of apply continues (ADR 0301)."""
        from imprint import wsl_user_fs
        fs_root = self.home.parent / 'wsl-fs' / 'Ubuntu'
        bob_skills = fs_root / 'home' / 'bob' / '.cursor' / 'skills'
        unc = r'\\wsl.localhost\Ubuntu\home\bob\.cursor\skills'
        wsl_user_fs.local_roots['Ubuntu'] = fs_root
        self.addCleanup(wsl_user_fs.local_roots.clear)

        def through_helper(distribution, user, request):
            # The WSL path: map into local_roots, then the real _HELPER subprocess
            # (the same nonzero-exit → OSError shape as _run_wsl).
            if through_helper.fail:
                raise OSError(f'wsl.exe could not run in {distribution}: python3: not found')
            root = wsl_user_fs.local_roots[distribution]
            mapped = root.joinpath(*Path(request['path']).parts[1:])
            return wsl_user_fs.run_helper({**request, 'path': str(mapped)})

        through_helper.fail = False
        clients = [self.claude,
                   {'name': 'cursor', 'label': 'Cursor', 'connected': False, 'skills': [],
                    'require_skills': [], 'personas': [],
                    'wsl': [{'distribution': 'Ubuntu', 'user': 'bob',
                             'label': 'Cursor in WSL Ubuntu (bob)',
                             'skills': [unc], 'require_skills': [unc], 'personas': []}]}]
        item = registry.create('skill', skill())
        with patch.object(wsl_user_fs, 'run', side_effect=through_helper), \
                patch.object(registry_files, '_running', return_value=['Ubuntu']):
            through_helper.fail = True
            report = self.apply(clients)
            self.assertTrue((self.claude_skills / 'deploy' / 'SKILL.md').is_file(),
                            'Claude Code\'s Windows folder must still be written')
            self.assertFalse((bob_skills / 'deploy' / 'SKILL.md').exists())
            self.assertTrue(any(p['path'] == unc for p in report['problems']))
            self.assertIn('python3: not found', report['problems'][0]['problem'])

            through_helper.fail = False
            self.assertEqual(self.apply(clients)['problems'], [])
            self.assertTrue((bob_skills / 'deploy' / 'SKILL.md').is_file())
            # Non-UTF-8 through the real helper: body is base64, _text raises ValueError.
            (bob_skills / 'deploy' / 'SKILL.md').write_bytes(b'\xff\xfe not utf-8')
            report = self.apply(clients)
            self.assertTrue(any('not UTF-8 text' in p['problem'] for p in report['problems']))
            self.assertEqual((bob_skills / 'deploy' / 'SKILL.md').read_bytes(), b'\xff\xfe not utf-8')
            self.assertEqual(registry.get(item['id'])['hash'], item['hash'])
            self.assertTrue((self.claude_skills / 'deploy' / 'SKILL.md').is_file())
            # found() survives the same helper path.
            self.assertIsInstance(registry_files.found(clients), list)

        with patch.object(wsl_user_fs, '_HELPER', 'raise SystemExit(3)'):
            with self.assertRaises(OSError):
                wsl_user_fs.run_helper({'op': 'is_file', 'path': str(self.home)})

    def test_discovery_keeps_what_it_found_when_a_wsl_probe_fails_after_listing(self):
        """A named-user WSL folder lists, then its helper fails probing one
        candidate (a timeout): discovery skips that candidate and still lists
        the native folders' skills and the WSL folder's other ones (ADR 0301)."""
        from imprint import wsl_user_fs
        fs_root = self.home.parent / 'wsl-fs' / 'Ubuntu'
        bob_skills = fs_root / 'home' / 'bob' / '.cursor' / 'skills'
        unc = r'\\wsl.localhost\Ubuntu\home\bob\.cursor\skills'
        wsl_user_fs.local_roots['Ubuntu'] = fs_root
        self.addCleanup(wsl_user_fs.local_roots.clear)
        for name in ('slow', 'steady'):
            (bob_skills / name).mkdir(parents=True)
            (bob_skills / name / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: In WSL.\n---\nBody.\n',
                                                        encoding='utf-8')
        (self.claude_skills / 'native').mkdir(parents=True)
        (self.claude_skills / 'native' / 'SKILL.md').write_text('---\nname: native\ndescription: On Windows.\n---\nBody.\n',
                                                                 encoding='utf-8')

        def through_helper(distribution, user, request):
            root = wsl_user_fs.local_roots[distribution]
            mapped = root.joinpath(*Path(request['path']).parts[1:])
            if request['op'] != 'listdir' and 'slow' in Path(request['path']).parts:
                raise OSError(f'wsl.exe did not answer within 30 seconds in {distribution}')
            return wsl_user_fs.run_helper({**request, 'path': str(mapped)})

        clients = [self.claude,
                   {'name': 'cursor', 'label': 'Cursor', 'connected': False, 'skills': [],
                    'require_skills': [], 'personas': [],
                    'wsl': [{'distribution': 'Ubuntu', 'user': 'bob',
                             'label': 'Cursor in WSL Ubuntu (bob)',
                             'skills': [unc], 'require_skills': [unc], 'personas': []}]}]
        with patch.object(wsl_user_fs, 'run', side_effect=through_helper), \
                patch.object(registry_files, '_running', return_value=['Ubuntu']):
            listed = {(f['folder'], f['name']) for f in registry_files.found(clients)}
        self.assertIn((str(self.claude_skills), 'native'), listed)
        self.assertIn((unc, 'steady'), listed)
        self.assertNotIn((unc, 'slow'), listed)

    def codex_text(self, name='reviewer'):
        return (self.codex_agents / f'{name}.toml').read_text(encoding='utf-8')

    def test_a_persona_is_a_toml_agent_in_codex_and_markdown_in_claude_code_and_cursor(self):
        role = registry.create('persona', persona())
        report = self.apply()
        self.assertEqual(tomllib.loads(self.codex_text()),
                         {'name': 'reviewer', 'description': 'Reviews diffs for bugs',
                          'developer_instructions': 'You review code.\n'})
        self.assertEqual([f.get('format') for f in report['folders'] if f['kind'] == 'persona'], [None, 'codex'])
        # The manifest records the TOML as written, so a second pass changes nothing.
        written = registry.content_hash('persona', {'PERSONA.md': self.codex_text()})
        self.assertEqual(self.manifest(self.codex_agents), {'reviewer': {'id': role['id'], 'hash': written}})
        again = self.apply()
        self.assertEqual((again['written'], again['taken'], again['problems']), ([], [], []))
        self.assertIn(('persona', str(self.codex_agents), 'codex'), registry_files._known())
        # Cursor alone: its own folder, as Markdown; the others are cleaned.
        self.apply([self.cursor])
        self.assertEqual((self.cursor_agents / 'reviewer.md').read_text(), persona()['PERSONA.md'])
        self.assertFalse((self.codex_agents / 'reviewer.toml').exists())
        self.assertFalse((self.claude_agents / 'reviewer.md').exists())

    def test_an_edit_made_in_codex_reaches_the_persona_and_keeps_what_codex_does_not_hold(self):
        role = registry.create('persona', persona())
        self.apply()
        path = self.codex_agents / 'reviewer.toml'
        path.write_text('name = "reviewer"\ndescription = "Reviews diffs for bugs"\nmodel = "gpt-5-codex"\n'
                        'developer_instructions = """\nYou review code. Be strict.\n"""\n', encoding='utf-8')
        future = time.time() + 60
        os.utime(path, (future, future))
        report = self.apply()
        self.assertEqual(report['taken'], [str(path)])
        text = registry.get(role['id'])['files']['PERSONA.md']
        meta, body = registry.front_matter(text)
        self.assertEqual((meta['tools'], meta['codex'], body.strip()),
                         ('Read, Grep', {'model': 'gpt-5-codex'}, 'You review code. Be strict.'))
        self.assertEqual((self.claude_agents / 'reviewer.md').read_text(encoding='utf-8'), text)
        # Written back in Imprint's layout, the Codex setting kept, and then left alone.
        self.assertEqual(tomllib.loads(self.codex_text())['model'], 'gpt-5-codex')
        self.assertEqual(self.apply()['written'], [])
        # Only the instructions changed: the front matter stays as it was written.
        path.write_text(self.codex_text().replace('Be strict.', 'Be kind.'), encoding='utf-8')
        future += 60
        os.utime(path, (future, future))
        self.apply()
        changed = registry.get(role['id'])['files']['PERSONA.md']
        self.assertIn('Be kind.', changed)
        self.assertEqual(changed.split('---')[1], text.split('---')[1])

    def test_a_codex_edit_imprint_cannot_keep_is_left_in_place(self):
        role = registry.create('persona', persona())
        self.apply()
        path = self.codex_agents / 'reviewer.toml'
        broken = 'name = "reviewer"\ndescription = "x"\ndeveloper_instructions = "y"\n[features]\nweb = true\n'
        path.write_text(broken, encoding='utf-8')
        report = self.apply()
        self.assertEqual(path.read_text(encoding='utf-8'), broken)
        self.assertIn('features', report['problems'][0]['problem'])
        self.assertEqual(registry.get(role['id'])['hash'], role['hash'])

    def test_a_codex_agent_found_in_its_folder_can_be_adopted_and_stays_as_written(self):
        self.codex_agents.mkdir(parents=True)
        mine = self.codex_agents / 'triage.toml'
        text = ("name = 'triage'\ndescription = 'Sorts incoming issues'\nmodel_reasoning_effort = 'high'\n"
                "developer_instructions = '''\nLabel each issue.\n'''\n")
        mine.write_text(text, encoding='utf-8')
        (self.codex_agents / 'pr_explorer.toml').write_text(
            'name = "pr_explorer"\ndescription = "x"\ndeveloper_instructions = "y"\n', encoding='utf-8')
        found = {f['name']: f for f in registry_files.found(self.clients) if f['kind'] == 'persona'}
        self.assertEqual((found['triage']['description'], found['triage']['problem']), ('Sorts incoming issues', ''))
        self.assertIn('lower-case', found['pr_explorer']['problem'])
        adopted = registry_files.adopt(str(mine), 'persona', self.clients)
        meta, body = registry.front_matter(adopted['files']['PERSONA.md'])
        self.assertEqual((meta['codex'], body.strip()), ({'model_reasoning_effort': 'high'}, 'Label each issue.'))
        self.assertEqual(mine.read_text(encoding='utf-8'), text)  # Left as the user wrote it, and managed.
        self.assertEqual(self.manifest(self.codex_agents)['triage']['id'], adopted['id'])
        self.assertTrue((self.claude_agents / 'triage.md').is_file())
        self.assertEqual([p for p in self.apply()['problems'] if 'triage' in p['path']], [])

    def test_the_dashboard_makes_edits_and_adopts_through_the_api(self):
        from fastapi.testclient import TestClient
        from imprint.api import app
        client = dashboard_client(app)
        with patch.object(registry_files, '_clients', return_value=self.clients):
            made = client.post('/api/skills', json={'kind': 'skill', 'name': 'deploy', 'description': 'Deploy it',
                                                    'instructions': 'Run make deploy.'})
            self.assertEqual(made.status_code, 200, made.text)
            item = made.json()
            self.assertEqual(item['report']['problems'], [])
            self.assertTrue((self.claude_skills / 'deploy' / 'SKILL.md').is_file())
            refused = client.post('/api/skills', json={'kind': 'skill', 'name': 'Bad Name', 'description': 'x',
                                                       'instructions': 'y'})
            self.assertEqual(refused.status_code, 400)
            self.assertIn('lower-case', refused.json()['error'])
            listed = client.get('/api/skills').json()
            self.assertEqual([i['name'] for i in listed['items']], ['deploy'])
            self.assertEqual(listed['main'], {'skill': 'SKILL.md', 'persona': 'PERSONA.md'})
            changed = client.patch(f"/api/skills/{item['id']}", json={'files': skill(body='Changed')})
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertIn('Changed', (self.shared / 'deploy' / 'SKILL.md').read_text())
            detail = client.get(f"/api/skills/{item['id']}").json()
            self.assertEqual(detail['history'][0]['hash'], item['hash'])
            self.assertNotIn('files', detail['history'][0])
            restored = client.patch(f"/api/skills/{item['id']}", json={'restore': item['hash']})
            self.assertEqual(restored.json()['hash'], item['hash'])
            retired = client.patch(f"/api/skills/{item['id']}", json={'state': 'retired'})
            self.assertEqual(retired.json()['state'], 'retired')
            self.assertFalse((self.claude_skills / 'deploy').exists())
            self.assertEqual(client.patch(f"/api/skills/{'0' * 32}", json={'state': 'active'}).status_code, 404)
            self.assertEqual(client.get(f"/api/skills/{'0' * 32}").status_code, 404)
            theirs = self.shared / 'lint'
            theirs.mkdir(parents=True)
            (theirs / 'SKILL.md').write_text(skill(name='lint', description='Lint it')['SKILL.md'])
            applied = client.post('/api/skills/apply').json()
            self.assertEqual([f['name'] for f in applied['found']], ['lint'])
            adopted = client.post('/api/skills/adopt', json={'path': str(theirs), 'kind': 'skill'})
            self.assertEqual((adopted.status_code, adopted.json()['name']), (200, 'lint'))
            self.assertEqual(client.post('/api/skills/adopt', json={'path': str(theirs), 'kind': 'skill'}).status_code,
                             404)

    def test_the_cli_adds_lists_disables_and_removes(self):
        import contextlib
        import io
        from imprint import cli_skills
        source = self.home / 'drafts' / 'deploy'
        source.mkdir(parents=True)
        (source / 'SKILL.md').write_text(skill()['SKILL.md'], newline='')
        out = io.StringIO()
        with patch.object(registry_files, '_clients', return_value=self.clients), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli_skills.main(['apply', '--if-needed']), 0)  # Nothing yet: not even the store.
            self.assertFalse(registry.exists())
            self.assertEqual(cli_skills.main(['add', str(source / 'SKILL.md')]), 0)  # A SKILL.md names its folder.
            self.assertTrue((self.claude_skills / 'deploy' / 'SKILL.md').is_file())
            self.assertEqual(cli_skills.main(['list']), 0)
            self.assertEqual(cli_skills.main(['disable', 'deploy']), 0)
            self.assertFalse((self.claude_skills / 'deploy').exists())
            self.assertEqual(cli_skills.main(['remove', 'deploy']), 0)
            with self.assertRaises(SystemExit):
                cli_skills.main(['enable', 'deploy'])  # Removed: no longer found by name.
        self.assertIn('Added skill deploy.', out.getvalue())
        self.assertIn('Disabled skill deploy.', out.getvalue())
        self.assertEqual(registry.list_all()[0]['state'], 'retired')

    def test_the_cli_writes_utf8_when_its_output_is_redirected(self):
        # Windows gives redirected output its ANSI code page (cp1252 here),
        # which cannot encode the report's arrow or a skill's own text.
        import io
        from imprint import cli_skills
        registry.create('skill', skill(description='Ship it → production', body='Run „make deploy“.'))
        out = io.TextIOWrapper(io.BytesIO(), encoding='cp1252')
        err = io.TextIOWrapper(io.BytesIO(), encoding='cp1252')
        with patch.object(registry_files, '_clients', return_value=self.clients), \
                patch('sys.stdout', out), patch('sys.stderr', err):
            self.assertEqual(cli_skills.main(['show', 'deploy']), 0)
            self.assertEqual(cli_skills.main(['apply']), 0)  # Its report reads "skills → <folder>".
            out.flush()
        printed = out.buffer.getvalue().decode('utf-8')
        self.assertIn('Ship it → production', printed)
        self.assertIn('Run „make deploy“.', printed)
        self.assertIn(f'skills → {self.claude_skills}', printed)


if __name__ == '__main__':
    unittest.main()
