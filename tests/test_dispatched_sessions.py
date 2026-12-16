"""What a Dispatched Grok or OpenCode run said outlives its temp folder (ADR 0464)."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from client_sessions import WORK, GrokSession, OpenCodeStore

from imprint import agent_activity, cli_conversations, dispatched_sessions, hook_entry
from imprint.dispatch import dispatched, run_temp
from imprint.tasks import work

RUN = '0123456789ab'
CONVERSATION = '5c1d2e3f-0a1b-4c2d-8e3f-112233445566'


class DispatchedSessionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for patcher in (patch.dict(os.environ, {'IMPRINT_DATA_DIR': str(self.root / 'data')}),
                        patch.object(run_temp.Path, 'home', return_value=self.root / 'home')):
            patcher.start()
            self.addCleanup(patcher.stop)
        (self.root / 'data').mkdir()
        agent_activity.close()
        self.addCleanup(agent_activity.close)
        self.temp = self.root / 'home' / '.imprint' / 'tmp' / RUN

    def run_of(self, client, **given):
        return {'id': RUN, 'client': client, 'conversation': CONVERSATION, 'workspace': 'work', 'worktree': f'{WORK}/w', 'distro': None, **given}

    def kept(self, client, **given):
        """What keeping a run's conversation gave, and the learner it started."""
        with patch.object(hook_entry, 'learn_later') as learn:
            path = dispatched_sessions.keep(self.run_of(client, **given))
        return path, learn

    def test_each_clients_conversation_is_exported_recorded_and_learned(self):
        GrokSession(self.temp / '.grok', session=CONVERSATION, store='daemon/run/istaryo/sessions')
        OpenCodeStore(self.temp / '.opencode' / 'data' / 'opencode').show(session='ses_5c1d2e3f0a1b4c2d8e3f112233445566')
        for client, source in (('grok', 'conversation/5c1d2e3f'), ('opencode', 'conversation/ses_5c1d2e3f0a1b4c2d8e3f112233445566')):
            with self.subTest(client):
                path, learn = self.kept(client)
                learn.assert_called_once_with(str(path), IMPRINT_WORKSPACE='work')
                [recorded] = agent_activity.transcripts([CONVERSATION])
                self.assertEqual((recorded['path'], recorded['client']), (str(path), client))
                self.assertEqual(cli_conversations.identify(str(path))[0], source)
                self.assertEqual(work._conversation({'session': f'conversation:{CONVERSATION}', 'client': client}), source)
                shutil.rmtree(self.temp / ('.grok' if client == 'grok' else '.opencode'))
                self.assertIn('both: sleep', path.read_text(encoding='utf-8'))

    def test_a_run_without_a_conversation_there_starts_no_learner(self):
        self.temp.mkdir(parents=True)
        for client in ('grok', 'opencode', 'claude-code', 'codex'):
            path, learn = self.kept(client)
            self.assertIsNone(path)
            learn.assert_not_called()

    def test_a_distributions_folder_is_read_from_windows_and_its_paths_stay_its_own(self):
        seen = []
        with patch.object(run_temp, 'path', return_value=f'/home/person/.imprint/tmp/{RUN}') as place, \
                patch.object(dispatched_sessions, '_export', side_effect=lambda client, name, temp: seen.append(str(temp)) or Path('/kept.jsonl')):
            _, learn = self.kept('grok', distro='Ubuntu')
        place.assert_called_once_with(RUN, 'Ubuntu')
        self.assertEqual(seen, [rf'\\wsl.localhost\Ubuntu\home\person\.imprint\tmp\{RUN}'])
        self.assertEqual(learn.call_args.kwargs, {'IMPRINT_WORKSPACE': 'work', 'IMPRINT_WSL_DISTRO': 'Ubuntu'})

    def test_a_conversation_that_cannot_be_kept_does_not_keep_the_run_from_ending(self):
        with patch.object(dispatched_sessions, 'keep', side_effect=OSError('gone')), patch('sys.stderr'):
            dispatched._keep_conversation(self.run_of('grok'))


class LearnerTests(unittest.TestCase):
    def test_the_learner_works_in_the_runs_workspace_without_its_marker(self):
        with patch.object(hook_entry.subprocess, 'Popen') as popen, \
                patch.dict(os.environ, {'IMPRINT_WORKSPACE': 'default', 'IMPRINT_DISPATCH_RUN': RUN}):
            hook_entry.learn_later('/kept.jsonl', IMPRINT_WORKSPACE='work')
        environment = popen.call_args.kwargs['env']
        self.assertEqual((environment['IMPRINT_WORKSPACE'], environment.get('IMPRINT_DISPATCH_RUN')), ('work', None))


if __name__ == '__main__':
    unittest.main()
