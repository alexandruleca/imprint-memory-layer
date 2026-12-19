"""The Shepherd role: merges reviewed work, never into main (ADR 0270), and
hands back Tasks the review-round limit stopped unless they need the person
(ADR 0271)."""

import json
import os
import time
from unittest.mock import patch

from imprint import landing, needs_you, tasks
from imprint.dispatch import deploy, dispatched, guards, loop, prs, status, store
from imprint.tasks.actors import SYSTEM

from test_dispatch_deploy import DeployCase, _out
from test_dispatch_loop import LoopCase
from test_dispatch_run import _git

PR = {'number': 7, 'url': 'https://github.com/alex/shop/pull/7', 'state': 'OPEN', 'isDraft': False,
      'reviewDecision': 'APPROVED', 'baseRefName': 'dev', 'statusCheckRollup': [{'conclusion': 'SUCCESS'}]}


class RoleTests(LoopCase):
    def test_land_is_a_fourth_role_off_by_default(self):
        self.assertEqual(store.ROLES, ('refine', 'work', 'review', 'land', 'mend'))
        self.assertEqual(store.roles('default'), set())
        status.set_roles('default', {'land', 'review'}, legacy={'shepherd'})
        self.assertEqual(store.roles('default'), {'land', 'review'})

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
        status.set_roles('default', {'land', 'review'}, legacy={'shepherd'})

    def worked(self) -> dict:
        with patch.dict(os.environ, {'FAKE_MODE': 'commit'}):
            self.assertEqual(dispatched.run(self.task)['outcome'], 'review')
        return tasks.handoff(self.task)

    def test_a_passed_review_needs_a_pr_in_pr_only_mode(self):
        work = self.passed()
        self.assertIsNone(self.dispatcher.land())
        self.assertFalse(self.in_remote_dev(work['commit']))

    def test_an_approved_pull_request_is_merged_and_its_task_moves_to_done(self):
        work = self.worked()
        with patch.object(prs, 'pull_request', return_value={**PR, 'headRefName': work['branch'],
                                                               'headRefOid': work['commit']}):
            self.assertEqual([s['via'] for s in deploy.candidates('default', pull_requests=True)], ['pr'])
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(_out('--git-dir', str(self.bare), 'merge-base', '--is-ancestor', work['commit'], 'dev'), '')
        with patch.object(prs, 'pull_request', return_value=PR):
            self.assertEqual(deploy.candidates('default', pull_requests=True), [])  # deployed: not again

    def test_an_approved_pr_must_match_the_recorded_base_and_work(self):
        work = self.worked()
        exact = {**PR, 'headRefName': work['branch'], 'headRefOid': work['commit']}
        for answer in ({**exact, 'baseRefName': 'main'}, {**exact, 'headRefOid': self.remote('dev')}):
            with patch.object(prs, 'pull_request', return_value=answer):
                self.assertIsNone(self.dispatcher.land())
        self.assertEqual(tasks.get(self.task)['status'], 'review')
        self.assertFalse(self.in_remote_dev(work['commit']))

    def test_approval_is_rechecked_before_merging(self):
        work = self.worked()
        exact = {**PR, 'headRefName': work['branch'], 'headRefOid': work['commit']}
        def approval(url, head, *, refresh=False, optional=True):
            return {**exact, 'reviewDecision': 'CHANGES_REQUESTED'} if refresh else exact

        with patch.object(prs, 'pull_request', side_effect=approval) as asked:
            self.assertIsNone(self.dispatcher.land())
        self.assertTrue(any(call.kwargs.get('refresh') for call in asked.call_args_list))
        self.assertFalse(self.in_remote_dev(work['commit']))

    def test_an_approved_pull_request_waits_for_its_blockers_to_land(self):
        work = self.worked()
        blocker = tasks.create('Prerequisite', project='shop', status='ready', acceptance=['ok'])['id']
        tasks.link(self.task, add_blockers=[blocker], actor=tasks.USER)
        with patch.object(prs, 'pull_request', return_value={**PR, 'headRefName': work['branch'],
                                                               'headRefOid': work['commit']}) as asked:
            self.assertEqual(deploy.candidates('default', pull_requests=True), [])
            self.assertIsNone(self.dispatcher.land())
            asked.assert_not_called()  # a Task that waits asks GitHub nothing
            [waiting] = deploy.lined_up('default', pull_requests=True)[1]
            self.assertEqual((waiting['id'], waiting['via']), (self.task, 'pr'))
            self.assertEqual(waiting['waits'], f'waits for {blocker} to land')
            self.assertEqual(tasks.get(self.task)['status'], 'review')
            tasks.move(blocker, 'done', actor=tasks.USER)  # no commit of its own here: landed
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')
        self.assertEqual(tasks.get(self.task)['status'], 'done')
        self.assertEqual(_out('--git-dir', str(self.bare), 'merge-base', '--is-ancestor', work['commit'], 'dev'), '')

    def test_a_settled_answer_of_no_pull_request_skips_the_landing_checks_until_the_task_changes(self):
        self.worked()  # in Review, never deployed: a pull-request candidate on every pass
        unapproved = {**PR, 'reviewDecision': 'REVIEW_REQUIRED'}
        with patch.object(deploy, 'unlanded', wraps=deploy.unlanded) as checked:
            with patch.object(prs, 'pull_request', return_value=unapproved) as asked:
                for _ in range(2):  # an open pull request is never settled: checked and asked every pass
                    self.assertEqual(deploy.candidates('default', pull_requests=True), [])
                self.assertEqual((checked.call_count, asked.call_count), (2, 2))
            for settled in (None, {**PR, 'state': 'MERGED'}, {**PR, 'state': 'CLOSED'}):
                with self.subTest(answer=settled), patch.object(prs, 'pull_request', return_value=settled) as asked:
                    tasks.comment(self.task, 'Look again', actor=tasks.USER)  # the Task changed: ask once more
                    checked.reset_mock()
                    self.assertEqual(deploy.candidates('default', pull_requests=True), [])
                    self.assertEqual((checked.call_count, asked.call_count), (1, 1))
                    self.assertEqual(deploy.candidates('default', pull_requests=True), [])
                    self.assertEqual((checked.call_count, asked.call_count), (1, 1))  # nothing checked again

    def assert_block_holds_approved_pr(self, work, via):
        approved = {**PR, 'headRefName': work['branch'], 'headRefOid': work['commit']}
        with patch.object(prs, 'pull_request', return_value=approved) as asked:
            [candidate] = deploy.candidates('default', pull_requests=True)
            for reason, kwargs in (
                ('Hold the release', {}),
                ('Is the release ready?', {'options': ['Yes', 'No'], 'recommendation': 'Yes', 'category': 'decision'}),
            ):
                with self.subTest(reason=reason):
                    tasks.block(self.task, reason, actor=tasks.USER, **kwargs)
                    events = tasks.history(self.task)
                    asked.reset_mock()
                    self.assertEqual(deploy.candidates('default', pull_requests=True), [])
                    [waiting] = deploy.lined_up('default', pull_requests=True)[1]
                    self.assertEqual((waiting['id'], waiting['via'], waiting['waits']),
                                     (self.task, via, f'blocked: {reason}'))
                    self.assertIsNone(self.dispatcher.land())
                    self.assertIsNone(deploy.deploy(candidate, 'default', pr_only=True))
                    asked.assert_not_called()
                    self.assertFalse(self.in_remote_dev(work['commit']))
                    self.assertEqual(tasks.history(self.task), events)
                    self.assertFalse(any(run['role'] == 'land' for run in store.runs_of(self.task)))
                    tasks.unblock(self.task, actor=tasks.USER)
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')

    def test_plain_blocks_and_questions_hold_an_approved_pr_for_a_done_task(self):
        self.assert_block_holds_approved_pr(self.passed(), 'review')

    def test_plain_blocks_and_questions_hold_an_approved_pr_for_a_review_task(self):
        self.assert_block_holds_approved_pr(self.worked(), 'pr')

    def test_a_question_opened_while_refreshing_approval_holds_the_merge(self):
        work = self.worked()
        approved = {**PR, 'headRefName': work['branch'], 'headRefOid': work['commit']}

        def approval(url, head, *, refresh=False, optional=True):
            if refresh:
                tasks.block(self.task, 'Is the release ready?', options=['Yes', 'No'],
                            recommendation='Yes', category='decision', actor=tasks.USER)
            return approved

        with patch.object(prs, 'pull_request', side_effect=approval):
            self.assertIsNone(self.dispatcher.land())
        self.assertTrue(tasks.get(self.task)['blocked'])
        self.assertEqual(tasks.get(self.task)['status'], 'review')
        self.assertFalse(self.in_remote_dev(work['commit']))
        self.assertFalse(any(run['role'] == 'land' for run in store.runs_of(self.task)))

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
            self.assertIsNone(self.dispatcher.land())
        self.assertEqual(self.notes('deployed'), [])
        with patch('imprint.agents_live.answer_report', return_value={'agents': []}):
            # Done Tasks wait under Waiting to land (ADR 0288), fed by the refusal note.
            [row] = [r for r in needs_you.rows()['rows'] if r['kind'] == 'landing']
        self.assertEqual(row['task'], self.task)
        self.assertIn('only approved pull requests into non-default branches', row['reason'])
        self.assertEqual(row['links'], [{'label': 'Pull request', 'url': PR['url']}])
        # A dismissal holds: the refusal is noted once.
        needs_you.dismiss(row['id'])
        with base_main, listed, patch.object(prs, 'pull_request', return_value=PR):
            self.dispatcher.land()
        with patch('imprint.agents_live.answer_report', return_value={'agents': []}):
            self.assertEqual([r for r in needs_you.rows()['rows'] if r['kind'] == 'landing'], [])

    def test_with_deploy_on_too_its_own_list_still_lets_it_reach_main(self):
        self.passed()
        status.set_roles('default', {'land', 'review'}, legacy={'deploy', 'shepherd'})
        _git(self.repo, 'branch', '-q', '--track', 'main', 'origin/main')
        with patch.object(guards, 'recorded_base', return_value='main'), \
                patch.dict(os.environ, {'IMPRINT_DISPATCH_DEPLOY_BRANCHES': 'main'}):
            self.assertEqual(self.dispatcher.land()['outcome'], 'deployed')  # Deploy's Task, Deploy's list


