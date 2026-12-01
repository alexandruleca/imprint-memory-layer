"""The Shepherd role: merges reviewed work, never into main (ADR 0270), and
hands back Tasks the review-round limit stopped unless they need the person
(ADR 0271)."""

import os
import time
from unittest.mock import patch

from imprint import needs_you, tasks
from imprint.dispatch import deploy, dispatched, guards, loop, prs, status, store
from imprint.tasks.actors import SYSTEM

from test_dispatch_deploy import DeployCase, _out
from test_dispatch_loop import LoopCase
from test_dispatch_run import _git

PR = {'number': 7, 'url': 'https://github.com/alex/shop/pull/7', 'state': 'OPEN', 'isDraft': False,
      'reviewDecision': 'APPROVED', 'baseRefName': 'dev', 'statusCheckRollup': [{'conclusion': 'SUCCESS'}]}


class RoleTests(LoopCase):
    def test_shepherd_is_a_fifth_role_off_by_default(self):
        self.assertEqual(store.ROLES[-1], 'shepherd')
        self.assertEqual(store.roles('default'), set())
        status.set_roles('default', {'shepherd'})
        self.assertEqual(store.roles('default'), {'shepherd'})

    def test_an_approved_pull_request_is_open_not_a_draft_approved_and_failing_nothing(self):
        self.assertTrue(prs.approved(PR))
        self.assertFalse(prs.approved({**PR, 'isDraft': True}))
        self.assertFalse(prs.approved({**PR, 'reviewDecision': 'CHANGES_REQUESTED'}))
        self.assertFalse(prs.approved({**PR, 'state': 'MERGED'}))
        self.assertFalse(prs.approved({**PR, 'statusCheckRollup': [{'conclusion': 'FAILURE'}]}))
        self.assertTrue(prs.approved({**PR, 'statusCheckRollup': [{'state': 'PENDING'}]}))
        self.assertFalse(prs.approved(None))

    def test_only_github_remotes_have_pull_requests_and_compare_pages(self):
        self.assertEqual(prs.github_repo('git@github.com:alex/shop.git'), 'alex/shop')
        self.assertIsNone(prs.github_repo('/srv/git/shop.git'))
        self.assertEqual(prs.compare_url('https://github.com/alex/shop', 'main', 'task/x-y'),
                         'https://github.com/alex/shop/compare/main...task/x-y')
        self.assertIsNone(prs.pull_request('/srv/git/shop.git', 'task/x-y'))


