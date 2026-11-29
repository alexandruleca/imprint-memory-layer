"""A device's Dispatcher sets up the projects it has work for (ADR 0253)."""

import json
import os
import shutil
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from imprint import tasks, workspace_policy
from imprint.dispatch import dispatched, folders, loop, setup, status, store

from test_dispatch_loop import LoopCase
from test_dispatch_run import _git


def _local_sources():
    """Let a test clone from a folder: the Board never carries one (ADR 0253)."""
    same = lambda url: url if isinstance(url, str) and url else None  # noqa: E731
    return [patch('imprint.tasks.work.clean_remote', side_effect=same), patch.object(tasks, 'clean_remote', side_effect=same),
            patch.object(setup, 'ALLOWED_PROTOCOLS', 'file')]


class SetupCase(LoopCase):
    def setUp(self):
        super().setUp()
        setup.reset()
        self.addCleanup(setup.reset)
        # The other project lives in a remote this device can clone; no folder for it here.
        self.origin = self.root / 'origin' / 'garden.git'
        seed = self.root / 'seed'
        seed.mkdir()
        _git(seed, 'init', '-q', '-b', 'dev')
        (seed / 'README.md').write_text('garden\n')
        _git(seed, 'add', 'README.md')
        _git(seed, 'commit', '-q', '-m', 'first')
        self.origin.parent.mkdir()
        _git(self.root, 'clone', '-q', '--bare', str(seed), str(self.origin))
        self.other = tasks.create('Water the plants', project='garden', status='ready', acceptance=['ok'],
                                  priority='P1')['id']
        status.switch('default', True)

    def local(self):
        for patcher in _local_sources():
            patcher.start()
            self.addCleanup(patcher.stop)
        tasks.record_project_source('garden', str(self.origin), 'dev')


class RecordingTests(SetupCase):
    def test_a_project_s_source_is_recorded_without_credentials_and_only_as_a_git_url(self):
        self.assertTrue(tasks.record_project_source('shop', 'https://me:secret@git.example.com/o/shop.git', 'dev'))
        self.assertEqual(tasks.project_source('shop')['remote'], 'https://git.example.com/o/shop.git')
        self.assertFalse(tasks.record_project_source('shop', 'https://git.example.com/o/shop.git', 'dev'))  # unchanged
        for refused in ('file:///srv/shop.git', '/srv/shop.git', 'C:\\code\\shop', 'ext::sh', 'git@host:-oProxy=x'):
            self.assertFalse(tasks.record_project_source('shop', refused, 'dev'), refused)
        self.assertFalse(tasks.record_project_source('shop', 'git@github.com:o/shop.git', '-bad'))
        self.assertTrue(tasks.record_project_source('shop', 'git@github.com:o/shop.git', 'main'))
        self.assertEqual(tasks.project_source('shop')['base'], 'main')

    def test_a_device_records_the_remote_and_branch_of_its_folder(self):
        _git(self.repo, 'remote', 'add', 'origin', 'https://token@git.example.com/o/shop.git')
        folder = folders.resolve('shop')
        self.assertTrue(setup.record('default', 'shop', folder))
        self.assertEqual(tasks.project_source('shop')['remote'], 'https://git.example.com/o/shop.git')
        self.assertEqual(tasks.project_source('shop')['base'], 'dev')
        self.assertFalse(setup.record('default', 'shop', folder))  # at most hourly

    def test_a_device_with_no_role_on_still_records_its_projects(self):
        _git(self.repo, 'remote', 'add', 'origin', 'git@git.example.com:o/shop.git')
        status.switch('default', False)
        setup.setup_pass()
        self.assertEqual(tasks.project_source('shop')['remote'], 'git@git.example.com:o/shop.git')
        self.assertFalse((self.home / '.imprint' / 'projects').exists())  # and sets nothing up

    def test_a_source_a_paired_device_sends_is_checked_like_one_recorded_here(self):
        def arrives(remote):
            tasks.sync_import([{'type': 'setting', 'key': 'project:garden', 'updated_at': time.time() + 1,
                                'value': json.dumps({'remote': remote, 'base': 'dev'})}])
        arrives('/home/someone/garden')
        self.assertIsNone(tasks.project_source('garden'))
        arrives('https://git.example.com/o/garden.git')
        self.assertEqual(tasks.project_source('garden')['remote'], 'https://git.example.com/o/garden.git')


