"""Stopgap settings: record, due symptom, restore Question, Dispatched refuse (ADR 0329)."""

from __future__ import annotations

import io
import os
import subprocess
import tempfile
import time
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, cli_tasks, config, config_schema, landing, needs_you, tasks, workspace_policy
from imprint.device import current
from imprint.dispatch import mend_log, stopgaps, store, symptoms
from imprint.dispatch import status as dispatch_status


class StopgapBase(unittest.TestCase):
    def setUp(self):
        symptoms.reset()
        self.addCleanup(symptoms.reset)
        landing.reset()
        self.addCleanup(landing.reset)
        stopgaps.set_installed_tip(None)
        stopgaps.set_ancestry_repo(None)
        self.addCleanup(lambda: stopgaps.set_installed_tip(None))
        self.addCleanup(lambda: stopgaps.set_ancestry_repo(None))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        env = patch.dict(os.environ, {
            'IMPRINT_DATA_DIR': str(self.root / 'data'),
            'IMPRINT_WORKSPACE': 'default',
            'HOME': str(self.root / 'home'),
            'USERPROFILE': str(self.root / 'home'),
        })
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        (self.root / 'home').mkdir()
        (self.root / 'code' / 'shop').mkdir(parents=True)
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        workspace_policy.map_project('shop', str(self.root / 'code' / 'shop'))


