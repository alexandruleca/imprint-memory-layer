"""Claude Code and Codex notice hooks (ADRs 0212, 0240, 0275): the Imprint server
prepares what it would announce in a file for its conversation, and a few
lines of shell print it once, after the next tool call or on the next
prompt, without starting Python."""
import asyncio
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from emulation import slack
from imprint import client_session, config, notices, tasks, tasks_tool

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'imprint' / 'prompt_notices.sh'
CONVERSATION = '5c1d2e3f-aaaa-bbbb-cccc-111122223333'


def _shells() -> dict:
    """sh and bash as Claude Code runs hooks: the system's, or Git Bash's on
    Windows (never WSL's bash.exe, which would read Windows paths wrongly)."""
    if os.name != 'nt':
        return {name: found for name in ('sh', 'bash') if (found := shutil.which(name))}
    git = shutil.which('git')
    roots = [Path(git).resolve().parent.parent] if git else []
    roots.append(Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Git')
    for root in roots:
        if (root / 'bin' / 'bash.exe').exists():
            return {'sh': str(root / 'bin' / 'sh.exe'), 'bash': str(root / 'bin' / 'bash.exe')}
    return {}


SHELLS = _shells()


@unittest.skipUnless('sh' in SHELLS, 'needs sh, or Git Bash on Windows')
class PromptNoticeTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        for patcher in (patch.object(config, 'get_data_dir', return_value=self.data),
                        patch.object(tasks.actors, '_device', return_value='device-a'),
                        patch.dict(os.environ, {'IMPRINT_WORKSPACE': '', 'CLAUDE_CODE_SESSION_ID': CONVERSATION})):
            patcher.start()
            self.addCleanup(patcher.stop)
        # The person switches the Board here, which a Dispatched session running this suite may not (CONTRIBUTING.md).
        os.environ.pop('IMPRINT_DISPATCH_RUN', None)
        self.task = tasks.create('Fix the total', project='shop', workspace='default')['id']
        tasks_tool.choose_name('grimforge', actor=tasks_tool.actor('claude-code'))

    def prepared(self):
        return self.data / 'prompt-notices' / f'{CONVERSATION}.notice'

    def hook(self, payload=None, shell=('sh',), event=None):
        """The hook as the WSL bridge runs it (sh with arguments), or with
        ``shell=('bash', '-c')`` as Claude Code sources it in Git Bash.
        Without ``event`` it is called as releases before ADR 0240 did."""
        payload = {'session_id': CONVERSATION, 'hook_event_name': event or 'UserPromptSubmit', 'prompt': 'hi'} \
            if payload is None else payload
        if shell[0] not in SHELLS:
            self.skipTest(f'needs {shell[0]}')
        if len(shell) == 1:
            command = [SHELLS[shell[0]], str(SCRIPT), str(self.data), *([event] if event else [])]
        else:  # Forward slashes, as setup registers it.
            named = f'IMPRINT_NOTICE_EVENT={event} ' if event else ''
            command = [SHELLS[shell[0]], *shell[1:],
                       f"IMPRINT_PROMPT_DATA='{self.data.as_posix()}' {named}. '{SCRIPT.as_posix()}'"]
        return subprocess.run(command, input=json.dumps(payload) if isinstance(payload, dict) else payload,
                              capture_output=True, text=True, timeout=slack(30))

    def test_a_comment_reaches_the_next_prompt_once_and_is_then_told(self):
        tasks.comment(self.task, '@grimforge the tax rule changed', workspace='default')
        tasks_tool.refresh_prompt_notices(client='claude-code')
        first = self.hook()
        self.assertEqual(first.returncode, 0, first.stderr)
        context = json.loads(first.stdout)['hookSpecificOutput']
        self.assertEqual(context['hookEventName'], 'UserPromptSubmit')
        self.assertIn(f'New comment on {self.task}', context['additionalContext'])
        self.assertIn('the tax rule changed', context['additionalContext'])
        self.assertEqual(self.hook().stdout, '')  # Once.
        tasks_tool.refresh_prompt_notices(client='claude-code')  # The server sees it was taken...
        self.assertFalse(self.prepared().exists())
        self.assertEqual(tasks_tool.notices(client='claude-code'), '')  # ...and a tool reply does not repeat it.

    def test_board_off_withdraws_prepared_comments_without_marking_them_read(self):
        from imprint import config_schema
        tasks.comment(self.task, '@grimforge hold this', workspace='default')
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertTrue(self.prepared().exists())
        with patch('imprint.registry_files.apply_quietly'):
            config_schema.set_value('tasks.enabled', 'false')
            self.assertEqual(self.hook().stdout, '')
            tasks_tool.refresh_prompt_notices(client='claude-code')
            self.assertFalse(self.prepared().exists())
            self.assertEqual(tasks_tool.notices(client='claude-code'), '')
            config_schema.set_value('tasks.enabled', 'true')
            self.assertIn('hold this', tasks_tool.notices(client='claude-code'))

    def test_what_a_tool_reply_told_leaves_no_file_behind(self):
        tasks.comment(self.task, '@grimforge look here', workspace='default')
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertTrue(self.prepared().exists())
        self.assertIn('look here', tasks_tool.notices(client='claude-code'))
        self.assertFalse(self.prepared().exists())
        self.assertEqual(self.hook().stdout, '')

    def test_nothing_new_means_no_file_and_a_quiet_hook(self):
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertFalse(self.prepared().exists())
        for shell in (('sh',), ('sh', '-c'), ('bash', '-c')):
            for payload in (None, {'hook_event_name': 'UserPromptSubmit'}, {'session_id': '../../etc/passwd'}, 'not json'):
                with self.subTest(shell=shell, payload=payload):
                    done = self.hook(payload, shell)
                    self.assertEqual((done.returncode, done.stdout), (0, ''))

    def test_sourced_in_bash_or_sh_it_prints_once_and_a_long_prompt_costs_nothing(self):
        for shell in (('sh', '-c'), ('bash', '-c')):
            with self.subTest(shell=shell):
                tasks.comment(self.task, f'@grimforge via {shell[0]}', workspace='default')
                tasks_tool.refresh_prompt_notices(client='claude-code')
                long = {'session_id': CONVERSATION, 'hook_event_name': 'UserPromptSubmit', 'prompt': 'x' * 300_000}
                self.assertIn(f'via {shell[0]}', self.hook(long, shell).stdout)
                self.assertEqual(self.hook(long, shell).stdout, '')

    def _beside(self, module, name, when, other):
        """Patch ``module.name`` so that its first call in this thread that
        ``when`` accepts gives ``other``, in a thread of its own, the time to
        come between. Returns the patch and that thread."""
        real, here, arrived, done = getattr(module, name), threading.current_thread(), threading.Event(), threading.Event()

        def run():
            arrived.wait(slack(10))
            other()
            done.set()

        def call(*args, **kwargs):
            result = real(*args, **kwargs)
            if threading.current_thread() is here and not arrived.is_set() and when(*args):
                arrived.set()
                done.wait(0.5)
            return result
        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join, slack(10))
        return patch.object(module, name, call), thread

    def test_a_renewal_beside_a_reply_prepares_nothing_the_reply_tells(self):
        tasks.claim(self.task, actor=tasks_tool.actor('claude-code'), workspace='default')
        tasks.comment(self.task, 'Use the new rules', actor=tasks.USER, workspace='default')
        between, thread = self._beside(notices, 'gather', lambda *_: True, tasks_tool.refresh_prompt_notices)
        with between:
            told = tasks_tool.notices(client='claude-code')
        thread.join(slack(10))
        self.assertIn('Use the new rules', told)
        self.assertFalse(self.prepared().exists())

    def test_a_reply_beside_a_renewal_does_not_take_its_notice_for_printed(self):
        tasks.claim(self.task, actor=tasks_tool.actor('claude-code'), workspace='default')
        tasks.comment(self.task, 'Use the new rules', actor=tasks.USER, workspace='default')
        tasks_tool.refresh_prompt_notices()
        replies = []
        between, thread = self._beside(os, 'replace', lambda source, *_: str(source).endswith('.notice'),
                                       lambda: replies.append(tasks_tool.notices(client='claude-code')))
        with between:
            tasks_tool.refresh_prompt_notices()
        thread.join(slack(10))
        waiting = self.prepared().read_text() if self.prepared().exists() else ''
        self.assertEqual([('new rules' in text) for text in (replies[0], waiting)].count(True), 1, (replies, waiting))

    def test_another_server_of_the_conversation_is_waited_for_but_not_for_long(self):
        from imprint.queue_lock import _unlock, try_lock
        tasks.claim(self.task, actor=tasks_tool.actor('claude-code'), workspace='default')
        tasks.comment(self.task, 'Use the new rules', actor=tasks.USER, workspace='default')
        held = try_lock(notices.files(tasks_tool.session()).lock)
        self.addCleanup(os.close, held)
        replies = []
        with patch.object(notices, 'DECIDING_SECONDS', slack(10)):
            thread = threading.Thread(target=lambda: replies.append(tasks_tool.notices(client='claude-code')))
            thread.start()
            thread.join(0.3)
            self.assertEqual(replies, [])
            _unlock(held)
            thread.join(slack(10))
        self.assertIn('Use the new rules', replies[0])
        held_again = try_lock(notices.files(tasks_tool.session()).lock)
        self.addCleanup(os.close, held_again)
        with patch.object(notices, 'DECIDING_SECONDS', 0.05):
            self.assertEqual(tasks_tool.notices(client='claude-code'), '')

    def test_a_session_without_a_conversation_id_prepares_nothing(self):
        tasks.comment(self.task, 'for the holder', workspace='default')
        with patch.dict(os.environ, {'CLAUDE_CODE_SESSION_ID': ''}):
            tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertFalse((self.data / 'prompt-notices').exists() and any((self.data / 'prompt-notices').iterdir()))

    def test_files_that_ended_conversations_left_are_swept(self):
        folder = self.data / 'prompt-notices'
        folder.mkdir()
        # A release before ADR 0240 wrote <conversation>.json; those go the same way.
        old, older, fresh = (folder / 'ended-conversation.json', folder / 'ended-conversation.notice',
                             folder / 'other-conversation.notice')
        for path in (old, older, fresh):
            path.write_text('{}')
        for path in (old, older):
            os.utime(path, (time.time() - 3 * 86400,) * 2)
        with patch.dict(notices._swept, {'at': 0.0}):
            tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertEqual([p.name for p in folder.glob('*-conversation.*')], ['other-conversation.notice'])

    def test_after_a_tool_call_the_hook_answers_as_a_post_tool_use_hook(self):
        for shell in (('sh',), ('sh', '-c'), ('bash', '-c')):
            with self.subTest(shell=shell):
                tasks.comment(self.task, f'@grimforge mid-turn via {shell}', workspace='default')
                tasks_tool.refresh_prompt_notices(client='claude-code')
                done = self.hook(shell=shell, event='PostToolUse')
                context = json.loads(done.stdout)['hookSpecificOutput']
                self.assertEqual(context['hookEventName'], 'PostToolUse')
                self.assertIn('mid-turn', context['additionalContext'])
                self.assertEqual(self.hook(shell=shell, event='PostToolUse').stdout, '')
                self.assertEqual(self.hook(shell=shell, event='UserPromptSubmit').stdout, '')  # once, by either hook

    def test_an_unknown_event_prints_nothing(self):
        tasks.comment(self.task, '@grimforge hello', workspace='default')
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertEqual(self.hook(event='Stop').stdout, '')
        self.assertTrue(self.prepared().exists())

    def test_the_server_records_which_hook_told_it_and_when(self):
        told = []
        notices.register_provider('probe', lambda me, ws: notices.Section('Probe:', ['probe:1'], ['one']))
        notices.register_settler('probe', lambda keys, session, via, at, workspace=None: told.append((keys, via, at)) or keys)
        self.addCleanup(notices._providers.pop, 'probe', None)
        self.addCleanup(notices._settlers.pop, 'probe', None)
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertIn('one', self.hook(event='PostToolUse').stdout)
        notices._providers.pop('probe')
        tasks_tool.refresh_prompt_notices(client='claude-code')  # the server sees the hook took it
        [(keys, via, at)] = told
        self.assertEqual((keys, via), (['probe:1'], 'tool'))
        self.assertLess(abs(at - time.time()), 30)

    def test_a_comment_for_the_holder_pokes_its_conversation(self):
        tasks.claim(self.task, actor=tasks_tool.actor('claude-code'), workspace='default')
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertFalse(tasks_tool.poked())
        time.sleep(0.05)
        tasks.comment(self.task, 'Stop and check the tax table first', actor=tasks.USER, workspace='default')
        self.assertTrue((self.data / 'prompt-notices' / f'{CONVERSATION}.poke').exists())
        self.assertTrue(tasks_tool.poked())
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertFalse(tasks_tool.poked())
        self.assertIn('Stop and check the tax table', self.hook(event='PostToolUse').stdout)

    def test_poked_compares_the_poke_file_to_its_recorded_mtime(self):
        """A poke whose filesystem mtime sits ahead of wall clock (Windows/NTFS)
        must still look answered after refresh: compare file state to file state,
        never poke.st_mtime to time.time() (T-p93xa)."""
        poke = self.data / 'prompt-notices' / f'{CONVERSATION}.poke'
        tasks.claim(self.task, actor=tasks_tool.actor('claude-code'), workspace='default')
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertFalse(tasks_tool.poked())
        tasks.comment(self.task, 'Stop and check the tax table first', actor=tasks.USER, workspace='default')
        self.assertTrue(tasks_tool.poked())
        future = time.time() + 60
        os.utime(poke, (future, future))
        self.assertGreater(poke.stat().st_mtime, time.time())
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertFalse(tasks_tool.poked())
        self.assertGreater(poke.stat().st_mtime, time.time())  # wall clock still behind
        tasks.comment(self.task, 'And the shipping rates too', actor=tasks.USER, workspace='default')
        self.assertTrue(tasks_tool.poked())

    def test_holder_poke_cycle_with_coarse_mtime_fifty_times(self):
        """Force whole-second last-writes ahead of wall clock, as a coarse FS
        can, and the poke/refresh cycle must stay stable for 50 rounds."""
        poke = self.data / 'prompt-notices' / f'{CONVERSATION}.poke'
        tasks.claim(self.task, actor=tasks_tool.actor('claude-code'), workspace='default')
        # Monotonic coarse stamps so two rounds in the same wall-clock second
        # still change the poke's recorded state.
        base = math.ceil(time.time()) + 10
        for i in range(50):
            tasks_tool.refresh_prompt_notices(client='claude-code')
            self.assertFalse(tasks_tool.poked(), f'round {i}: still poked after refresh')
            tasks.comment(self.task, f'Coarse note {i}', actor=tasks.USER, workspace='default')
            self.assertTrue(tasks_tool.poked(), f'round {i}: poke not seen')
            os.utime(poke, (base + i, base + i))
            self.assertGreater(poke.stat().st_mtime, time.time())
            tasks_tool.refresh_prompt_notices(client='claude-code')
            self.assertFalse(tasks_tool.poked(), f'round {i}: future mtime still looks new')

    def test_a_stale_takeover_pokes_the_replaced_conversation(self):
        """ADR 0317: an idle session hears that its Stale claim was taken over on its person's next prompt."""
        tasks.claim(self.task, actor=tasks_tool.actor('claude-code'), workspace='default')
        tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertFalse(tasks_tool.poked())
        time.sleep(0.05)
        other = tasks.agent('conversation:other', name='quill', client='codex')
        with patch.object(time, 'time', return_value=time.time() + 121 * 60):
            tasks.claim(self.task, actor=other, workspace='default')
            self.assertTrue(tasks_tool.poked())
            tasks_tool.refresh_prompt_notices(client='claude-code')
        self.assertFalse(tasks_tool.poked())
        said = self.hook(event='UserPromptSubmit').stdout
        self.assertIn(f'took over your claim on {self.task}', said)
        self.assertEqual(self.hook(event='UserPromptSubmit').stdout, '')

    def test_codex_claim_and_hook_share_the_mcp_session_id(self):
        from fastmcp.server.middleware import MiddlewareContext
        from mcp.types import CallToolRequestParams, Implementation

        from imprint.server import _BoardNotice

        params = CallToolRequestParams.model_validate({
            'name': 'task_edit',
            '_meta': {'sessionId': CONVERSATION, 'threadId': 'different-thread-id'},
        })
        client = Implementation(name='codex-mcp-client', version='0.171.0')
        context = MiddlewareContext(
            message=params,
            fastmcp_context=SimpleNamespace(
                request_context=SimpleNamespace(meta=params.meta),
                session=SimpleNamespace(client_params=SimpleNamespace(client_info=client)),
            ),
        )

        async def claim(_):
            tasks.claim(self.task, actor=tasks_tool.actor('codex', 'default'), workspace='default')

        client_session.forget()
        self.addCleanup(client_session.forget)
        with patch.dict(os.environ):
            os.environ.pop('CLAUDE_CODE_SESSION_ID', None)
            os.environ.pop('IMPRINT_CLIENT_SESSION', None)
            asyncio.run(_BoardNotice().on_call_tool(context, claim))
            self.assertEqual(tasks.get(self.task, workspace='default')['holder']['session'],
                             f'conversation:{CONVERSATION}')
            tasks_tool.call_begins('codex-mcp-client', {'sessionId': 'different-session-id'}, 'tasks')
            self.assertEqual(tasks_tool.session(), f'conversation:{CONVERSATION}')  # the root thread's stays
            tasks.comment(self.task, 'Use the updated invoice rules', workspace='default')
            self.assertTrue(tasks_tool.poked())
            tasks_tool.refresh_prompt_notices(workspace='default')
            reply = json.loads(self.hook(event='PostToolUse').stdout)['hookSpecificOutput']
            self.assertIn('Use the updated invoice rules', reply['additionalContext'])
            self.assertEqual(self.hook(event='PostToolUse').stdout, '')

    @unittest.skipIf(os.name == 'nt', 'Git Bash timing is measured by hand (ADR 0212)')
    def test_the_hook_adds_well_under_100_ms(self):
        for event in ('UserPromptSubmit', 'PostToolUse'):
            with self.subTest(event=event):
                tasks.comment(self.task, '@grimforge quick', workspace='default')
                times = []
                for _ in range(5):
                    tasks_tool.refresh_prompt_notices(client='claude-code')
                    started = time.perf_counter()
                    self.hook(event=event)
                    times.append(time.perf_counter() - started)
                    tasks.comment(self.task, '@grimforge again', workspace='default')
                self.assertLess(sorted(times)[2], slack(0.1))