class PassedNoteTests(DeployCase):
    def test_a_passed_review_waits_to_be_merged_when_no_device_merges(self):
        status.set_roles('default', {'review'})
        self.passed()
        with patch('imprint.agents_live.answer_report', return_value={'agents': []}):
            # Done, not landed: Waiting to land (ADR 0288). No Deploy → waiting for your merge. The answers
            # are computed first, as the background refresh does: a read's one-second git budget can run
            # out on a slow runner, and an answer it could not settle lists nothing (ADR 0302, T-99bj7).
            landing.refresh('default', force=True)
            [row] = [r for r in needs_you.rows()['rows'] if r['kind'] == 'landing']
            self.assertIn('waiting for your merge', row['reason'])
            status.set_roles('default', {'review', 'land'})  # Deploy will take it: reason becomes waiting for Land
            landing.refresh('default', force=True)
            [waiting] = [r for r in needs_you.rows()['rows'] if r['kind'] == 'landing']
            self.assertIn('waiting for Land', waiting['reason'])


class HandBackTests(LoopCase):
    def setUp(self):
        super().setUp()
        status.set_roles('default', {'land', 'review'}, legacy={'shepherd'})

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
        self.assertEqual((offered['id'], offered['role']), (self.task, 'review'))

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
        run = dispatched.run(self.task, role='review', handback=True)
        self.assertEqual(run['outcome'], 'handed-back', run)
        state = tasks.get(self.task)
        self.assertEqual((state['status'], state['assignees'], state['holder']), ('ready', [], None))
        history = tasks.history(self.task)
        self.assertGreater(guards.handed_back_at(history), before)
        self.assertTrue(any('marked it ready for pickup' in e['data'].get('text', '') for e in history
                            if e['kind'] == 'comment'))
        self.assertEqual(loop.handbacks('default'), [])

    def test_dispatch_starts_a_review_handback_only_when_enabled(self):
        self.stopped_by_rounds()
        status.set_roles('default', {'review', 'land'}, legacy={'deploy'})
        self.assertIsNone(self.dispatcher.dispatch())
        status.set_roles('default', {'review', 'land'}, legacy={'shepherd'})
        run = self.dispatcher.dispatch()
        self.assertEqual((run['role'], run['handback'], run['task']), ('review', True, self.task))
        self.settle()
        self.assertEqual(store.get(run['id'])['outcome'], 'handed-back')

    def test_needs_you_keeps_it_with_the_person_and_says_what(self):
        self.stopped_by_rounds()
        with patch.dict(os.environ, {'FAKE_SHEPHERD': 'needs you - choose the 2026 or the 2027 tax table'}):
            run = dispatched.run(self.task, role='review', handback=True)
        self.assertEqual(run['outcome'], 'kept', run)
        state = tasks.get(self.task)
        self.assertEqual((state['status'], state['assignees']), ('ready', ['user']))
        [said] = [c for c in tasks.user_inbox(mark=False) if 'needs you' in c['text']]
        self.assertIn('choose the 2026 or the 2027 tax table', said['text'])
        self.assertEqual(loop.handbacks('default'), [])  # judged since the hand-off

    def test_no_verdict_changes_nothing(self):
        self.stopped_by_rounds()
        with patch.dict(os.environ, {'FAKE_SHEPHERD': ''}):
            run = dispatched.run(self.task, role='review', handback=True)
        self.assertEqual(run['outcome'], 'failed')
        self.assertEqual(tasks.get(self.task)['assignees'], ['user'])

    def test_after_two_hand_backs_it_stays_with_the_person(self):
        for _ in range(guards.SHEPHERD_HANDBACKS):
            self.stopped_by_rounds()
            self.assertEqual(dispatched.run(self.task, role='review', handback=True)['outcome'], 'handed-back')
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
            run = dispatched.run(self.task, role='review', handback=True)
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
        # Cursor's result joins assistant texts with no separator, so the verdict
        # line can stick to earlier narration and no longer match ^SHEPHERD:.
        self.assertIsNone(dispatched.shepherd_verdict(
            'I read the history.SHEPHERD: hand back — the fixes landed'))

    def test_a_cursor_shepherds_verdict_is_read_from_its_final_message_not_the_joined_result(self):
        """Cursor stream-json: narration, then a final assistant whose last (only)
        line is SHEPHERD:, then a result that joins them with no separator.
        _shepherd_ended must use the final assistant message (client=cursor)."""
        self.stopped_by_rounds()
        narration = 'I read the history.'
        final = 'SHEPHERD: hand back — the fixes landed'
        glued = narration + final  # no separator: hides ^SHEPHERD: in the result
        path = store.log_path('cursor-shepherd-verdict')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(json.dumps(event) for event in [
            {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': narration}]}},
            {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': final}]}},
            {'type': 'result', 'subtype': 'success', 'result': glued},
        ]), encoding='utf-8')
        # The joined result hides the verdict; the final assistant message does not.
        self.assertIsNone(dispatched.shepherd_verdict(dispatched.log_tail(path)))
        self.assertEqual(
            dispatched.shepherd_verdict(dispatched.log_tail(path, client='cursor')),
            ('hand back', 'the fixes landed'))
        run = {'id': 'cursor-shepherd-verdict', 'task': self.task, 'workspace': 'default',
               'client': 'cursor', 'role': 'review', 'handback': True}
        outcome, detail = dispatched._shepherd_ended(run, tasks.get(self.task), 'Cursor CLI')
        self.assertEqual((outcome, detail), ('handed-back', 'handed the Task back to agents'))
        state = tasks.get(self.task)
        self.assertEqual((state['status'], state['assignees'], state['holder']),
                         ('ready', [], None))
