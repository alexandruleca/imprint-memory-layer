"""A Dispatched session's claim across paired devices (ADR 0224, Dispatcher 9)."""

import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import threading
import time
from unittest.mock import patch

from types import SimpleNamespace

from imprint import config, live_link, sync_pairs, tasks
from imprint.dispatch import claimcheck, dispatched, loop, status, store
from imprint.tasks import travel

from test_dispatch_run import DispatchCase


def _pair(*, seen=0.0, workspace='default'):
    record = {'id': f'pair-{seen:.0f}', 'room': 'r', 'secret': 's', 'workspace': workspace, 'remote_workspace': workspace,
              'peer': {'fingerprint': 'device-b', 'hostname': 'bedrock', 'user': 'u', 'os': 'linux'},
              'relay': 'wss://relay', 'direction': 'both', 'enabled': True, 'state': 'active',
              'created_at': time.time() - 3600, 'last_seen': time.time() - seen, 'last_sync': None, 'last_error': ''}
    sync_pairs.save(record)
    return record


def _earlier_claim(task: str, *, by='bedrock-agent') -> None:
    """Another device's claim on ``task``, made after the Task was created and
    before this device's claim, arriving by sync with its live lease."""
    events = tasks.history(task)
    created = next(e for e in events if e['kind'] == 'created')
    ours = [e for e in events if e['kind'] == 'claimed'][-1]
    first, last = (int(e['hlc'].split('.')[0]) for e in (created, ours))
    assert last - first >= 2, 'the claim came too soon after the Task to fit one between'
    at = (first + last) // 2
    claim_id = ('e' * 31 + '1')
    now = time.time()
    tasks.sync_import([
        {'type': 'event', 'id': claim_id, 'task': created['task'], 'kind': 'claimed',
         'hlc': f'{at:013d}.0000', 'device': 'device-b', 'actor': 'agent', 'session': 'conversation:b1',
         'agent': by, 'client': 'codex', 'recorded_at': at / 1000, 'data': {'token_hash': 'x' * 64}},
        {'type': 'lease', 'claim': claim_id, 'renewed_at': now, 'active_at': now, 'device': 'device-b'},
    ])


def _a_task_of_its_own(task: str) -> None:
    """A Task another device created with ``task`` as its Feature before this
    device's claim reached it, arriving by sync: the Board here refuses that
    link to a held Task, a paired device that has not seen the claim does
    not (ADR 0250)."""
    created = next(e for e in tasks.history(task) if e['kind'] == 'created')
    now = time.time()
    tasks.sync_import([
        {'type': 'event', 'id': 'f' * 31 + '2', 'task': 'f' * 32, 'kind': 'created',
         'hlc': f'{int(now * 1000):013d}.0000', 'device': 'device-b', 'actor': 'agent', 'session': 'conversation:b2',
         'agent': 'runeforge', 'client': 'codex', 'recorded_at': now,
         'data': {'id': 'T-b0002', 'title': 'A step of it', 'project': 'shop', 'status': 'ready',
                  'acceptance': ['ok'], 'feature': created['task']}},
    ])


def _story(task: str, run: dict | None = None) -> str:
    """What the Board recorded for ``task`` and the end of the run's log: a
    failure's message, so a failure on a runner nobody can reach explains itself."""
    lines = []
    for event in tasks.history(task):
        data = event['data']
        lines.append(f"{event['hlc']} {event['kind']} by {event['actor']} {event['session']} ({event.get('client')}) "
                     f"id={event['id'][:8]} token={str(data.get('token_hash'))[:8]} "
                     f"replaces={str(data.get('replaces'))[:8]} claim={str(data.get('claim'))[:8]} "
                     f"status={data.get('status')}")
    state = tasks.get(task)
    lines.append(f"holder={state.get('holder')} stale={state.get('stale')} previous={state.get('previous_holder')}")
    if run:
        lines.append('log: ' + dispatched.log_tail(store.log_path(run['id'])))
    return '\n'.join(lines)


class SyncRequestTests(DispatchCase):
    def test_an_exchange_asked_for_is_due_until_one_begins_after_it(self):
        pair = _pair()
        asked = sync_pairs.request_exchange([pair['id']])
        record = sync_pairs.get(pair['id'])
        self.assertEqual(record['exchange_requested'], asked)
        self.assertTrue(sync_pairs._asked_now(record))
        sync_pairs.update(pair['id'], last_exchange_began=asked + 1)
        self.assertFalse(sync_pairs._asked_now(sync_pairs.get(pair['id'])))

    def test_an_old_request_is_not_honoured_so_an_offline_device_is_not_asked_in_a_loop(self):
        pair = _pair()
        sync_pairs.request_exchange([pair['id']])
        later = time.time() + sync_pairs.EXCHANGE_NOW_SECONDS + 1
        self.assertFalse(sync_pairs._asked_now(sync_pairs.get(pair['id']), now=later))


