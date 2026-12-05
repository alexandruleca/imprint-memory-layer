"""Work a Dispatched session creates is dispatched for one Generation (ADR 0259)."""

import os
import re
import unittest
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

from imprint import tasks, tasks_tool
from imprint.dispatch import guards, loop, status
from imprint.tasks.actors import SYSTEM

from test_dispatch_loop import LoopCase
from dashboard_client import dashboard_client


def dispatched_on(task, client='claude-code'):
    """A Dispatched session started for ``task``, as the Board records one:
    the Dispatcher's ``dispatch:<run>`` claim, taken over with its token by
    the client's own session."""
    run = tasks.agent(f'dispatch:{uuid.uuid4().hex[:12]}', client=client)
    token = tasks.claim(task, actor=run)['token']
    worker = tasks.agent(f'conversation:{uuid.uuid4().hex}', client=client)
    tasks.claim(task, actor=worker, token=token)
    return worker


def ready(title, actor, **fields):
    return tasks.create(title, project='shop', status='ready', acceptance=['ok'], actor=actor, **fields)['id']


class GenerationCase(LoopCase):
    def setUp(self):
        super().setUp()
        status.switch('default', True)

    def chain(self):
        """The person's Task, a Dispatched session's follow-up of it (Generation 1) and that
        follow-up's own session: (worker on the person's Task, follow-up, worker on the follow-up)."""
        first = dispatched_on(self.task)
        follow_up = ready('Follow-up', first)
        tasks.move(self.task, 'review', actor=first)
        return first, follow_up, dispatched_on(follow_up)

    def candidates(self):
        return [s['id'] for s in loop.candidates('default')]