class MergeTests(DeployCase):
    def setUp(self):
        super().setUp()
        prs.reset()
        self.addCleanup(prs.reset)
        status.set_roles('default', {'shepherd'})

    def worked(self) -> dict:
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            self.assertEqual(dispatched.run(self.task)['outcome'], 'review')
        return tasks.handoff(self.task)

    def test_a_passed_review_is_merged_into_dev(self):
        work = self.passed()
        run = self.dispatcher.deploy()
        self.assertEqual(run['outcome'], 'deployed')
        self.assertEqual(_out('--git-dir', str(self.bare), 'merge-base', '--is-ancestor', work['commit'], 'dev'), '')

    def test_an_approved_pull_request_is_merged_and_its_task_moves_to_done(self):
        work = self.worked()
        with patch.object(prs, 'pull_request', return_value=PR):
            self.assertEqual([s['via'] for s in deploy.candidates('default', pull_requests=True)], ['pr'])
            self.assertEqual(self.dispatcher.deploy()['outcome'], 'deployed')
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(_out('--git-dir', str(self.bare), 'merge-base', '--is-ancestor', work['commit'], 'dev'), '')
        with patch.object(prs, 'pull_request', return_value=PR):
            self.assertEqual(deploy.candidates('default', pull_requests=True), [])  # deployed: not again

    def test_an_approved_pull_request_waits_for_its_blockers_to_land(self):
        work = self.worked()
        blocker = tasks.create('Prerequisite', project='shop', status='ready', acceptance=['ok'])['id']
        tasks.link(self.task, add_blockers=[blocker], actor=tasks.USER)
        with patch.object(prs, 'pull_request', return_value=PR) as asked:
            self.assertEqual(deploy.candidates('default', pull_requests=True), [])
            self.assertIsNone(self.dispatcher.deploy())
            asked.assert_not_called()  # a Task that waits asks GitHub nothing
            [waiting] = deploy.lined_up('default', pull_requests=True)[1]
            self.assertEqual((waiting['id'], waiting['via']), (self.task, 'pr'))
            self.assertEqual(waiting['waits'], f'waits for {blocker} to land')
            self.assertEqual(tasks.get(self.task)['status'], 'review')
            tasks.move(blocker, 'done', actor=tasks.USER)  # no commit of its own here: landed
            self.assertEqual(self.dispatcher.deploy()['outcome'], 'deployed')
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(_out('--git-dir', str(self.bare), 'merge-base', '--is-ancestor', work['commit'], 'dev'), '')

    def test_an_unapproved_or_draft_pull_request_is_not_merged(self):
        self.worked()
        for pr in ({**PR, 'reviewDecision': 'REVIEW_REQUIRED'}, {**PR, 'isDraft': True}, None):
            with patch.object(prs, 'pull_request', return_value=pr):
                self.assertEqual(deploy.candidates('default', pull_requests=True), [])
        self.assertEqual(deploy.candidates('default'), [])  # Deploy alone never looks at pull requests

    def test_main_is_never_merged_even_when_listed_and_waits_for_the_person_with_a_link(self):
        self.passed()
        base_main = patch.object(guards, 'recorded_base', return_value='main')
        listed = patch.dict(os.environ, {'IMPRINT_DISPATCH_DEPLOY_BRANCHES': 'main'})
        _git(self.repo, 'branch', '-q', '--track', 'main', 'origin/main')
        with base_main, listed, patch.object(prs, 'pull_request', return_value=PR):
            self.assertIsNone(self.dispatcher.deploy())
        self.assertEqual(self.notes('deployed'), [])
        with patch('imprint.agents_live.live', return_value={'agents': []}):
            # Done Tasks wait under Waiting to land (ADR 0287), fed by the refusal note.
            [row] = [r for r in needs_you.rows()['rows'] if r['kind'] == 'landing']
        self.assertEqual(row['task'], self.task)
        self.assertIn('The Shepherd never merges into it', row['reason'])
        self.assertEqual(row['links'], [{'label': 'Pull request', 'url': PR['url']}])
        # A dismissal holds: the refusal is noted once.
        needs_you.dismiss(row['id'])
        with base_main, listed, patch.object(prs, 'pull_request', return_value=PR):
            self.dispatcher.deploy()
        with patch('imprint.agents_live.live', return_value={'agents': []}):
            self.assertEqual([r for r in needs_you.rows()['rows'] if r['kind'] == 'landing'], [])

    def test_with_deploy_on_too_its_own_list_still_lets_it_reach_main(self):
        self.passed()
        status.set_roles('default', {'shepherd', 'deploy'})
        _git(self.repo, 'branch', '-q', '--track', 'main', 'origin/main')
        with patch.object(guards, 'recorded_base', return_value='main'), \
                patch.dict(os.environ, {'IMPRINT_DISPATCH_DEPLOY_BRANCHES': 'main'}):
            self.assertEqual(self.dispatcher.deploy()['outcome'], 'deployed')  # Deploy's Task, Deploy's list


class PassedNoteTests(DeployCase):
    def test_a_passed_review_waits_to_be_merged_when_no_device_merges(self):
        status.set_roles('default', {'review'})
        self.passed()
        with patch('imprint.agents_live.live', return_value={'agents': []}):
            # Done, not landed: Waiting to land (ADR 0287). No Deploy → waiting for your merge.
            [row] = [r for r in needs_you.rows()['rows'] if r['kind'] == 'landing']
            self.assertIn('waiting for your merge', row['reason'])
            status.set_roles('default', {'review', 'deploy'})  # Deploy will take it: reason becomes waiting for Deploy
            [waiting] = [r for r in needs_you.rows()['rows'] if r['kind'] == 'landing']
            self.assertIn('waiting for Deploy', waiting['reason'])


