"""Work starts no new Ready Task while reviewed Tasks wait to land (ADR 0289)."""

import time
from unittest.mock import patch

from imprint import cli_tasks, config_schema, landing, needs_you, tasks
from imprint.dispatch import loop, status, store

from test_dispatch_loop import LoopCase
from test_needs_you import NeedsYouCase


def _seed_unlanded(done_ids, *, project='shop', reason=landing.WAITING_MERGE):
    """Warm Landing 2's cache so every Done Task in ``done_ids`` is not landed."""
    by_id = {
        task_id: landing._answer(landed=False, reason=reason, since=time.time() - 100)
        for task_id in done_ids
    }
    landing._cache['default'] = {
        'at': time.time(),
        'by_id': by_id,
        'deploy_on': 'land' in store.roles('default'),
    }
    return by_id


def _finish_done(title='Reviewed', project='shop') -> str:
    agent = tasks.agent('conversation:worker', name='anvil', client='codex')
    task = tasks.create(title, project=project, acceptance=['ok'], status='ready')['id']
    tasks.claim(task, actor=agent)
    tasks.checkpoint(task, 'worked', branch=f'task/{task[2:]}-work', commit='a' * 40, actor=agent)
    tasks.move(task, 'review', actor=agent)
    tasks.move(task, 'done')
    return task


class UnlandedGateTests(LoopCase):
    def setUp(self):
        super().setUp()
        landing.reset()
        self.addCleanup(landing.reset)
        config_schema.set_value('dispatch.unlanded_limit', '3')
        status.set_roles('default', {'work', 'review', 'land'})

    def test_work_starts_no_new_ready_task_at_the_limit(self):
        done = [_finish_done(f'Done {n}') for n in range(3)]
        _seed_unlanded(done)
        ready = tasks.create('New work', project='shop', acceptance=['ok'], status='ready')['id']
        # The LoopCase fixture Task is also Ready in shop; neither may start.
        ids = {state['id'] for state in loop.candidates('default')}
        self.assertNotIn(ready, ids)
        self.assertNotIn(self.task, ids)
        self.assertIsNone(self.dispatcher.dispatch())

    def test_reviews_and_deploy_still_run_while_work_is_gated(self):
        done = [_finish_done(f'Done {n}') for n in range(3)]
        _seed_unlanded(done)
        agent = tasks.agent('conversation:worker', name='anvil', client='codex')
        review = tasks.create('Needs review', project='shop', acceptance=['ok'], status='ready')['id']
        tasks.claim(review, actor=agent)
        tasks.checkpoint(review, 'worked', branch='task/rev-work', commit='b' * 40, actor=agent)
        tasks.move(review, 'review', actor=agent)
        # Work is gated; Review still lists the Task.
        self.assertEqual([s['id'] for s in loop.candidates('default')], [])
        self.assertIn(review, {s['id'] for s in loop.reviews('default')})
        # Deploy's candidate path is outside Work: a Done Task with a review-passed run stays eligible.
        from imprint.dispatch import deploy
        with patch.object(deploy, 'candidates', return_value=[{**tasks.get(done[0]), 'via': 'review'}]) as listed:
            self.assertTrue(listed('default'))

    def test_landing_rework_and_other_projects_still_run(self):
        # Three stay Done-and-unlanded (gate closed); a fourth was Done then
        # sent back to Ready (landing rework) and must still be takeable.
        waiting = [_finish_done(f'Done {n}') for n in range(3)]
        rework = _finish_done('Conflicted')
        tasks.move(rework, 'ready')
        _seed_unlanded(waiting)
        elsewhere = tasks.create('Other project', project='other', acceptance=['ok'], status='ready')['id']
        ids = {state['id'] for state in loop.candidates('default')}
        self.assertIn(rework, ids)
        self.assertIn(elsewhere, ids)
        self.assertNotIn(self.task, ids)

    def test_the_gate_lifts_when_the_count_drops_below_n(self):
        done = [_finish_done(f'Done {n}') for n in range(3)]
        _seed_unlanded(done)
        self.assertEqual(loop.candidates('default'), [])
        # One lands: count 2 < limit 3.
        by_id = _seed_unlanded(done[1:])
        by_id[done[0]] = landing._answer(landed=True, since=time.time())
        landing._cache['default']['by_id'] = by_id
        ids = {state['id'] for state in loop.candidates('default')}
        self.assertIn(self.task, ids)

    def test_answers_this_device_could_not_settle_never_pause_work(self):
        """'Unknown here' (no folder of the project and no paired device's
        answer, or a read out of time) says nothing about the work: it neither
        pauses Work nor lists the Task as waiting to land (T-99bj7)."""
        done = [_finish_done(f'Done {n}') for n in range(4)]
        by_id = _seed_unlanded(done)
        for task_id in done[:3]:
            by_id[task_id] = landing._answer(landed=False, reason=landing.UNKNOWN, since=time.time() - 100,
                                             unknown=True)
        by_id[done[3]] = landing._answer(landed=False, reason=landing.NOT_PUSHED, since=time.time() - 100)
        self.assertEqual(landing.unlanded_counts('default')['shop']['count'], 1)
        self.assertEqual(landing.paused('default'), [])
        self.assertIn(self.task, {state['id'] for state in loop.candidates('default')})
        self.assertEqual([row['task'] for row in landing.rows('default')], [done[3]])

    def test_zero_switches_the_gate_off(self):
        done = [_finish_done(f'Done {n}') for n in range(5)]
        _seed_unlanded(done)
        config_schema.set_value('dispatch.unlanded_limit', '0')
        ids = {state['id'] for state in loop.candidates('default')}
        self.assertIn(self.task, ids)
        self.assertEqual(landing.paused('default'), [])