class ComposeTests(unittest.TestCase):
    def test_sections_fit_under_the_cap_or_say_where_the_rest_is(self):
        big = notices.Section('Messages:', ['msg:1'], ['x' * 5000], more='Messages: more in your inbox.')
        small = notices.Section('From the Imprint Board:', ['notified:1'], ['New comment'])
        keys, text = notices.compose([small, big, big], cap=8000)
        self.assertEqual(keys, ['notified:1', 'msg:1'])  # the third did not fit, so its key waits
        self.assertIn('Messages: more in your inbox.', text)
        self.assertLessEqual(len(text), 8000)

    def test_a_section_too_long_tells_its_first_lines_and_the_rest_wait(self):
        messages = notices.Section('Messages:', ['msg:1', 'msg:2', 'msg:3'], ['a' * 3000, 'b' * 2000, 'c' * 2000], more='More wait.')
        keys, text = notices.compose([messages], cap=6000)
        self.assertEqual((keys, text), (['msg:1', 'msg:2'], '\n'.join(['Messages:', 'a' * 3000, 'b' * 2000, 'More wait.'])))
        # Lines that share their keys are told together or not at all.
        shared = notices.Section('Messages:', ['msg:1', 'msg:2'], ['a' * 3000, 'b' * 2000, 'c' * 2000], more='More wait.')
        self.assertEqual(notices.compose([shared], cap=6000), ([], 'More wait.'))

    def test_keys_whose_prefix_has_no_handler_are_kept(self):
        seen = []
        notices.register_settler('known', lambda keys, session, via, at, workspace=None: seen.extend(keys) or keys)
        self.addCleanup(notices._settlers.pop, 'known', None)
        told = notices.settle(['known:1', 'stranger:2', 'no-prefix'], 'conversation:x', 'inbox')
        self.assertEqual((told, seen), (['known:1'], ['known:1']))
        with self.assertRaises(ValueError):
            notices.settle(['known:1'], 'conversation:x', 'carrier-pigeon')


if __name__ == '__main__':
    unittest.main()