class BeforeStartingTests(DispatchCase):
    def test_without_recent_peers_nothing_is_waited_for(self):
        _pair(seen=3600)  # not seen for an hour
        begun = time.monotonic()
        run = dispatched.run(self.task)
        self.assertLess(time.monotonic() - begun, 30)
        self.assertEqual(run['outcome'], 'review')

    def test_an_offline_satellite_is_not_waited_for_held_on_or_sent_the_claim(self):
        # A phone seen a minute ago whose last exchange failed (ADR 0509).
        pair = _pair(seen=60)
        sync_pairs.update(pair['id'], peer_satellite=True, last_error="The other device hasn't answered")
        with patch.object(sync_pairs, 'request_exchange', side_effect=AssertionError('an exchange was asked')), \
                patch.object(live_link, 'call', side_effect=AssertionError('a claim went to the satellite')):
            begun = time.monotonic()
            run = dispatched.run(self.task)
        self.assertLess(time.monotonic() - begun, 30)
        self.assertEqual(run['outcome'], 'review')

    def test_the_client_starts_once_the_claim_has_reached_the_peer(self):
        pair = _pair(seen=30)

        def sync_worker():
            while not (sync_pairs.get(pair['id']) or {}).get('exchange_requested'):
                time.sleep(0.05)
            time.sleep(0.3)
            sync_pairs.update(pair['id'], last_board_exchange_began=time.time())
        threading.Thread(target=sync_worker, daemon=True).start()
        with patch.object(claimcheck, 'POLL', 0.05):
            run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'review')

    def test_a_claim_that_lost_to_an_earlier_one_starts_nothing(self):
        pair = _pair(seen=30)

        def sync_worker():
            while not (sync_pairs.get(pair['id']) or {}).get('exchange_requested'):
                time.sleep(0.05)
            _earlier_claim(self.task)  # the exchange brings bedrock's earlier claim
            sync_pairs.update(pair['id'], last_board_exchange_began=time.time())
        threading.Thread(target=sync_worker, daemon=True).start()
        with patch.object(claimcheck, 'POLL', 0.05), self.assertRaises(dispatched.ClaimLost):
            dispatched.run(self.task)

        self.assertFalse(self.record.exists())  # the client never started
        run = store.recent(1)[0]
        self.assertEqual(run['outcome'], 'lost')
        self.assertIn('bedrock-agent (codex)', run['detail'])
        self.assertEqual(tasks.get(self.task)['holder']['name'], 'bedrock-agent')

    def test_waiting_ends_after_its_limit_when_the_peer_does_not_answer(self):
        _pair(seen=30)
        actor = tasks.agent('dispatch:waiting', client='claude-code')
        claimed_at = time.time()
        tasks.claim(self.task, actor=actor)
        begun = time.monotonic()
        with patch.object(claimcheck, 'POLL', 0.05):
            verdict, _ = claimcheck.confirm(self.task, 'default', 'dispatch:waiting', claimed_at, wait=0.3)
        self.assertLess(time.monotonic() - begun, 2)  # the peer never answered, and the wait still ended
        self.assertEqual(verdict, claimcheck.UNCONFIRMED)

    def test_a_paused_peer_or_receive_only_pair_cannot_confirm_a_claim(self):
        pair = _pair(seen=30)
        actor = tasks.agent('dispatch:waiting', client='claude-code')
        tasks.claim(self.task, actor=actor)
        claimed_at = time.time()
        for direction in ('both', 'receive'):
            with self.subTest(direction=direction):
                # The worker can finish its attempt even though the peer
                # paused sync or the local pairing cannot send to it.
                sync_pairs.update(pair['id'], direction=direction, last_exchange_began=time.time())
                with patch.object(claimcheck, 'POLL', 0.05):
                    verdict, reason = claimcheck.confirm(self.task, 'default', 'dispatch:waiting',
                                                         claimed_at, wait=0.1)
                self.assertEqual(verdict, claimcheck.UNCONFIRMED)
                self.assertIn('bedrock', reason)

    def test_receive_only_pair_refuses_a_direct_start_before_claiming(self):
        pair = _pair(seen=30)
        sync_pairs.update(pair['id'], direction='receive')
        with self.assertRaisesRegex(dispatched.ClaimUnconfirmed, 'receive-only'):
            dispatched.run(self.task)
        self.assertFalse(self.record.exists())
        self.assertEqual(tasks.get(self.task)['status'], 'ready')
        self.assertEqual(store.recent(1), [])
        self.assertNotIn('claimed', [event['kind'] for event in tasks.history(self.task)])
        self.assertIn('Board delivery to bedrock', claimcheck.hold_reason('default'))

    def test_known_pairing_holds_do_not_churn_tasks_on_successive_passes(self):
        pair = _pair(seen=30)
        other = tasks.create('Another Task', project='shop', status='ready', acceptance=['Done'])['id']
        before = {task: tasks.history(task) for task in (self.task, other)}
        store.switch('default', True)
        dispatcher = loop.Dispatcher(interval=0)
        cases = (
            {'direction': 'receive', 'peer_paused': False, 'last_error': ''},
            {'direction': 'both', 'peer_paused': True, 'last_error': ''},
            {'direction': 'both', 'peer_paused': False,
             'last_error': 'The other device did not store the sync'},
        )
        reasons = ('receive-only', 'paused', 'keeps failing')
        for fields, reason in zip(cases, reasons):
            with self.subTest(reason=reason):
                sync_pairs.update(pair['id'], **fields)
                for _ in range(3):
                    self.assertIsNone(dispatcher.dispatch())
                self.assertEqual({task: tasks.history(task) for task in before}, before)
                self.assertEqual(store.recent(10), [])
                self.assertIn(reason, status.status('default', projects=False)['claim_hold'])

    def test_failing_peer_hold_covers_review_and_landing_paths(self):
        """hold_reason blocks review starts and Land the same way as work (T-dam8y)."""
        from imprint.dispatch import deploy
        pair = _pair(seen=30)
        sync_pairs.update(pair['id'], last_error='Qdrant unreachable on the peer')
        self.assertIn('keeps failing', claimcheck.hold_reason('default'))
        store.switch('default', True)
        store.set_role('default', 'land', True)
        tasks.move(self.task, 'review', workspace='default')
        dispatcher = loop.Dispatcher(interval=0)
        for _ in range(2):
            self.assertIsNone(dispatcher.dispatch())
        self.assertEqual(store.recent(5), [])
        self.assertEqual(tasks.get(self.task)['status'], 'review')
        # A Done Task that would otherwise be a Land candidate stays untouched.
        done = tasks.create('Ready to land', project='shop', status='ready', acceptance=['ok'])['id']
        tasks.move(done, 'done', workspace='default')
        with patch.object(deploy, 'deploy') as deploy_run:
            self.assertIsNone(dispatcher.land())
            deploy_run.assert_not_called()
        self.assertIn('keeps failing', claimcheck.hold_reason('default'))

    def test_claim_hold_is_hidden_while_dispatcher_roles_are_off(self):
        pair = _pair(seen=30)
        sync_pairs.update(pair['id'], direction='receive')
        self.assertIn('receive-only', claimcheck.hold_reason('default'))
        store.switch('default', False)
        report = status.status('default', projects=False)
        self.assertFalse(report['on'])
        self.assertEqual(report['roles'], [])
        self.assertIsNone(report['claim_hold'])
        from imprint import cli_tasks
        text = cli_tasks._dispatch_status_text(report)
        self.assertNotIn('Dispatched claims on hold', text)

    def test_unexpected_delivery_failure_ends_the_pass_and_defers_retries(self):
        _pair(seen=30)
        other = tasks.create('Another Task', project='shop', status='ready', acceptance=['Done'])['id']
        store.switch('default', True)
        reason = 'timed out confirming Board delivery to bedrock'
        dispatcher = loop.Dispatcher(interval=0)
        with patch.object(claimcheck, 'confirm', return_value=(claimcheck.UNCONFIRMED, reason)) as confirm:
            for _ in range(3):
                self.assertIsNone(dispatcher.dispatch())
        self.assertEqual(confirm.call_count, 1)
        self.assertEqual(len([event for task in (self.task, other) for event in tasks.history(task)
                              if event['kind'] == 'claimed']), 1)
        self.assertEqual(status.status('default', projects=False)['claim_hold'], reason)
        # `istaryo tasks dispatch status` runs in a process of its own and must show what holds the server.
        shown = subprocess.run([sys.executable, '-c', 'from imprint.dispatch import claimcheck; '
                                "print(claimcheck.hold_reason('default'))"],
                               cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=True)
        self.assertEqual(shown.stdout.strip(), reason)
        after_wait = time.time() + claimcheck.WAIT_SECONDS + 1
        with patch.object(claimcheck.time, 'time', return_value=after_wait):
            self.assertIsNone(claimcheck.hold_reason('default'))

    def test_a_clock_set_back_does_not_prolong_a_hold(self):
        _pair(seen=30)
        store.hold_claims('default', time.time() + 10 * claimcheck.WAIT_SECONDS, 'timed out')
        self.assertIsNone(claimcheck.hold_reason('default'))

    def test_a_claim_the_person_released_while_waiting_starts_nothing(self):
        pair = _pair(seen=30)

        def person():
            while not (sync_pairs.get(pair['id']) or {}).get('exchange_requested'):
                time.sleep(0.05)
            tasks.release(self.task, actor=tasks.USER)
            sync_pairs.update(pair['id'], last_board_exchange_began=time.time())
        threading.Thread(target=person, daemon=True).start()
        with patch.object(claimcheck, 'POLL', 0.05), self.assertRaises(dispatched.ClaimLost):
            dispatched.run(self.task)
        self.assertFalse(self.record.exists())
        run = store.recent(1)[0]
        self.assertEqual((run['outcome'], run['detail']), ('stopped', 'was not started: the person released its claim'))

    def test_a_task_that_became_a_feature_while_its_claim_travelled_starts_nothing(self):
        from imprint.dispatch import guards
        pair = _pair(seen=30)

        def sync_worker():
            while not (sync_pairs.get(pair['id']) or {}).get('exchange_requested'):
                time.sleep(0.05)
            _a_task_of_its_own(self.task)  # the exchange brings a Task that names it as its Feature
            sync_pairs.update(pair['id'], last_board_exchange_began=time.time())
        threading.Thread(target=sync_worker, daemon=True).start()
        with patch.object(claimcheck, 'POLL', 0.05), self.assertRaises(dispatched.ClaimLost):
            dispatched.run(self.task)
        self.assertFalse(self.record.exists())  # the client never started
        run = store.recent(1)[0]
        self.assertEqual((run['outcome'], run['detail']),
                         ('stopped', f'was not started: {dispatched.BECAME_FEATURE}'), _story(self.task, run))
        self.assertEqual(guards.failures_in_a_row(), 0)
        state = tasks.get(self.task)
        self.assertEqual((state['kind'], state['holder']), ('feature', None))

    def test_a_pair_of_another_workspace_is_not_waited_for(self):
        _pair(seen=30, workspace='other')
        self.assertEqual(claimcheck.peers('default'), [])