class UnlandedNoticeTests(NeedsYouCase):
    def setUp(self):
        super().setUp()
        landing.reset()
        self.addCleanup(landing.reset)
        config_schema.set_value('dispatch.unlanded_limit', '2')

    def test_the_status_asks_git_nothing_about_done_tasks(self):
        """The strip's status serves the landing answers this device has and leaves
        the rest to the background refresh: no git per Done Task on the request (T-r2w21)."""
        status.set_roles('default', {'work', 'review'})
        for n in range(3):
            _finish_done(f'Done {n}')  # no answers yet: a read would compute them
        with patch.object(landing, '_compute_one') as computed, patch.object(landing, '_refresh_later') as later:
            found = status.status('default', projects=False)
        computed.assert_not_called()
        later.assert_called_with('default')
        self.assertEqual(found['paused'], [])  # what this device cannot tell yet pauses nothing

    def test_strip_status_and_needs_you_show_the_pause_and_lift(self):
        status.set_roles('default', {'work', 'review'})
        done = [_finish_done(f'Done {n}') for n in range(2)]
        _seed_unlanded(done)
        message = 'Work paused in shop: 2 reviewed Tasks wait to land'
        paused = status.status('default', projects=False)['paused']
        self.assertEqual([p['message'] for p in paused], [message])
        text = cli_tasks._dispatch_status_text(status.status('default', projects=False))
        self.assertIn(message, text)
        rows = [r for r in needs_you.rows()['rows'] if r['kind'] == 'dispatcher' and 'Work paused' in r['reason']]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['reason'], message)
        self.assertEqual(rows[0]['links'][0]['url'], '/agents/?needs=landing#needs-you')
        # One lands: the note goes.
        by_id = {
            done[0]: landing._answer(landed=True, since=time.time()),
            done[1]: landing._answer(landed=False, reason=landing.WAITING_MERGE, since=time.time() - 100),
        }
        landing._cache['default'] = {
            'at': time.time(), 'by_id': by_id, 'deploy_on': False,
        }
        self.assertEqual(status.status('default', projects=False)['paused'], [])
        self.assertEqual(
            [r for r in needs_you.rows()['rows'] if r['kind'] == 'dispatcher' and 'Work paused' in r['reason']],
            [],
        )
