"""Stale takeovers by the Dispatcher (ADR 0220, ADR 0223, Dispatcher 8), and
the quiet holder whose work exists only on this device (ADR 0316)."""

import json
import subprocess
import sys
import time
from unittest.mock import patch

from imprint import needs_you, tasks
from imprint.dispatch import guards, loop
from imprint.dispatch import status, store

from test_dispatch_loop import LoopCase
from test_dispatch_run import _git


def _gone_pid() -> int:
    done = subprocess.Popen([sys.executable, '-c', 'pass'])
    done.wait()
    return done.pid


class TakeoverCase(LoopCase):
    def stale(self, title='Half done', *, branch=None, commit=None, priority='P3'):
        """A Task an interactive agent claimed and left: its process is gone, so it is Stale at once."""
        task = tasks.create(title, project='shop', status='ready', acceptance=['finished'], priority=priority)['id']
        agent = tasks.agent('conversation:gone', name='wanderer', client='codex')
        tasks.claim(task, actor=agent)
        if branch or commit:
            tasks.checkpoint(task, 'Wrote the first half', branch=branch, commit=commit, next_step='Write the second half',
                             files=['half.txt'], actor=agent)
        tasks.renew('conversation:gone', pid=_gone_pid())  # its process ends: Stale at once
        self.assertTrue(tasks.get(task)['stale'])
        return task


class OrderTests(TakeoverCase):
    def test_a_stale_task_goes_before_any_ready_one_whatever_their_priority(self):
        stale = self.stale(priority='P3')
        status.switch('default', True)

        run = self.dispatcher.dispatch()
        self.assertEqual(run['task'], stale)
        self.settle()
        self.assertEqual(tasks.get(stale)['status'], 'review')


class BranchTests(TakeoverCase):
    def test_the_takeover_continues_on_the_tasks_own_branch_at_its_last_commit(self):
        task_id = tasks.create('placeholder', project='shop')['id']  # learn the next id's shape only
        tasks.move(task_id, 'cancelled')
        _git(self.repo, 'checkout', '-q', '-b', 'task/work-elsewhere')
        (self.repo / 'half.txt').write_text('first half\n')
        _git(self.repo, 'add', 'half.txt')
        _git(self.repo, 'commit', '-q', '-m', 'first half')
        commit = self.base_commit()
        _git(self.repo, 'checkout', '-q', 'dev')
        stale = self.stale()
        branch = f'task/{stale[2:].lower()}-half-done'
        _git(self.repo, 'branch', '-m', 'task/work-elsewhere', branch)
        agent = tasks.agent('conversation:gone2', client='codex')
        tasks.claim(stale, actor=agent)
        tasks.checkpoint(stale, 'Wrote the first half', branch=branch, commit=commit, actor=agent)
        tasks.renew('conversation:gone2', pid=_gone_pid())
        status.switch('default', True)

        run = self.dispatcher.dispatch()
        self.settle()

        self.assertEqual(run['branch'], branch)
        log = subprocess.run(['git', '-C', run['worktree'], 'log', '--format=%s', '-2'], capture_output=True,
                             text=True).stdout.split('\n')
        self.assertIn('first half', log)

    def test_the_prompt_carries_the_handoff(self):
        stale = self.stale(branch='dev', commit=self.base_commit())
        status.switch('default', True)
        self.dispatcher.dispatch()
        self.settle()

        prompt = json.loads(self.record.read_text())['prompt']
        self.assertIn('Earlier work on this Task (its Handoff)', prompt)
        self.assertIn('Last checkpoint: Wrote the first half', prompt)
        self.assertIn('Its next step: Write the second half', prompt)
        self.assertIn('Previous holder: wanderer (codex)', prompt)
        self.assertIn(stale, prompt)

    def test_work_after_a_branchless_checkpoint_starts_from_the_earlier_commit(self):
        # T-ne4vx: a read-only (or equivalent) checkpoint with no branch/commit
        # must not make Work seed a fresh branch from base when the earlier
        # commit is here and the Task branch ref is not.
        tasks.move(self.task, 'backlog')
        task = tasks.create('Add a done file', project='shop', status='ready',
                            acceptance=['finished'], priority='P0')['id']
        earlier = f'task/{task[2:].lower()}-earlier-work'
        _git(self.repo, 'checkout', '-q', '-b', earlier)
        (self.repo / 'half.txt').write_text('first half\n')
        _git(self.repo, 'add', 'half.txt')
        _git(self.repo, 'commit', '-q', '-m', 'first half')
        commit = self.base_commit()
        _git(self.repo, 'checkout', '-q', 'dev')
        _git(self.repo, 'branch', '-q', '-D', earlier)
        worker = tasks.agent('conversation:earlier', name='wanderer', client='codex')
        tasks.claim(task, actor=worker)
        tasks.checkpoint(task, 'Wrote the first half', branch=earlier, commit=commit,
                         next_step='Add the done file', actor=worker)
        tasks.release(task, actor=worker)
        reviewer = tasks.agent('conversation:handback', name='quill', client='claude-code')
        tasks.claim(task, actor=reviewer)
        tasks.checkpoint(task, 'Dispatched to review a hand-back with Claude Code.',
                         next_step='Judge whether the person is needed.', actor=reviewer)
        tasks.release(task, actor=reviewer)
        handoff = tasks.handoff(task)
        self.assertEqual(handoff['last_checkpoint']['text'],
                         'Dispatched to review a hand-back with Claude Code.')
        self.assertEqual((handoff['branch'], handoff['commit']), (earlier, commit))
        status.switch('default', True)

        run = self.dispatcher.dispatch()
        self.settle()

        self.assertEqual(run['task'], task)
        self.assertTrue(run['branch'].startswith(f'task/{task[2:].lower()}-'))
        ancestry = subprocess.run(
            ['git', '-C', run['worktree'], 'merge-base', '--is-ancestor', commit, 'HEAD'])
        self.assertEqual(ancestry.returncode, 0)
        log = subprocess.run(['git', '-C', run['worktree'], 'log', '--format=%s', '-3'],
                             capture_output=True, text=True).stdout
        self.assertIn('first half', log)

    def base_commit(self):
        return subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()