class LinkedDeviceTests(DispatchCase):
    """bedrock has a live link with this device, and its syncs fail (ADR 0451)."""

    def setUp(self):
        super().setUp()
        _pair(seen=30)
        sync_pairs.update('pair-30', last_error='The sync made no progress for 10 minutes')
        server = patch.object(live_link, 'runs_here', return_value=True)  # the dashboard server, which holds the links
        server.start()
        self.addCleanup(server.stop)

    def linked(self, answer):
        """bedrock's answer to a claim: its records of the Task, given those sent."""
        def call(fingerprint, op, body, timeout, on_wait=None):
            return {'records': answer(body['task'], body['records'])}
        for patcher in (patch.object(claimcheck, '_linked', return_value=True), patch.object(live_link, 'call', call)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def held_there(self, renewed_ago=0.0, heard_ago=16 * 60):
        """A session on bedrock holds the Task; this device last heard of it ``heard_ago`` seconds ago."""
        uid, now = travel.uid(self.task), time.time()
        claim = {'type': 'event', 'id': 'e' * 32, 'task': uid, 'kind': 'claimed', 'hlc': f'{int(now * 1000):013d}.0000',
                 'device': 'device-b', 'actor': 'agent', 'session': 'conversation:b1', 'agent': 'runeforge',
                 'client': 'codex', 'recorded_at': now - heard_ago, 'data': {'token_hash': 'x' * 64}}
        lease = {'type': 'lease', 'claim': 'e' * 32, 'renewed_at': now - heard_ago, 'active_at': now - heard_ago,
                 'device': 'device-b'}
        tasks.sync_import([claim, lease])
        with sqlite3.connect(config.tasks_db_path('default')) as conn:
            conn.execute('UPDATE leases SET received_at = ?', (now - heard_ago,))
        conn.close()
        self.assertTrue(tasks.get(self.task)['stale'])
        return [claim, {**lease, 'renewed_at': now - renewed_ago, 'active_at': now - renewed_ago}]

    def claims(self):
        return [event['session'] for event in tasks.history(self.task) if event['kind'] == 'claimed']

    def test_a_session_at_work_on_a_linked_device_is_not_taken_over_because_sync_fails(self):
        """Its renewals travel by sync alone, so here its claim looks Stale."""
        theirs = self.held_there()
        self.linked(lambda task, sent: theirs)
        with self.assertRaisesRegex(PermissionError, 'still at work'):
            dispatched.run(self.task)
        self.assertEqual(self.claims(), ['conversation:b1'])
        self.assertFalse(tasks.get(self.task)['stale'])
        self.assertEqual(store.recent(1), [])  # nothing was claimed, so nothing ran or failed

    def test_a_pass_passes_over_a_stale_task_whose_holder_is_at_work_and_takes_another(self):
        theirs = self.held_there()
        self.linked(lambda task, sent: theirs if task == theirs[0]['task'] else sent)
        store.set_roles('default', {'work'})
        other = tasks.create('Another', project='shop', status='ready', acceptance=['ok'])['id']
        with patch.object(loop.folders, 'resolve', return_value=self.folder_here()):
            dispatcher = loop.Dispatcher(interval=0, poll=0.05)
            run = dispatcher.dispatch()
        self.assertEqual(run['task'], other)
        self.assertEqual(self.claims(), ['conversation:b1'])
        end = time.monotonic() + 30
        while dispatcher.sessions and time.monotonic() < end:
            dispatcher.watch()
            time.sleep(0.05)

    def folder_here(self):
        from imprint.dispatch import folders
        return folders.resolve('shop', 'default')

    def test_a_stale_task_is_taken_over_once_the_linked_device_says_the_same(self):
        self.held_there()
        self.linked(lambda task, sent: sent)
        run = dispatched.run(self.task)
        self.assertEqual(run['outcome'], 'review', _story(self.task, run))
        self.assertEqual(self.claims()[0], 'conversation:b1')

    def test_nothing_is_taken_over_while_a_device_neither_answers_nor_syncs(self):
        self.held_there()

        def silent(*_, **__):
            raise live_link.LinkError('bedrock did not answer in time')
        with patch.object(claimcheck, '_linked', return_value=True), patch.object(live_link, 'call', silent), \
                self.assertRaisesRegex(dispatched.ClaimUnconfirmed, 'bedrock keeps failing'):
            dispatched.run(self.task)
        self.assertEqual(self.claims(), ['conversation:b1'])
        self.assertIn('keeps failing', store.claim_hold('default')['reason'])

    def test_a_blocker_made_on_the_linked_device_keeps_the_client_from_starting(self):
        now, blocker = time.time(), 'b' * 32

        def answer(task, sent):
            made = {'type': 'event', 'id': 'c' * 32, 'task': blocker, 'kind': 'created', 'hlc': f'{int(now * 1000):013d}.0000',
                    'device': 'device-b', 'actor': 'user', 'session': None, 'agent': None, 'client': None, 'recorded_at': now,
                    'data': {'id': 'T-b0003', 'title': 'Do this first', 'project': 'shop', 'status': 'ready',
                             'acceptance': ['ok']}}
            return [*sent, {**made, 'id': 'd' * 32, 'task': task, 'kind': 'linked', 'data': {'add_blockers': [blocker]}}, made]
        self.linked(answer)
        with self.assertRaisesRegex(dispatched.Cancelled, 'Blockers changed'):
            dispatched.run(self.task)
        self.assertEqual(tasks.get(self.task)['open_blockers'], ['T-b0003'])
        self.assertFalse(self.record.exists())

    def test_an_answer_that_cannot_be_stored_leaves_the_claim_to_the_sync(self):
        def synced(ids):
            sync_pairs.update('pair-30', last_error='', last_board_exchange_began=time.time() + 1)
        for problem in (sqlite3.OperationalError('database is locked'), RuntimeError('the Privacy Filter could not run'),
                        TypeError('unhashable')):
            with self.subTest(problem=str(problem)), patch.object(sync_pairs, 'request_exchange', synced), \
                    patch.object(claimcheck, '_linked', return_value=True), \
                    patch.object(live_link, 'call', return_value={'records': []}), \
                    patch.object(travel, 'store', side_effect=problem):
                self.assertIsNone(claimcheck.exchange('default', time.time(), task=self.task, wait=5))

    def test_events_held_already_are_not_stored_again(self):
        """With the Privacy Filter on, each event stored is seconds with the Board held."""
        from imprint.tasks import merge
        for n in range(5):
            tasks.comment(self.task, f'note {n}')
        uid = travel.uid(self.task)
        sent = travel.records(uid)
        new = {**sent[-1], 'id': 'a' * 32, 'data': {'text': 'new'}}
        with patch.object(merge, '_redacted_data', wraps=merge._redacted_data) as redacted:
            travel.store(uid, [*sent, new])
        self.assertEqual([call.args[0] for call in redacted.call_args_list], [{'text': 'new'}])

    def test_a_device_whose_link_just_dropped_is_still_waited_for(self):
        sync_pairs.update('pair-30', last_seen=time.time() - 3600)
        self.assertEqual(claimcheck.peers('default'), [])
        dropped = SimpleNamespace(online=False, claims=True, peer_satellite=False, seen_at=time.time() - 60)
        with patch.dict(live_link._links, {'device-b': dropped}):
            self.assertEqual([pair['id'] for pair in claimcheck.peers('default')], ['pair-30'])

    def test_the_status_of_another_process_knows_what_the_server_is_linked_with(self):
        store.set_roles('default', {'work'})
        with patch.object(claimcheck, '_linked', return_value=True):
            claimcheck.report_links()  # as each of the server's passes begins
        self.assertIn('keeps failing', claimcheck.hold_reason('default'))  # this process has no link to start with
        for running, held in ((True, False), (False, True)):
            with self.subTest(server=running), patch.object(loop, 'server_running', return_value=running):
                self.assertEqual(status.status('default', projects=False)['claim_hold'] is not None, held)


class ServerCarryTests(DispatchCase):
    """``istaryo tasks dispatch run`` claims in a terminal, which holds no live
    link; the dashboard server has one with bedrock, whose syncs fail (ADR 0508)."""

    def setUp(self):
        super().setUp()
        _pair(seen=30)
        sync_pairs.update('pair-30', last_error='The sync made no progress for 10 minutes')
        store.claims_linked(['pair-30'])  # as the server's last pass reported its links
        self.asked = []
        self.carried = True

    def serve(self):
        """A dashboard server registered for this data directory, under a live process other than this one."""
        import http.server
        case = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                case.asked.append((self.path, json.loads(body)))
                answer = json.dumps({'carried': case.carried}).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (config.get_data_dir() / 'imprint_ui.json').write_text(
            json.dumps({'pid': os.getppid(), 'port': server.server_address[1]}), encoding='utf-8')

    def synced(self):
        """A sync that begins once asked: what a start fell back to."""
        requested = []

        def request(ids):
            requested.append(sorted(ids))
            sync_pairs.update('pair-30', last_error='', last_board_exchange_began=time.time() + 1)
        patcher = patch.object(sync_pairs, 'request_exchange', request)
        patcher.start()
        self.addCleanup(patcher.stop)
        return requested

    def test_a_claim_made_in_a_terminal_goes_over_the_servers_link_without_a_sync(self):
        self.serve()
        requested = self.synced()
        self.assertFalse(live_link.runs_here())
        self.assertIsNone(claimcheck.hold_reason('default'))  # the failing sync holds nothing the link carries
        self.assertIsNone(claimcheck.exchange('default', time.time(), task=self.task, wait=5))
        self.assertEqual(self.asked, [(claimcheck.CARRY_PATH, {'workspace': 'default', 'task': self.task,
                                                               'pair': 'pair-30'})])
        self.assertEqual(requested, [])

    def test_a_claim_the_server_could_not_carry_goes_by_sync(self):
        self.serve()
        self.carried = False
        requested = self.synced()
        self.assertIsNone(claimcheck.exchange('default', time.time(), task=self.task, wait=5))
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(requested, [['pair-30']])

    def test_without_a_running_server_the_claim_goes_by_sync(self):
        requested = self.synced()
        for registered in (None, {'pid': os.getpid(), 'port': 8420}, {'pid': 'x', 'port': 8420}):
            with self.subTest(registered=registered):
                path = config.get_data_dir() / 'imprint_ui.json'
                if registered is None:
                    path.unlink(missing_ok=True)
                else:  # this process itself, or a record that says nothing
                    path.write_text(json.dumps(registered), encoding='utf-8')
                sync_pairs.update('pair-30', last_error='The sync made no progress for 10 minutes')
                self.assertIsNone(claimcheck._server_port())
                self.assertIn('keeps failing', claimcheck.hold_reason('default'))
                requested.clear()
                self.assertIsNone(claimcheck.exchange('default', time.time(), task=self.task, wait=5))
                self.assertEqual(requested, [['pair-30']])

    def test_a_cancelled_wait_ends_while_the_server_is_still_asked(self):
        import http.server
        held = threading.Event()
        self.addCleanup(held.set)

        class Silent(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                held.wait(10)

            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Silent)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (config.get_data_dir() / 'imprint_ui.json').write_text(
            json.dumps({'pid': os.getppid(), 'port': server.server_address[1]}), encoding='utf-8')
        waits = []

        def on_wait():
            waits.append(1)
            raise dispatched.Cancelled('the person stopped it')
        started = time.monotonic()
        with self.assertRaises(dispatched.Cancelled):
            claimcheck.exchange('default', time.time(), task=self.task, on_wait=on_wait, wait=5)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(waits, [1])

    def register(self, handler):
        """A dashboard server answering with ``handler``, registered for this data directory."""
        import http.server
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        (config.get_data_dir() / 'imprint_ui.json').write_text(
            json.dumps({'pid': os.getppid(), 'port': server.server_address[1]}), encoding='utf-8')

    def test_a_pause_recorded_after_the_servers_report_holds_before_the_claim(self):
        self.serve()
        self.carried = False  # the server's link no longer takes it either
        sync_pairs.update('pair-30', peer_paused=True)  # a sync learned it after the report
        for server in (False, True):
            with self.subTest(server=server):
                self.assertIn('paused the pairing', claimcheck.hold_reason('default', server=server))
        self.assertFalse(claimcheck._linked(sync_pairs.get('pair-30')))
        sync_pairs.update('pair-30', peer_paused=False, direction='receive')
        self.assertIn('receive-only', claimcheck.hold_reason('default'))
        self.assertEqual(self.asked, [])  # nothing was claimed, so nothing carried

    def test_an_answer_that_breaks_off_is_a_failed_carry_and_the_sync_takes_the_claim(self):
        import http.server

        class Truncated(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                self.send_response(200)
                self.send_header('Content-Length', '16')
                self.end_headers()
                self.wfile.write(b'{"car')
                self.close_connection = True

            def log_message(self, *args):
                pass
        self.register(Truncated)
        requested = self.synced()
        self.assertIsNone(claimcheck.exchange('default', time.time(), task=self.task, wait=5))
        self.assertEqual(requested, [['pair-30']])

    def test_one_deadline_covers_the_whole_request_and_a_late_answer_goes_by_sync(self):
        import http.server

        class Slow(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers['Content-Length']))
                answer = json.dumps({'carried': True}).encode('utf-8')
                time.sleep(0.6)  # the headers within the deadline ...
                self.send_response(200)
                self.send_header('Content-Length', str(len(answer)))
                self.end_headers()
                self.wfile.flush()
                time.sleep(0.9)  # ... the body after it: each read within the socket timeout
                self.wfile.write(answer)

            def log_message(self, *args):
                pass
        self.register(Slow)
        requested = self.synced()
        with patch.object(claimcheck, 'SERVER_SECONDS', 1.0):
            started = time.monotonic()
            self.assertIsNone(claimcheck.exchange('default', time.time(), task=self.task, wait=5))
            self.assertLess(time.monotonic() - started, 1.4)
        self.assertEqual(requested, [['pair-30']])

    def test_a_cancelled_terminal_exits_while_the_server_still_withholds_its_answer(self):
        import http.server
        held = threading.Event()
        self.addCleanup(held.set)

        class Silent(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                held.wait(30)

            def log_message(self, *args):
                pass
        self.register(Silent)
        child = ('import sys\n'
                 'from imprint.dispatch import claimcheck\n'
                 'class Stop(Exception): pass\n'
                 'def on_wait(): raise Stop()\n'
                 'try:\n'
                 '    claimcheck._carry_by_server("T-aaaaa", "default", {"id": "pair-30"}, on_wait)\n'
                 'except Stop:\n'
                 '    print("stopped", flush=True)\n')
        env = {**os.environ, 'IMPRINT_DATA_DIR': str(config.get_data_dir())}
        started = time.monotonic()
        done = subprocess.run([sys.executable, '-c', child], cwd=str(Path(claimcheck.__file__).parents[2]), env=env,
                              capture_output=True, encoding='utf-8', timeout=25)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, 'stopped'), done.stderr)
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(held.is_set())  # the server was still withholding its answer

    def test_the_server_carries_only_for_a_pair_of_the_workspace_that_takes_claims_now(self):
        uid = travel.uid(self.task)
        sent = []

        def call(fingerprint, op, body, timeout, on_wait=None):
            sent.append((fingerprint, op, body['pair'], body['task']))
            return {'records': []}
        _pair(seen=31, workspace='other')
        with patch.object(live_link, 'runs_here', return_value=True), patch.object(live_link, 'call', call), \
                patch.object(live_link, 'takes_claims', return_value=True) as takes:
            self.assertTrue(claimcheck.carry_here(self.task, 'default', 'pair-30'))
            self.assertEqual(sent, [('device-b', 'claim', 'pair-30', uid)])
            self.assertFalse(claimcheck.carry_here(self.task, 'default', 'pair-31'))  # another workspace's pair
            self.assertFalse(claimcheck.carry_here(self.task, 'default', 'no-such-pair'))
            self.assertFalse(claimcheck.carry_here('T-zzzzz', 'default', 'pair-30'))  # no such Task: nothing sent
            takes.return_value = False
            self.assertFalse(claimcheck.carry_here(self.task, 'default', 'pair-30'))
        self.assertEqual(len(sent), 1)
        with patch.object(live_link, 'call', call):
            self.assertFalse(claimcheck.carry_here(self.task, 'default', 'pair-30'))  # a process without links

    def test_the_route_carries_without_the_persons_secret_and_checks_what_it_is_given(self):
        from fastapi.testclient import TestClient
        from imprint.api import app
        client = TestClient(app, base_url='http://127.0.0.1:8420', client=('127.0.0.1', 1234))
        with patch.object(claimcheck, 'carry_here', return_value=True) as carry:
            answer = client.post(claimcheck.CARRY_PATH, json={'workspace': 'default', 'task': self.task, 'pair': 'pair-30'})
            self.assertEqual((answer.status_code, answer.json()), (200, {'carried': True}))
            carry.assert_called_once_with(self.task, 'default', 'pair-30')
            for body, status_code in (({'workspace': 'default', 'task': self.task}, 400),
                                      ({'workspace': 'default', 'task': 7, 'pair': 'pair-30'}, 400),
                                      (['default'], 400),
                                      ({'workspace': 'nowhere', 'task': self.task, 'pair': 'pair-30'}, 404)):
                with self.subTest(body=body):
                    self.assertEqual(client.post(claimcheck.CARRY_PATH, json=body).status_code, status_code)
            self.assertEqual(carry.call_count, 1)
            remote = TestClient(app, base_url='http://127.0.0.1:8420', client=('192.168.1.5', 1234))
            self.assertEqual(remote.post(claimcheck.CARRY_PATH, json={'workspace': 'default', 'task': self.task,
                                                                      'pair': 'pair-30'}).status_code, 403)
            self.assertEqual(carry.call_count, 1)