class GenerationTests(GenerationCase):
    def test_the_persons_and_interactive_sessions_tasks_are_generation_0(self):
        interactive = tasks.agent('conversation:interactive', client='codex')
        planned = ready('Planned', interactive)
        self.assertEqual(tasks.generations('default'), {})
        self.assertEqual((tasks.generation(self.task), tasks.generation(planned)), (0, 0))
        self.assertEqual(set(self.candidates()), {self.task, planned})

    def test_a_follow_up_of_the_persons_task_is_generation_1_and_dispatched(self):
        _, follow_up, _ = self.chain()
        tasks.release(follow_up, actor=SYSTEM)  # its session ended: Ready again
        self.assertEqual(tasks.generation(follow_up), 1)
        self.assertEqual(tasks.generations('default'), {follow_up: 1})
        self.assertIn(follow_up, self.candidates())

    def test_a_follow_up_of_a_follow_up_is_generation_2_and_waits_for_the_person(self):
        _, follow_up, second = self.chain()
        later = ready('Found by the follow-up', second)
        self.assertEqual(tasks.generation(later), 2)
        self.assertTrue(guards.waits_for_person(later, tasks.generations('default')))
        self.assertNotIn(later, self.candidates())
        self.assertEqual(tasks.generation(follow_up), 1)  # its own Generation stays

    def test_generations_stop_at_2(self):
        _, _, second = self.chain()
        later = ready('Generation 2', second)
        third = dispatched_on(later)  # a session on it all the same, as a takeover could be
        beyond = ready('Beyond', third)
        self.assertEqual((tasks.generation(later), tasks.generation(beyond)), (2, 2))

    def test_moving_a_task_out_of_backlog_makes_it_a_follow_up(self):
        first, _, second = self.chain()
        for worker, generation in ((first, 1), (second, 2)):
            with self.subTest(generation=generation):
                idea = tasks.create(f'Idea {generation}', project='shop', acceptance=['ok'])['id']  # the person's
                tasks.move(idea, 'ready', actor=worker)
                self.assertEqual(tasks.generation(idea), generation)

    def test_a_claim_released_into_ready_or_review_feeds_work_like_a_move(self):
        _, _, second = self.chain()
        claimed = tasks.create('Claimed', project='shop', acceptance=['ok'])['id']
        tasks.claim(claimed, actor=second)
        tasks.release(claimed, actor=second)  # with criteria, a release puts it in Ready
        self.assertEqual((tasks.get(claimed)['status'], tasks.generation(claimed)), ('ready', 2))
        reviewed = tasks.create('Put in Review', project='shop', acceptance=['ok'])['id']
        tasks.move(reviewed, 'review', actor=second)
        self.assertEqual(tasks.generation(reviewed), 2)
        self.assertNotIn(reviewed, [s['id'] for s in loop.reviews('default')])

    def test_reopening_a_done_or_cancelled_task_feeds_work(self):
        _, _, second = self.chain()
        for ended in ('done', 'cancelled'):
            with self.subTest(ended=ended):
                old = ready(f'Was {ended}', tasks.USER)
                tasks.move(old, ended)
                tasks.move(old, 'ready', actor=second)
                self.assertEqual(tasks.generation(old), 2)

    def test_a_dispatched_session_never_lowers_a_generation(self):
        first, _, second = self.chain()
        later = tasks.create('Found by the follow-up', project='shop', acceptance=['ok'], actor=second)['id']
        tasks.move(later, 'ready', actor=first)  # a session on the person's work readies it
        self.assertEqual(tasks.generation(later), 2)

    def test_the_person_moving_or_editing_it_makes_it_generation_0(self):
        _, _, second = self.chain()
        changes = {
            'move': lambda task: tasks.move(task, 'ready'),
            'edit': lambda task: tasks.edit(task, priority='P1'),
            'append': lambda task: tasks.append(task, 'Worth doing.'),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                later = ready(f'Generation 2 for {name}', second)
                self.assertNotIn(later, self.candidates())
                change(later)
                self.assertEqual(tasks.generation(later), 0)
                self.assertIn(later, self.candidates())

    def test_the_persons_comment_or_tag_leaves_it_waiting(self):
        _, _, second = self.chain()
        later = ready('Generation 2', second)
        tasks.comment(later, 'Hm.')
        tasks.tag(later, add=['later'])
        self.assertEqual(tasks.generation(later), 2)

    def test_a_session_that_is_not_dispatched_readying_it_makes_it_generation_0(self):
        _, _, second = self.chain()
        later = tasks.create('Found by the follow-up', project='shop', acceptance=['ok'], actor=second)['id']
        self.assertEqual(tasks.generation(later), 2)
        tasks.move(later, 'ready', actor=tasks.agent('conversation:interactive', client='codex'))
        self.assertEqual(tasks.generation(later), 0)
        self.assertIn(later, self.candidates())

    def test_a_returned_review_keeps_the_generation_it_had(self):
        _, follow_up, second = self.chain()
        tasks.move(follow_up, 'review', actor=second)
        reviewer = dispatched_on(follow_up, client='codex')
        tasks.move(follow_up, 'ready', actor=reviewer)
        tasks.release(follow_up, actor=SYSTEM)
        self.assertEqual(tasks.generation(follow_up), 1)
        self.assertIn(follow_up, self.candidates())

    def test_a_generation_1_task_in_review_is_reviewed(self):
        _, follow_up, second = self.chain()
        tasks.move(follow_up, 'review', actor=second)
        self.assertIn(follow_up, [s['id'] for s in loop.reviews('default')])

    def test_switching_a_feature_on_is_the_persons(self):
        _, _, second = self.chain()
        grouping = tasks.create('Grouped by the follow-up', project='shop', kind='feature', actor=second)['id']
        self.assertEqual(tasks.generation(grouping), 2)
        tasks.dispatch_feature(grouping, True)
        self.assertEqual(tasks.generation(grouping), 0)

    def test_a_refinement_that_leaves_the_task_in_backlog_feeds_nothing(self):
        mine = tasks.create('Groom me', project='shop')['id']
        refiner = dispatched_on(mine)
        tasks.edit(mine, acceptance=['it works'], actor=refiner)
        tasks.release(mine, status='backlog', actor=SYSTEM)  # as the Dispatcher ends a refinement
        self.assertEqual(tasks.generation(mine), 0)


class CreatingTests(GenerationCase):
    def test_a_session_on_the_persons_task_creates_a_ready_follow_up(self):
        first = dispatched_on(self.task)
        reply = tasks_tool.create(title='Follow-up found', project='shop', status='Ready', acceptance=['ok'],
                                  actor=first, workspace='default')
        made = tasks.listing(text='Follow-up found')[0]
        self.assertEqual((made['status'], tasks.generation(made['id'])), ('ready', 1))
        self.assertIn('Generation 1', reply)
        self.assertNotIn('start in Backlog', reply)

    def test_a_session_on_a_follow_up_creates_in_backlog(self):
        _, _, second = self.chain()
        reply = tasks_tool.create(title='Found later', project='shop', status='Ready', acceptance=['ok'],
                                  actor=second, workspace='default')
        made = tasks.listing(text='Found later')[0]
        self.assertEqual((made['status'], tasks.generation(made['id'])), ('backlog', 2))
        self.assertIn('start in Backlog', reply)
        self.assertIn('Generation 2', reply)

    def test_a_dispatched_session_the_board_does_not_know_yet_creates_in_backlog(self):
        stranger = tasks.agent('conversation:unknown', client='claude-code')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': 'r1'}):
            reply = tasks_tool.create(title='Unclaimed', project='shop', status='Ready', acceptance=['ok'],
                                      actor=stranger, workspace='default')
        self.assertEqual(tasks.listing(text='Unclaimed')[0]['status'], 'backlog')
        self.assertIn('start in Backlog', reply)

    def test_a_follow_up_run_that_never_took_its_claim_over_readies_at_generation_2(self):
        """A Dispatched run's MCP server inherits IMPRINT_DISPATCH_RUN; Ready
        moves count as that run even before the client takes the claim over,
        while the event keeps the caller's session for authorization."""
        first = dispatched_on(self.task)
        follow_up = ready('Follow-up', first)
        tasks.move(self.task, 'review', actor=first)
        run_id = uuid.uuid4().hex[:12]
        tasks.claim(follow_up, actor=tasks.agent(f'dispatch:{run_id}', client='claude-code'))
        idea = tasks.create('Idea without takeover', project='shop', acceptance=['ok'])['id']
        stranger = tasks.agent('conversation:never-took-over', client='claude-code')
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': run_id}):
            tasks_tool.change('move', idea, status='Ready', actor=stranger, workspace='default')
        self.assertEqual(tasks.get(idea)['status'], 'ready')
        self.assertEqual(tasks.generation(idea), 2)
        self.assertTrue(guards.waits_for_person(idea, tasks.generations('default')))
        self.assertNotIn(idea, self.candidates())
        moved = next(e for e in tasks.history(idea) if e['kind'] == 'moved')
        self.assertEqual(moved['session'], stranger['session'])
        self.assertEqual(moved['data'].get('generation_session'), f'dispatch:{run_id}')

    def test_after_claim_takeover_the_client_can_still_move_to_review(self):
        """IMPRINT_DISPATCH_RUN must not rewrite the holder after takeover."""
        worker = dispatched_on(self.task)
        dispatch_session = next(e['session'] for e in tasks.history(self.task) if e['kind'] == 'claimed'
                                and (e['session'] or '').startswith('dispatch:'))
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': dispatch_session.removeprefix('dispatch:')}):
            tasks_tool.change('move', self.task, status='Review', actor=worker, workspace='default')
        self.assertEqual(tasks.get(self.task)['status'], 'review')
        moved = next(e for e in tasks.history(self.task) if e['kind'] == 'moved' and e['data'].get('status') == 'review')
        self.assertEqual(moved['session'], worker['session'])
        self.assertNotIn('generation_session', moved['data'])

    def test_imprint_dispatch_run_does_not_borrow_the_runs_claim_for_moves(self):
        """Before takeover, IMPRINT_DISPATCH_RUN must not authorize moves as the run."""
        worker = dispatched_on(self.task)
        dispatch_session = next(e['session'] for e in tasks.history(self.task) if e['kind'] == 'claimed'
                                and (e['session'] or '').startswith('dispatch:'))
        stranger = tasks.agent('conversation:not-the-holder', client='claude-code')
        holder = tasks.get(self.task)['holder']
        who = holder.get('name') or holder['session']
        with patch.dict(os.environ, {'IMPRINT_DISPATCH_RUN': dispatch_session.removeprefix('dispatch:')}):
            with self.assertRaisesRegex(PermissionError, rf'held by {re.escape(who)}'):
                tasks_tool.change('move', self.task, status='Review', actor=stranger, workspace='default')
        self.assertEqual(tasks.get(self.task)['holder']['session'], worker['session'])

    def test_non_string_generation_session_in_synced_data_is_ignored(self):
        """Board sync can carry arbitrary event data; only a nonempty string counts."""
        import json
        from imprint.tasks import store as task_store
        idea = tasks.create('Idea with bad override', project='shop', acceptance=['ok'])['id']
        agent = tasks.agent('conversation:interactive', client='claude-code')
        tasks.move(idea, 'ready', actor=agent)
        with task_store._writing('default') as conn:
            row = conn.execute("SELECT id, data FROM events WHERE kind='moved' ORDER BY hlc DESC LIMIT 1").fetchone()
            data = json.loads(row['data'])
            data['generation_session'] = ['not', 'a', 'string']
            conn.execute('UPDATE events SET data=? WHERE id=?', (json.dumps(data), row['id']))
        self.assertEqual(tasks.generation(idea), 0)
        self.assertFalse(guards.waits_for_person(idea, tasks.generations('default')))

    def test_an_interactive_agents_new_task_can_be_ready(self):
        agent = tasks.agent('conversation:interactive', client='claude-code')
        tasks_tool.create(title='Planned', project='shop', status='Ready', acceptance=['ok'], actor=agent,
                          workspace='default')
        self.assertEqual(tasks.listing(text='Planned')[0]['status'], 'ready')


class ShownTests(GenerationCase):
    def test_the_tasks_view_shows_its_generation_when_it_is_not_0(self):
        _, follow_up, second = self.chain()
        later = ready('Found later', second)
        self.assertNotIn('Generation', tasks_tool.read('get', task=self.task, workspace='default'))
        self.assertIn('Generation 1: a follow-up', tasks_tool.read('get', task=follow_up, workspace='default'))
        self.assertIn('Generation 2: a Dispatched session working on a follow-up made or moved it',
                      tasks_tool.read('get', task=later, workspace='default'))

    def test_the_dashboards_task_details_carry_its_generation(self):
        from imprint.api import app
        api = dashboard_client(app)
        _, follow_up, second = self.chain()
        later = ready('Found later', second)
        self.assertEqual(api.get(f'/api/tasks/{self.task}').json()['task']['generation'], 0)
        self.assertEqual(api.get(f'/api/tasks/{follow_up}').json()['task']['generation'], 1)
        self.assertEqual(api.get(f'/api/tasks/{later}').json()['task']['generation'], 2)
        moved = api.post(f'/api/tasks/{later}/move', json={'status': 'ready'}).json()['task']
        self.assertEqual(moved['generation'], 0)  # the person moved it


if __name__ == '__main__':
    unittest.main()