class SettingUpTests(SetupCase):
    def test_only_projects_with_work_for_the_roles_and_no_folder_are_wanted(self):
        self.assertEqual(setup.wanted('default', {'work'}), ['garden'])  # shop has a folder
        self.assertEqual(setup.wanted('default', {'review'}), [])
        tasks.move(self.other, 'review')
        self.assertEqual(setup.wanted('default', {'review'}), ['garden'])

    def test_a_project_is_cloned_mapped_and_then_worked(self):
        self.local()
        done = setup.set_up('default', 'garden')
        self.assertEqual(done['state'], 'ready', done)
        clone = self.home / '.imprint' / 'projects' / 'garden'
        self.assertEqual(Path(done['path']).resolve(), clone.resolve())
        self.assertEqual((clone / 'README.md').read_text(), 'garden\n')
        found = folders.resolve('garden')
        self.assertTrue(found['ok'], found)
        self.assertEqual(found['branch'], 'dev')
        self.assertEqual([c['project'] for c in store.clones('default')], ['garden'])
        shown = {s['project']: s for s in status.status('default', projects=False)['setup']}
        self.assertTrue(shown['garden']['imprint_clone'])
        # The Dispatcher works the project's Task in the clone.
        run = dispatched.run(self.other)
        self.assertEqual(run['outcome'], 'review', run)
        self.assertEqual(setup.set_up('default', 'garden')['state'], 'ready')  # a second pass keeps the clone

    def test_a_project_without_a_recorded_source_waits_and_backs_off(self):
        first = setup.set_up('default', 'garden')
        self.assertEqual((first['state'], first['tries']), ('failed', 1))
        self.assertIn('no device has recorded', first['reason'])
        self.assertEqual(setup.set_up('default', 'garden'), first)  # not tried again before its time
        with patch.object(setup.time, 'time', return_value=first['next_at'] + 1):
            again = setup.set_up('default', 'garden')
        self.assertEqual(again['tries'], 2)
        self.assertGreater(again['next_at'] - again['at'], 60)

    def test_a_clone_that_fails_says_why(self):
        self.local()
        tasks.record_project_source('garden', str(self.root / 'nowhere.git'), 'dev')
        failed = setup.set_up('default', 'garden')
        self.assertEqual(failed['state'], 'failed')
        self.assertTrue(failed['reason'])
        self.assertFalse((self.home / '.imprint' / 'projects' / 'garden' / '.git').exists())
        shown = {s['project']: s for s in status.status('default', projects=False)['setup']}
        self.assertEqual(shown['garden']['state'], 'failed')

    def test_the_setting_switches_setup_off(self):
        self.local()
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_SETUP_PROJECTS': 'false'}):
            setup.setup_pass()
        self.assertFalse((self.home / '.imprint' / 'projects' / 'garden').exists())
        setup.setup_pass()
        self.assertTrue((self.home / '.imprint' / 'projects' / 'garden' / '.git').exists())

    def test_a_windows_device_whose_projects_live_in_one_distribution_sets_up_there(self):
        roots = ['\\\\wsl.localhost\\Ubuntu-26.04\\home\\me\\code\\shop', '\\\\wsl.localhost\\Ubuntu-26.04\\home\\me\\x']
        with patch.object(setup.sys, 'platform', 'win32'), \
             patch.object(setup.workspace_policy, 'mapped_roots', return_value=roots), \
             patch('imprint.agent_activity.recent_directories', return_value=[]), \
             patch.object(setup.folders, 'distributions', return_value=['Ubuntu-26.04']):
            self.assertEqual(setup.place('default'), 'Ubuntu-26.04')
            with patch.object(setup.workspace_policy, 'mapped_roots', return_value=[*roots, 'C:\\code\\other']):
                self.assertIsNone(setup.place('default'))  # one project on Windows: set up on Windows
        self.assertIsNone(setup.place('default'))  # not Windows: this system

    def test_a_clone_goes_into_the_distribution_through_wsl(self):
        self.local()
        from imprint.dispatch import wsl
        calls = []
        with patch.object(setup, 'place', return_value='Ubuntu-26.04'), \
             patch.object(wsl, 'home', return_value='/home/me'), \
             patch.object(wsl, 'run', side_effect=lambda d, argv, timeout=30: calls.append(argv) or ''), \
             patch.object(wsl, 'call', side_effect=lambda d, argv, timeout=30: calls.append(argv) or (128, '', 'fatal: denied')):
            failed = setup.set_up('default', 'garden')
        self.assertEqual(failed['reason'], 'fatal: denied')
        clone = calls[-1]
        self.assertIn('GIT_TERMINAL_PROMPT=0', clone)
        self.assertIn('GIT_ALLOW_PROTOCOL=file', clone)
        self.assertEqual(clone[-6:], ['clone', '--branch', 'dev', '--', str(self.origin), '/home/me/.imprint/projects/garden'])


if __name__ == '__main__':
    unittest.main()