class WhileRunningTests(DispatchCase):
    def test_a_running_session_whose_claim_is_lost_is_stopped_by_the_dispatcher(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            self.assertIsNone(session.step())
            _earlier_claim(self.task)
            deadline = time.monotonic() + 20
            while (ended := session.step()) is None and time.monotonic() < deadline:
                time.sleep(0.1)

        self.assertEqual(ended['outcome'], 'lost')
        self.assertIn('lost its claim to bedrock-agent (codex)', ended['detail'])
        self.assertIsNotNone(proc.poll())
        note = [e for e in tasks.history(self.task) if e['kind'] == 'comment'][-1]
        self.assertIn('stay on task/', note['data']['text'])
        self.assertEqual(tasks.get(self.task)['holder']['name'], 'bedrock-agent')  # theirs is untouched

    def _until_taken_over(self, session):
        took = Path(str(self.record) + '.took')
        deadline = time.monotonic() + 20
        while not took.exists() and time.monotonic() < deadline:
            ended = session.step()
            self.assertIsNone(ended, ended and _story(self.task, session.run))
            time.sleep(0.05)
        self.assertTrue(took.exists(), 'the fake session never took the claim over')

    def test_a_takeover_without_the_token_is_another_agents_and_stops_the_session(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'take-and-hang'}), patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            self._until_taken_over(session)
            self.assertTrue(tasks.get(self.task)['stale'])  # its server's process ended
            self.assertEqual(len(dispatched._our_sessions(self.task, run['id'], 'default')), 2)
            other = tasks.agent('conversation:interactive-2', client='codex')
            tasks.claim(self.task, actor=other)  # a Stale Task, taken over without the token
            self.assertNotIn('conversation:interactive-2', dispatched._our_sessions(self.task, run['id'], 'default'))
            deadline = time.monotonic() + 20
            while (ended := session.step()) is None and time.monotonic() < deadline:
                time.sleep(0.1)

        self.assertEqual(ended['outcome'], 'lost')
        self.assertIsNotNone(proc.poll())
        self.assertEqual(tasks.get(self.task)['holder']['session'], 'conversation:interactive-2')
        self.assertNotIn('released', [e['kind'] for e in tasks.history(self.task)])

    def test_a_takeover_with_the_token_while_the_check_reads_is_still_the_runs(self):
        # Seen on a slow runner: the client's takeover landed between the check's reads of the Board.
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}):
            run, proc = dispatched.start(self.task)
            self.addCleanup(lambda: (dispatched.kill(proc.pid, proc), proc.wait()))
            session = dispatched.Session(run, proc)
            deadline, token = time.monotonic() + 60, None
            while token is None and time.monotonic() < deadline:
                try:  # the fake may still be writing its record (seen on Windows)
                    token = re.search(r'- Your claim token: (\S+)', self.recorded()['prompt']).group(1)
                except (OSError, ValueError, KeyError, AttributeError):
                    time.sleep(0.05)
            self.assertIsNotNone(token, 'the fake session never recorded its prompt')
            client = tasks.agent('conversation:fake-client', client='claude-code')
            read, took = tasks.get, []

            def takeover_then_read(task, **kwargs):
                if not took and sys._getframe(1).f_globals['__name__'] == claimcheck.__name__:
                    took.append(tasks.claim(task, actor=client, token=token))
                return read(task, **kwargs)
            with patch.object(tasks, 'get', takeover_then_read):
                ended = session._claim_ended()

        self.assertTrue(took, 'the check never read the Task')
        self.assertIsNone(ended)
        self.assertIsNone(session.lost)

    def test_the_end_of_a_run_never_releases_another_agents_claim(self):
        with patch.dict(os.environ, {'FAKE_MODE': 'take-and-hang'}):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            self._until_taken_over(session)
            other = tasks.agent('conversation:interactive-2', client='codex')
            tasks.claim(self.task, actor=other)
            dispatched.kill(proc.pid, proc)
            ended = dispatched.finish(run['id'], proc.returncode)  # before any check saw the takeover

        self.assertEqual(ended['outcome'], 'lost')
        self.assertEqual(tasks.get(self.task)['holder']['session'], 'conversation:interactive-2')
        self.assertNotIn('released', [e['kind'] for e in tasks.history(self.task)])

    def test_a_lost_claim_is_no_failure(self):
        from imprint.dispatch import guards
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            _earlier_claim(self.task)
            deadline = time.monotonic() + 20
            while (ended := session.step()) is None and time.monotonic() < deadline:
                time.sleep(0.1)
        self.assertEqual(ended['outcome'], 'lost')
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', tasks.get(self.task)['assignees'])

    def test_a_session_that_ends_after_losing_its_claim_is_lost_not_failed(self):
        """The session exits by itself before the periodic check; finish still records lost (ADR 0296)."""
        from imprint.dispatch import guards
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch.object(dispatched, 'LOST_CHECK', 999):
            run, proc = dispatched.start(self.task)
            _earlier_claim(self.task)
            dispatched.kill(proc.pid, proc)
            proc.wait(timeout=10)
            ended = dispatched.finish(run['id'], 0)
        self.assertEqual(ended['outcome'], 'lost')
        self.assertIn('lost its claim to bedrock-agent (codex)', ended['detail'])
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertNotIn('user', tasks.get(self.task)['assignees'])
        self.assertEqual(tasks.get(self.task)['holder']['name'], 'bedrock-agent')
        note = [e for e in tasks.history(self.task) if e['kind'] == 'comment'][-1]
        self.assertIsNone((note.get('data') or {}).get('dispatch'))



