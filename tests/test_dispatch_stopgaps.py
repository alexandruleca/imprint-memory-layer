"""Stopgap settings: record, due symptom, restore Question, Dispatched refuse (ADR 0321)."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from imprint import agent_activity, config_schema, landing, tasks, workspace_policy
from imprint.dispatch import mend_log, stopgaps, store, symptoms


class StopgapCase(unittest.TestCase):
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

    def test_keep_clears_stopgap_without_restoring(self):
        config_schema.set_value('dispatch.unlanded_limit', '0', until_date='2026-01-01')
        entry = stopgaps.active('default')[0]
        asked_task = stopgaps.ask_restore(entry)
        tasks.answer(asked_task['id'], option=2)
        value, _ = config_schema.resolve('dispatch.unlanded_limit')
        self.assertEqual(value, 0)
        self.assertIsNotNone(stopgaps.get(entry['id'])['resolved_at'])

    def test_dispatched_session_cannot_set_value(self):
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'run1'}):
            with self.assertRaises(PermissionError):
                config_schema.set_value('dispatch.unlanded_limit', '3')

    def test_drift_listed_once_in_digest(self):
        config_schema.set_value('dispatch.unlanded_limit', '0')
        past = time.time() - (stopgaps.DRIFT_SECONDS + 60)
        with closing(store._connect()) as conn, conn:
            stopgaps._ensure(conn)
            conn.execute('UPDATE setting_changes SET at = ? WHERE key = ?',
                         (past, 'dispatch.unlanded_limit'))
        rows = mend_log.digests('default', now=time.time())
        self.assertTrue(rows)
        self.assertIn('dispatch.unlanded_limit', rows[0]['reason'])
        self.assertEqual(stopgaps.drift_for_digest(), [])


if __name__ == '__main__':
    unittest.main()