class MissingWorkTests(TakeoverCase):
    def test_a_stale_task_whose_last_commit_is_elsewhere_is_left_with_one_comment(self):
        stale = self.stale(branch='task/x-half', commit='0123456789abcdef0123456789abcdef01234567', priority='P0')
        status.switch('default', True)

        first = self.dispatcher.dispatch()
        self.assertEqual(first['task'], self.task)  # the Ready one, not the Stale one
        self.settle()
        tasks.move(self.task, 'done')  # out of the way for the next pass
        self.assertIsNone(self.dispatcher.dispatch())

        notes = [e for e in tasks.history(stale) if e['kind'] == 'comment' and e['actor'] == 'system']
        self.assertEqual(len(notes), 1)
        self.assertIn("0123456789ab is not in this device's copy of the repository", notes[0]['data']['text'])
        self.assertEqual(store.runs_of(stale), [])

    def test_a_stale_task_with_no_commit_is_taken(self):
        stale = self.stale()
        status.switch('default', True)
        self.assertEqual(self.dispatcher.dispatch()['task'], stale)
        self.settle()


class QuietHolderTests(TakeoverCase):
    """2026-11-30: a session still running here went quiet for over two hours
    with its work committed on a local branch only, and the Dispatcher took
    the Task over as abandoned."""

    def setUp(self):
        super().setUp()
        tasks.move(self.task, 'backlog')  # only the quiet Task is on offer
        self.agent = tasks.agent('conversation:mergesmith', name='mergesmith', client='claude-code')

    def quiet(self, *, branch='task/z9c79-local', commit=True):
        """mergesmith claims a Task, commits on a local branch, checkpoints it and goes quiet."""
        task = tasks.create('Quiet', project='shop', status='ready', acceptance=['finished'], priority='P0')['id']
        tasks.claim(task, actor=self.agent)  # its lease: this process, alive, on this device
        _git(self.repo, 'checkout', '-q', '-b', branch)
        (self.repo / 'work.txt').write_text('built\n')
        _git(self.repo, 'add', 'work.txt')
        _git(self.repo, 'commit', '-q', '-m', 'built it')
        made = self.head()
        _git(self.repo, 'checkout', '-q', 'dev')
        tasks.checkpoint(task, 'Built; not pushed while dev builds', branch=branch, commit=made if commit else None,
                         next_step='push the branch, merge into dev, move to Review', actor=self.agent)
        return task, made

    def later(self):
        return patch.object(time, 'time', return_value=time.time() + 121 * 60)

    def head(self):
        return subprocess.run(['git', '-C', str(self.repo), 'rev-parse', 'HEAD'], capture_output=True,
                              text=True).stdout.strip()

    def offered(self, task):
        return (task in [s['id'] for s in loop.candidates('default')],
                (tasks.next_task(project='shop', client='claude-code') or {}).get('id') == task)

    def notes(self, task):
        return [e for e in tasks.history(task) if e['kind'] == 'comment' and e['actor'] == 'system'
                and guards.QUIET_WORK in e['data'].get('text', '')]

    def stale_rows(self, task):
        return [r for r in needs_you.rows('default', live={'agents': []})['rows']
                if r['kind'] == 'stale' and r['task'] == task]

    def test_a_quiet_holders_unpushed_work_is_left_to_the_person(self):
        task, made = self.quiet()
        status.switch('default', True)
        with self.later():
            self.assertTrue(tasks.get(task)['stale'])
            self.assertIsNone(self.dispatcher.dispatch())
            self.assertEqual(self.offered(task), (False, False))
            self.assertIsNone(self.dispatcher.dispatch())  # a second pass says nothing more
            [row] = self.stale_rows(task)
        self.assertEqual(store.runs_of(task), [])
        self.assertEqual(tasks.get(task)['holder']['session'], 'conversation:mergesmith')  # no claim was made
        [note] = self.notes(task)
        self.assertEqual(note['data']['to'], ['user'])
        for said in ('mergesmith (claude-code) still holds this Task', f'task/z9c79-local @ {made[:12]}',
                     'Ready for pickup'):
            self.assertIn(said, note['data']['text'])
        self.assertTrue(row['id'].startswith(f'quiet:{task}:'))

        with self.later():  # the holder works again: its own claim revives it
            tasks.claim(task, actor=self.agent)
            self.assertFalse(tasks.get(task)['stale'])
            self.assertEqual(self.stale_rows(task), [])
            tasks.checkpoint(task, 'Back at it', actor=self.agent)

    def test_with_no_commit_the_tip_of_its_local_branch_counts(self):
        task, _ = self.quiet(commit=False)
        with self.later():
            self.assertEqual(self.offered(task), (False, False))
        self.assertEqual(len(self.notes(task)), 1)

    def test_work_on_a_remote_tracking_branch_is_taken_over_as_before(self):
        remote = self.root / 'remote.git'
        _git(self.root, 'init', '-q', '--bare', str(remote))
        _git(self.repo, 'remote', 'add', 'origin', str(remote))
        task, _ = self.quiet()
        _git(self.repo, 'push', '-q', 'origin', 'task/z9c79-local')
        with self.later():
            self.assertEqual(self.offered(task), (True, True))
        self.assertEqual(self.notes(task), [])

    def test_a_holder_whose_process_ended_is_taken_over_as_before(self):
        task, _ = self.quiet()
        tasks.renew('conversation:mergesmith', pid=_gone_pid())
        self.assertEqual(self.offered(task), (True, True))
        self.assertEqual(self.notes(task), [])

    def test_neither_a_commit_nor_a_local_branch_is_taken_over_as_before(self):
        task, _ = self.quiet(branch='task/gone', commit=False)
        _git(self.repo, 'branch', '-q', '-D', 'task/gone')
        with self.later():
            self.assertEqual(self.offered(task), (True, True))

    def test_ready_for_pickup_hands_it_to_the_dispatcher_as_a_ready_task(self):
        task, _ = self.quiet()
        with self.later():
            self.assertEqual(self.offered(task), (False, False))
            tasks.ready_for_pickup(task)
            self.assertEqual(self.offered(task), (True, True))
            self.assertEqual(self.stale_rows(task), [])

    def test_an_agent_the_person_asks_can_still_claim_it(self):
        task, _ = self.quiet()
        with self.later():
            taken = tasks.claim(task, actor=tasks.agent('conversation:asked', name='quill', client='codex'))
        self.assertEqual(taken['task']['holder']['name'], 'quill')


if __name__ == '__main__':
    import unittest
    unittest.main()