class ClaimEndedTests(DispatchCase):
    """A running session whose claim ends without another claim winning (ADR 0225)."""

    def _run_until(self, mode, act):
        with patch.dict(os.environ, {'FAKE_MODE': mode}), patch.object(dispatched, 'LOST_CHECK', 0.1):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            took = Path(str(self.record) + '.took')
            deadline = time.monotonic() + 20
            ended = None
            # The check may see the session's own change before its marker is written (slower on Windows).
            while mode != 'hang' and not took.exists() and ended is None and time.monotonic() < deadline:
                ended = session.step()
                time.sleep(0.05)
            if act:
                self.assertIsNone(ended, ended and 'the session ended before the test acted\n' + _story(self.task, run))
                act()
            while ended is None and time.monotonic() < deadline + 20:
                ended = session.step()
                time.sleep(0.1)
        self.assertIsNotNone(proc.poll(), 'the session was not stopped')
        return run, ended

    def test_a_session_that_releases_its_own_claim_has_failed_and_keeps_its_worktree(self):
        from imprint.dispatch import guards
        run, ended = self._run_until('release-and-hang', None)
        self.assertEqual((ended['outcome'], ended['detail']),
                         ('failed', 'released its claim without finishing and was stopped'), _story(self.task, run))
        self.assertEqual(guards.failures_in_a_row(), 1)
        self.assertTrue(Path(run['worktree']).exists())

    def test_the_persons_release_stops_the_session_without_a_failure(self):
        from imprint.dispatch import guards
        run, ended = self._run_until('hang', lambda: tasks.release(self.task, actor=tasks.USER))
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', 'was stopped: the person released its claim'))
        self.assertEqual(guards.failures_in_a_row(), 0)
        self.assertTrue(Path(run['worktree']).exists())

    def test_the_persons_cancel_stops_the_session(self):
        run, ended = self._run_until('take-and-hang', lambda: tasks.move(self.task, 'cancelled', actor=tasks.USER))
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', 'was stopped: the person cancelled the Task'),
                         _story(self.task, run))
        self.assertTrue(Path(run['worktree']).exists())  # cleanup removes it later, keeping the branch

    def test_the_persons_done_stops_the_session(self):
        run, ended = self._run_until('hang', lambda: tasks.move(self.task, 'done', actor=tasks.USER))
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', 'was stopped: the person moved the Task to Done'))

    def test_a_task_that_becomes_a_feature_stops_the_session_without_a_failure(self):
        # T-e5zyz: a Task linked to the held Task on a paired device that had not seen the claim (ADR 0250).
        from imprint.dispatch import guards
        run, ended = self._run_until('take-and-hang', lambda: _a_task_of_its_own(self.task))
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', f'was stopped: {dispatched.BECAME_FEATURE}'),
                         _story(self.task, run))
        self.assertEqual(guards.failures_in_a_row(), 0)
        state = tasks.get(self.task)
        self.assertEqual((state['kind'], state['holder'], state['stale']), ('feature', None, False))
        self.assertEqual(state['status'], 'ready')  # its Task's status, not the run's In progress
        note = [e for e in tasks.history(self.task) if e['kind'] == 'comment' and e['actor'] == 'system'][-1]
        self.assertIn('Its claim is released.', note['data']['text'])
        self.assertEqual(note['data']['dispatch']['outcome'], 'stopped')
        self.assertTrue(Path(run['worktree']).exists())  # cleanup removes it once the Feature is Done

    def test_a_session_whose_task_stays_a_task_keeps_running(self):
        other = tasks.create('Elsewhere', project='shop', status='ready', acceptance=['ok'])['id']
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch.object(dispatched, 'LOST_CHECK', 0.0):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc)
            _a_task_of_its_own(other)  # another Task becomes a Feature, not the run's
            self.assertIsNone(session.step())
            self.assertIsNone(session._claim_ended())
            session.stop('was stopped because the test ended')
            while session.step() is None:
                time.sleep(0.05)

    def test_a_reviewer_that_ends_before_the_check_does_not_pass_a_feature_its_tasks_finished(self):
        # T-e5zyz review: the Feature's Done comes from its Task, not from the reviewer (ADRs 0242, 0250).
        from imprint.dispatch import guards
        dispatched.run(self.task)  # worked: in Review
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch.object(dispatched, 'LOST_CHECK', 3600.0), \
                patch.object(guards, 'after_review') as after_review:
            run, proc = dispatched.start(self.task, role='review')
            session = dispatched.Session(run, proc)
            _a_task_of_its_own(self.task)
            tasks.move('T-b0002', 'done', actor=tasks.USER)
            self.assertEqual(tasks.get(self.task)['status'], 'done')  # what a passing review would leave
            dispatched.kill(run['pid'], proc, run_id=run['id'], identity=run.get('pid_started'))  # it ends unasked
            proc.wait(timeout=20)
            ended = session.step()  # the first look after it ended: no claim check was due
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', f'was stopped: {dispatched.BECAME_FEATURE}'),
                         _story(self.task, run))
        after_review.assert_not_called()  # nothing a passed review sets off, such as a deploy (ADR 0239)
        self.assertFalse([c for c in tasks.user_inbox() if 'ready to merge' in c['text']])
        self.assertEqual(guards.failures_in_a_row(), 0)
        state = tasks.get(self.task)
        self.assertEqual((state['kind'], state['holder'], state['stale']), ('feature', None, False))

    def test_a_task_that_became_a_feature_by_the_time_limit_is_stopped_not_timed_out(self):
        # T-e5zyz review: the limit and the check fall due on the same tick (ADR 0250).
        from imprint.dispatch import guards
        with patch.dict(os.environ, {'FAKE_MODE': 'hang'}), patch.object(dispatched, 'LOST_CHECK', 0.0):
            run, proc = dispatched.start(self.task)
            session = dispatched.Session(run, proc, minutes=1)
            _a_task_of_its_own(self.task)
            session.run['started_at'] -= 61  # the next tick is past its one-minute limit
            deadline, ended = time.monotonic() + 20, None
            while ended is None and time.monotonic() < deadline:
                ended = session.step()
                time.sleep(0.05)
        self.assertIsNotNone(proc.poll(), 'the session was not stopped')
        self.assertEqual((ended['outcome'], ended['detail']), ('stopped', f'was stopped: {dispatched.BECAME_FEATURE}'),
                         _story(self.task, run))
        self.assertEqual(guards.failures_in_a_row(), 0)
        state = tasks.get(self.task)
        self.assertEqual((state['kind'], state['holder']), ('feature', None))

    def test_a_lost_claim_removes_the_worktree(self):
        run, ended = self._run_until('hang', lambda: _earlier_claim(self.task))
        self.assertEqual(ended['outcome'], 'lost')
        self.assertFalse(Path(run['worktree']).exists())


if __name__ == '__main__':
    import unittest
    unittest.main()