class StopgapCase(StopgapBase):
    def test_record_stopgap_from_set_value_and_show_active(self):
        previous, _ = config_schema.resolve('dispatch.unlanded_limit')
        config_schema.set_value('dispatch.unlanded_limit', '0', until_tasks='T-99bj7,T-28cja')
        active = stopgaps.active('default', key='dispatch.unlanded_limit')
        self.assertEqual(len(active), 1)
        entry = active[0]
        self.assertEqual(entry['previous'], previous)
        self.assertEqual(entry['current'], 0)
        self.assertEqual(entry['until_kind'], 'tasks')
        self.assertEqual(entry['until_value'], ['T-99bj7', 'T-28cja'])

    def test_date_stopgap_due_when_date_passes(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-12-01')
        entry = stopgaps.active('default')[0]
        due_at = time.mktime(time.strptime('2026-12-02', '%Y-%m-%d'))
        early = time.mktime(time.strptime('2026-11-30', '%Y-%m-%d'))
        self.assertTrue(stopgaps.condition_holds(entry, now=due_at))
        self.assertFalse(stopgaps.condition_holds(entry, now=early))
        found = symptoms.compute('default', now=due_at, ci=symptoms.CACHED)
        self.assertTrue(any(row['kind'] == symptoms.STOPGAP_DUE for row in found))

    def test_commit_stopgap_due_when_installed_tip_contains_commit(self):
        tip = 'a' * 40
        needed = 'b' * 40
        with patch.object(stopgaps, '_is_ancestor', side_effect=lambda commit, tip_, path: commit == needed):
            stopgaps.set_installed_tip(tip)
            stopgaps.set_ancestry_repo(str(self.root))
            stopgaps.record('default', stopgaps.KIND_SETTING, 'dispatch.unlanded_limit',
                            5, 0, stopgaps.UNTIL_COMMITS, [needed])
            entry = stopgaps.active('default')[0]
            self.assertTrue(stopgaps.condition_holds(entry, tip=tip, repo=str(self.root)))
            found = [row for row in symptoms.compute('default', ci=symptoms.CACHED)
                     if row['kind'] == symptoms.STOPGAP_DUE]
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].get('stopgap'), entry['id'])

    def test_question_is_access_and_restore_applies_set_value(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        entry = stopgaps.active('default')[0]
        asked_task = stopgaps.ask_restore(entry)
        state = tasks.get(asked_task['id'])
        question = tasks.pending_question(state)
        self.assertIsNotNone(question)
        self.assertEqual(question['category'], 'access')
        self.assertEqual(question.get('stopgap'), entry['id'])
        restore = stopgaps.restore_option(entry)
        self.assertIn(restore, question['options'])
        self.assertEqual(tasks.assume_due('default', hours=0.0001), [])
        tasks.answer(asked_task['id'], option=1)
        value, _ = config_schema.resolve('dispatch.unlanded_limit')
        self.assertEqual(value, entry['previous'])
        self.assertIsNotNone(stopgaps.get(entry['id'])['resolved_at'])
        closed = tasks.get(asked_task['id'])
        self.assertEqual(closed['status'], 'done')  # the answered restore Task leaves the Board's open work
        self.assertTrue(any('Restored dispatch.unlanded_limit to 5' in c['text'] for c in closed['comments']))

    def test_keep_clears_stopgap_without_restoring(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        entry = stopgaps.active('default')[0]
        asked_task = stopgaps.ask_restore(entry)
        tasks.answer(asked_task['id'], option=2)
        value, _ = config_schema.resolve('dispatch.unlanded_limit')
        self.assertEqual(value, 0)
        self.assertIsNotNone(stopgaps.get(entry['id'])['resolved_at'])
        closed = tasks.get(asked_task['id'])
        self.assertEqual(closed['status'], 'done')
        self.assertTrue(any('Kept dispatch.unlanded_limit at 0' in c['text'] for c in closed['comments']))

    def test_dispatched_session_cannot_set_value(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run1'}):
            with self.assertRaises(PermissionError):
                config_schema.set_value('dispatch.unlanded_limit', '3')

    def _age_drift(self, key='dispatch.unlanded_limit'):
        past = time.time() - (stopgaps.DRIFT_SECONDS + 60)
        with closing(store._connect()) as conn, conn:
            stopgaps._ensure(conn)
            conn.execute('UPDATE setting_changes SET at = ? WHERE key = ?', (past, key))

    @staticmethod
    def _drift_rows(rows):
        return [row['id'] for row in rows if row['digest']['settings']]

    def test_secret_setting_cannot_be_a_stopgap_or_appear_in_drift(self):
        key = 'huggingface.token'
        config_schema.set_value(key, 'example-original')
        with self.assertRaisesRegex(ValueError, 'cannot be marked temporary'):
            config_schema.set_value(key, 'example-replacement', until_date='2026-01-01')
        self.assertEqual(config_schema.resolve(key)[0], 'example-original')
        self.assertEqual(stopgaps.active(key=key), [])
        with closing(store._connect()) as conn, conn:
            self.assertIsNone(conn.execute('SELECT value FROM setting_changes WHERE key = ?', (key,)).fetchone())
        # A row from a development build must also stay out of the digest.
        stopgaps.note_setting_change(key, 'example-original')
        self._age_drift(key)
        self.assertEqual(stopgaps.drift(), [])

    def test_legacy_secret_stopgap_is_hidden_and_cannot_create_a_question(self):
        from imprint.api import api_config

        key = 'huggingface.token'
        with closing(store._connect()) as conn, conn:
            stopgaps._ensure(conn)
            conn.execute(
                'INSERT INTO stopgaps (id, workspace, kind, key, previous, current, until_kind, until_value, at)'
                ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                ('old-secret', 'default', stopgaps.KIND_SETTING, key, '"example-original"',
                 '"example-temporary"', stopgaps.UNTIL_DATE, '"2026-01-01"', time.time()))
        row = next(row for row in api_config()['settings'] if row['key'] == key)
        self.assertNotIn('stopgap', row)
        self.assertIsNone(stopgaps.get('old-secret'))
        with self.assertRaisesRegex(ValueError, 'cannot have restore Questions'):
            stopgaps.ask_restore({'kind': stopgaps.KIND_SETTING, 'key': key})

    def test_drift_stays_on_its_digest_until_read_then_is_not_listed_again(self):
        config_schema.set_value('dispatch.unlanded_limit', '0')
        self._age_drift()
        now = time.time()
        first = mend_log.digests('default', now=now)
        self.assertEqual(len(self._drift_rows(first)), 1)
        self.assertIn('dispatch.unlanded_limit', first[0]['reason'])
        # Every read until the person reads it shows it on the same digest.
        self.assertEqual(self._drift_rows(mend_log.digests('default', now=now)), self._drift_rows(first))
        needs_you.dismiss(self._drift_rows(first)[0], 'default')
        later = mend_log.digests('default', now=now + 86400)
        listed = [row['id'] for row in later if row['digest']['settings']]
        self.assertEqual(listed, self._drift_rows(first), 'no later digest lists it again')

    def test_drift_waits_for_the_next_digest_when_yesterdays_was_read(self):
        now = time.time()
        yesterday = mend_log._digest_id(current()['id'], date.fromtimestamp(now) - timedelta(days=1))
        needs_you.dismiss(yesterday, 'default')
        config_schema.set_value('dispatch.unlanded_limit', '0')
        self._age_drift()
        self.assertEqual(self._drift_rows(mend_log.digests('default', now=now)), [])
        tomorrow = mend_log.digests('default', now=now + 86400)
        self.assertEqual(len(self._drift_rows(tomorrow)), 1)
        self.assertNotEqual(self._drift_rows(tomorrow)[0], yesterday)


class InstalledTipCase(StopgapBase):
    """The installed tip comes from the binary's version: no tip override."""

    def setUp(self):
        super().setUp()
        self.repo = self.root / 'imprint'
        self.repo.mkdir()
        self._git('init', '-q')
        self.landed = self._commit('landed')
        self.release = self._commit('release')
        self._git('tag', 'v0.1.0')
        self.later = self._commit('later')
        stopgaps.set_ancestry_repo(str(self.repo))

    def _git(self, *args):
        return subprocess.run(['git', '-C', str(self.repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid',
                               '-c', 'commit.gpgsign=false', *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    def _commit(self, name):
        (self.repo / name).write_text(name)
        self._git('add', name)
        self._git('commit', '-q', '-m', name)
        return self._git('rev-parse', 'HEAD')

    def _due(self, version):
        with patch.object(stopgaps, 'installed_version', return_value=version):
            return [row for row in symptoms.compute('default', ci=symptoms.CACHED)
                    if row['kind'] == symptoms.STOPGAP_DUE]

    def test_release_tag_resolves_through_the_checkout(self):
        self.assertEqual(stopgaps.installed_tip(version='v0.1.0', repo=str(self.repo)), self.release)
        self.assertEqual(stopgaps.installed_tip(version='0.1.0', repo=str(self.repo)), self.release)
        self.assertIsNone(stopgaps.installed_tip(version='v9.9.9', repo=str(self.repo)))
        self.assertIsNone(stopgaps.installed_tip(version='--output=x', repo=str(self.repo)))
        describe = f'v0.1.0-1-g{self.later[:9]}'
        self.assertEqual(stopgaps.installed_tip(version=describe, repo=str(self.repo)), self.later[:9])

    def test_commit_stopgap_due_once_the_installed_release_carries_it(self):
        stopgaps.record('default', stopgaps.KIND_SETTING, 'dispatch.unlanded_limit',
                        5, 0, stopgaps.UNTIL_COMMITS, [self.landed[:10]])
        self.assertEqual(len(self._due('v0.1.0')), 1)
        stopgaps.resolve(stopgaps.active('default')[0]['id'])
        stopgaps.record('default', stopgaps.KIND_SETTING, 'dispatch.unlanded_limit',
                        5, 0, stopgaps.UNTIL_COMMITS, [self.later])
        self.assertEqual(self._due('v0.1.0'), [], 'a commit after the release is not installed yet')
        self.assertEqual(len(self._due(f'v0.1.0-1-g{self.later[:9]}')), 1)

    def test_task_stopgap_due_from_the_tasks_landed_commit(self):
        made = tasks.create('Fix landing', project='shop', status='ready', acceptance=['lands'])
        worker = tasks.agent('conversation:w0rk', name='worker', client='claude-code')
        tasks.claim(made['id'], actor=worker, workspace='default')
        tasks.checkpoint(made['id'], 'done', commit=self.landed, branch='task/x', actor=worker)
        config_schema.set_value('dispatch.unlanded_limit', '0', until_tasks=made['id'])
        self.assertEqual(self._due(''), [], 'no installed version: nothing is due')
        self.assertEqual(len(self._due('v0.1.0')), 1)

    def test_installed_version_reads_the_binary(self):
        stopgaps._version_cache = None
        self.addCleanup(setattr, stopgaps, '_version_cache', None)
        done = subprocess.CompletedProcess([], 0, stdout='imprint v0.1.0\n', stderr='')
        with patch.object(stopgaps.subprocess, 'run', return_value=done) as run:
            self.assertEqual(stopgaps.installed_version(), 'v0.1.0')
            self.assertEqual(stopgaps.installed_version(), 'v0.1.0')
        self.assertEqual(run.call_count, 1, 'kept for VERSION_TTL')
        self.assertEqual(run.call_args.args[0][1:], ['version'])


class PersonOnlyCase(StopgapBase):
    """No Dispatched path changes a stopgapped setting or role, and the person's own change ends the stopgap."""

    def _dispatched(self):
        return patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run1'})

    def test_dispatched_session_cannot_reset_one_or_every_setting(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2099-01-01')
        with self._dispatched():
            with self.assertRaises(PermissionError):
                config_schema.reset_value('dispatch.unlanded_limit')
            with self.assertRaises(PermissionError):
                config_schema.reset_all()
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                config_schema.cli_reset_all()
        self.assertEqual(config_schema.resolve('dispatch.unlanded_limit')[0], 0)
        self.assertEqual(len(stopgaps.active('default')), 1)

    def test_dispatched_session_cannot_answer_a_restore_question(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        entry = stopgaps.active('default')[0]
        asked = stopgaps.ask_restore(entry)
        with self._dispatched():
            with self.assertRaises(PermissionError):
                tasks.answer(asked['id'], option=1)
            self.assertFalse(stopgaps.apply_synced_answer(entry))
            with self.assertRaises(PermissionError):
                stopgaps._restore(entry)
        self.assertEqual(config_schema.resolve('dispatch.unlanded_limit')[0], 0)
        self.assertIsNotNone(tasks.pending_question(tasks.get(asked['id'])))

    def test_dispatched_session_cannot_record_a_role_stopgap(self):
        dispatch_status.set_roles('default', {'work', 'review', 'land'})
        with self._dispatched(), self.assertRaises(PermissionError):
            dispatch_status.set_roles('default', {'work', 'review'}, until_tasks='T-99bj7')
        self.assertIn('land', store.roles('default'))
        self.assertEqual(stopgaps.active('default'), [])

    def test_answer_from_a_paired_device_restores_on_the_origin_device(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        entry = stopgaps.active('default')[0]
        asked = stopgaps.ask_restore(entry)
        # The answer arrives through the Board's sync: nothing applies it where it was given.
        with patch.object(stopgaps, 'apply_answer', return_value=None):
            tasks.answer(asked['id'], option=1)
        self.assertEqual(config_schema.resolve('dispatch.unlanded_limit')[0], 0)
        found = [row for row in symptoms.compute('default', ci=symptoms.CACHED)
                 if row['kind'] == symptoms.STOPGAP_DUE]
        self.assertEqual(found, [])
        self.assertEqual(config_schema.resolve('dispatch.unlanded_limit')[0], entry['previous'])
        self.assertIsNotNone(stopgaps.get(entry['id'])['resolved_at'])
        self.assertEqual(tasks.get(asked['id'])['status'], 'done')

    def test_a_synced_answer_that_cannot_apply_leaves_the_stopgap_for_the_next_pass(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        entry = stopgaps.active('default')[0]
        asked = stopgaps.ask_restore(entry)
        with patch.object(stopgaps, 'apply_answer', return_value=None):
            tasks.answer(asked['id'], option=1)
        with patch.object(stopgaps, '_restore', side_effect=ValueError('bad value')), \
                redirect_stderr(io.StringIO()) as said:
            found = [row for row in symptoms.compute('default', ci=symptoms.CACHED)
                     if row['kind'] == symptoms.STOPGAP_DUE]
        self.assertEqual(len(found), 1)
        self.assertIn('bad value', said.getvalue())
        self.assertIsNone(stopgaps.get(entry['id'])['resolved_at'])

    def test_setting_by_hand_ends_the_stopgap(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        config_schema.set_value('dispatch.unlanded_limit', '3')
        self.assertEqual(stopgaps.active('default'), [])
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        config_schema.reset_value('dispatch.unlanded_limit')
        self.assertEqual(stopgaps.active('default'), [])

    def test_a_second_stopgap_keeps_the_first_earlier_value(self):
        previous, _ = config_schema.resolve('dispatch.unlanded_limit')
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        config_schema.set_value('dispatch.unlanded_limit', '1', until_tasks='T-99bj7')
        [entry] = stopgaps.active('default')
        self.assertEqual((entry['previous'], entry['current'], entry['until_kind']), (previous, 1, 'tasks'))

    def test_replacement_across_workspaces_invalidates_the_old_question(self):
        config.register_workspace("other")
        key = 'dispatch.unlanded_limit'
        previous, _ = config_schema.resolve(key)
        config_schema.set_value(key, '0', until_date='2026-01-01', workspace='default')
        [first] = stopgaps.active('default')
        asked = stopgaps.ask_restore(first)

        config_schema.set_value(key, '1', until_date='2026-02-01', workspace='other')
        [replacement] = stopgaps.active()
        self.assertEqual((replacement['workspace'], replacement['previous']), ('other', previous))
        self.assertEqual(stopgaps.active('default'), [])

        tasks.answer(asked['id'], option=1, workspace='default')
        self.assertEqual(config_schema.resolve(key)[0], 1)
        self.assertEqual(stopgaps.active(), [replacement])
        asked = stopgaps.ask_restore(replacement)
        tasks.answer(asked['id'], option=1, workspace='other')
        self.assertEqual(config_schema.resolve(key)[0], previous)
        self.assertEqual(stopgaps.active(), [])

    def test_legacy_workspace_duplicates_keep_the_original_baseline_and_latest_condition(self):
        key = 'dispatch.unlanded_limit'
        config_schema.set_value(key, '0', until_date='2026-01-01')
        [first] = stopgaps.active()
        with closing(store._connect()) as conn, conn:
            conn.execute('DROP INDEX stopgaps_active_setting')
            conn.execute('CREATE UNIQUE INDEX stopgaps_active ON stopgaps (workspace, kind, key)'
                         ' WHERE resolved_at IS NULL')
            conn.execute(
                'INSERT INTO stopgaps (id, workspace, kind, key, previous, current, until_kind, until_value,'
                ' at, question_task) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                ('old-latest', 'other', stopgaps.KIND_SETTING, key, '0', '1',
                 stopgaps.UNTIL_DATE, '"2026-02-01"', first['at'] + 1, 'T-old'))
        [entry] = stopgaps.active()
        self.assertEqual((entry['workspace'], entry['previous'], entry['until_value'], entry['question_task']),
                         ('other', first['previous'], '2026-02-01', None))
        self.assertIsNone(stopgaps.get(first['id']))
        self.assertIsNone(stopgaps.get('old-latest'))


class RoleStopgapCase(StopgapBase):
    def test_cli_records_a_role_stopgap_and_the_answer_switches_it_back(self):
        dispatch_status.set_roles('default', {'work', 'review', 'land'})
        with redirect_stdout(io.StringIO()) as out:
            code = cli_tasks.main(['dispatch', 'roles', 'work,review', '--until-tasks', 'T-99bj7,T-28cja',
                                   '--workspace', 'default'])
        self.assertEqual(code, 0)
        self.assertIn('Stopgap: land back on', out.getvalue())
        [entry] = stopgaps.active('default')
        self.assertEqual((entry['kind'], entry['key'], entry['previous'], entry['current']),
                         (stopgaps.KIND_ROLE, 'land', 'on', 'off'))
        shown = dispatch_status._role_stopgaps('default')
        self.assertEqual([row['role'] for row in shown], ['land'])
        asked = stopgaps.ask_restore(entry)
        self.assertEqual(tasks.pending_question(tasks.get(asked['id']))['options'][0],
                         'Restore Dispatcher role land to on')
        tasks.answer(asked['id'], option=1)
        self.assertIn('land', store.roles('default'))
        self.assertEqual(stopgaps.active('default'), [])

    def test_switching_the_role_by_hand_ends_its_stopgap_only(self):
        dispatch_status.set_roles('default', {'work', 'review', 'land'})
        dispatch_status.set_roles('default', {'work', 'review'}, until_date='2099-01-01')
        dispatch_status.set_roles('default', {'work'})
        self.assertEqual(len(stopgaps.active('default')), 1, 'switching Review leaves the Land stopgap')
        dispatch_status.set_roles('default', {'work', 'land'})
        self.assertEqual(stopgaps.active('default'), [])

    def test_a_condition_without_a_switch_is_refused(self):
        dispatch_status.set_roles('default', {'work'})
        with self.assertRaises(ValueError):
            dispatch_status.set_roles('default', {'work'}, until_date='2099-01-01')


if __name__ == '__main__':
    unittest.main()