class HandBackTests(LoopCase):
    def setUp(self):
        super().setUp()
        status.set_roles('default', {'shepherd'})

    def stopped_by_rounds(self, task=None):
        """As after_review leaves a Task: Ready, assigned to the person, with its note."""
        task = task or self.task
        tasks.assign(task, add=['user'], actor=SYSTEM)
        tasks.comment(task, 'Dispatched reviews sent this Task back 4 times, so the Dispatcher leaves it to you.',
                      to=['user'], actor=SYSTEM)

    def test_only_a_ready_task_the_review_round_limit_stopped_is_offered(self):
        self.assertEqual(loop.handbacks('default'), [])
        tasks.assign(self.task, add=['user'], actor=SYSTEM)  # assigned for another reason
        self.assertEqual(loop.handbacks('default'), [])
        tasks.comment(self.task, 'Dispatched reviews sent this Task back 4 times, so the Dispatcher leaves it to you.',
                      to=['user'], actor=SYSTEM)
        [offered] = loop.handbacks('default')
        self.assertEqual((offered['id'], offered['role']), (self.task, 'shepherd'))

    def test_the_shepherds_claim_on_the_persons_task_is_allowed_and_no_other(self):
        self.stopped_by_rounds()
        agent = tasks.agent('conversation:other', client='codex')
        with self.assertRaises(PermissionError):
            tasks.claim(self.task, actor=agent)
        claimed = tasks.claim(self.task, actor=agent, for_person=True)
        self.assertEqual(claimed['task']['status'], 'in_progress')
        again = tasks.agent('conversation:later', client='codex')
        self.assertTrue(tasks.claim(self.task, actor=again, token=claimed['token'])['task']['holder'])  # its token

    def test_hand_back_marks_it_ready_for_pickup_as_imprint_and_the_counts_restart(self):
        self.stopped_by_rounds()
        before = time.time()
        run = dispatched.run(self.task, role='shepherd')
        self.assertEqual(run['outcome'], 'handed-back', run)
        state = tasks.get(self.task)
        self.assertEqual((state['status'], state['assignees'], state['holder']), ('ready', [], None))
        history = tasks.history(self.task)
        self.assertGreater(guards.handed_back_at(history), before)
        self.assertTrue(any('marked it ready for pickup' in e['data'].get('text', '') for e in history
                            if e['kind'] == 'comment'))
        self.assertEqual(loop.handbacks('default'), [])

    def test_needs_you_keeps_it_with_the_person_and_says_what(self):
        self.stopped_by_rounds()
        with patch.dict(os.environ, {'FAKE_SHEPHERD': 'needs you - choose the 2026 or the 2027 tax table'}):
            run = dispatched.run(self.task, role='shepherd')
        self.assertEqual(run['outcome'], 'kept', run)
        state = tasks.get(self.task)
        self.assertEqual((state['status'], state['assignees']), ('ready', ['user']))
        [said] = [c for c in tasks.user_inbox(mark=False) if 'needs you' in c['text']]
        self.assertIn('choose the 2026 or the 2027 tax table', said['text'])
        self.assertEqual(loop.handbacks('default'), [])  # judged since the hand-off

    def test_no_verdict_changes_nothing(self):
        self.stopped_by_rounds()
        with patch.dict(os.environ, {'FAKE_SHEPHERD': ''}):
            run = dispatched.run(self.task, role='shepherd')
        self.assertEqual(run['outcome'], 'failed')
        self.assertEqual(tasks.get(self.task)['assignees'], ['user'])

    def test_after_two_hand_backs_it_stays_with_the_person(self):
        for _ in range(guards.SHEPHERD_HANDBACKS):
            self.stopped_by_rounds()
            self.assertEqual(dispatched.run(self.task, role='shepherd')['outcome'], 'handed-back')
            time.sleep(0.01)
        self.stopped_by_rounds()
        self.assertEqual(loop.handbacks('default'), [])

    def ask(self):
        tasks.block(self.task, 'Which account may deploy?', options=['staging', 'production'], recommendation=1,
                    category='access', actor=tasks.agent('conversation:worker', client='codex'))

    def test_a_task_asking_the_person_a_question_is_not_offered(self):
        self.stopped_by_rounds()
        self.ask()
        self.assertEqual(loop.handbacks('default'), [])

    def test_a_question_asked_during_the_review_stays_for_the_person_to_answer(self):
        self.stopped_by_rounds()
        with patch.object(guards, 'awaits_shepherd', return_value=True):  # asked after the run was chosen
            self.ask()
            run = dispatched.run(self.task, role='shepherd')
        self.assertEqual(run['outcome'], 'kept', run)
        state = tasks.get(self.task)
        self.assertEqual(state['assignees'], ['user'])
        asked = tasks.pending_question(state)
        self.assertEqual(asked['text'], 'Which account may deploy?')
        [said] = [c for c in tasks.user_inbox(mark=False) if 'could not be handed back' in c['text']]
        self.assertIn("waits for the person's answer to a Question", said['text'])

    def test_the_verdict_is_read_from_the_last_line(self):
        self.assertEqual(dispatched.shepherd_verdict('Read it.\n\nSHEPHERD: hand back — fixed'), ('hand back', 'fixed'))
        self.assertEqual(dispatched.shepherd_verdict('**SHEPHERD: Needs you: pick one**'), ('needs you', 'pick one**'))
        self.assertIsNone(dispatched.shepherd_verdict('I think it is fine.'))
