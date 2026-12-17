"""One device can leave Board work without changing a shared workspace."""
from unittest.mock import patch

from imprint import board_device, config_schema, config_simple, registry, tasks, tasks_tool
from imprint.dispatch import status
from test_task_platform import BoardCase


class DeviceSwitch(BoardCase):
    def setUp(self):
        super().setUp()
        # Never discover a contributor's client profiles.
        clients = patch("imprint.registry_files.apply_quietly")
        self.apply_files = clients.start()
        self.addCleanup(clients.stop)

    def test_simple_and_advanced_change_one_local_setting(self):
        self.assertTrue(board_device.enabled())
        config_simple.apply("board-work", on=False)
        self.assertFalse(board_device.enabled())
        self.apply_files.assert_called_once()
        config_schema.set_value("tasks.enabled", "true")
        self.assertTrue(board_device.enabled())

    def test_client_skills_are_filtered_without_changing_the_registry(self):
        before = {item["name"] for item in registry.active("skill")}
        self.assertLessEqual(board_device.SKILLS, before)
        config_simple.apply("board-work", on=False)
        self.assertEqual({item["name"] for item in registry.active("skill")}, before - board_device.SKILLS)
        config_simple.apply("board-work", on=True)
        self.assertEqual({item["name"] for item in registry.active("skill")}, before)

    def test_off_refuses_dispatch_and_skips_board_notices_and_renewal(self):
        config_simple.apply("board-work", on=False)
        with self.assertRaisesRegex(ValueError, "Board work is off"):
            status.set_roles("work", ["work"])
        with patch.object(tasks_tool, "board_exists") as exists, patch.object(tasks, "renew") as renew:
            self.assertIsNone(tasks_tool._board_section({}, "work"))
            self.assertEqual(tasks_tool.session_start("", "work", "session", "project"), "")
            self.assertEqual(tasks_tool.renew_now(), 0)
            exists.assert_not_called()
            renew.assert_not_called()

    def test_incoming_status_never_controls_this_switch_or_hides_a_second_match(self):
        from imprint import tasks_api
        from test_task_platform import LINUX, on
        mac = {'os': 'macos', 'arch': 'arm64', 'name': 'Studio'}
        task = tasks.create('Sign', project='shop', platform='macos-arm64')['id']
        with on(LINUX):
            self.publish('d13f406e', {**mac, 'board': False})
            self.assertTrue(board_device.enabled())
            self.assertIn('Board work is off', tasks_tool.read('get', task=task))
            self.assertTrue(tasks_api.details(task)['task']['platform_board_off'])
            tasks.announce_dispatching('d13f406e', 'Studio', True, roles=['review'])
            self.assertFalse(tasks.dispatching()[0]['on'])
            self.publish('d13f406f', {**mac, 'name': 'Laptop'})
            self.assertNotIn('Board work is off', tasks_tool.read('get', task=task))
            self.assertTrue(tasks.platform_served('macos-arm64'))

    def test_workspaces_keep_syncing_while_off_and_interactive_claims_are_left_alone(self):
        from imprint import client_session
        from test_task_platform import WINDOWS, on
        task = tasks.create("Build", project="shop", acceptance=["runs"], status="ready")["id"]
        me = tasks.agent("conversation:worker", name="anvil", client="codex")
        tasks.claim(task, actor=me)
        with on(WINDOWS), patch('imprint.wsl_paths.distributions', return_value=['Ubuntu']):
            config_simple.apply("board-work", on=False)
            [published] = tasks.device_platforms()
            self.assertTrue(published['wsl'])
            self.assertFalse(published['board'])
            self.assertFalse(tasks.platform_served('linux'))
            with patch.object(client_session, 'served', return_value=['worker']), patch.object(tasks, 'renew') as renew:
                tasks_tool.renew_now()
                renew.assert_not_called()
            self.assertEqual(tasks.get(task)['holder']['session'], me['session'])
            for source, target in [('default', 'work'), ('work', 'default')]:
                change = tasks.create('From ' + source, project='shop', workspace=source)
                records = tasks.sync_export(list(tasks.sync_manifest(source)), source)
                tasks.sync_import(records, target)
                self.assertEqual(tasks.get(change['id'], workspace=target)['title'], change['title'])
            config_simple.apply('board-work', on=True)
            self.assertTrue(tasks.platform_served('linux'))
            self.assertTrue(all(d.get('board', True) for d in tasks.device_platforms()))

    def test_task_rows_and_notifications_wait_but_permission_requests_remain(self):
        from imprint import needs_you, tasks_api, ui_mode
        task = tasks.create("Review", project="shop")
        tasks.comment(task['id'], 'Hello', to=['user'], actor=tasks.agent('conversation:worker', name='anvil'))
        self.assertTrue(tasks_api.inbox()['comments'])
        config_simple.apply('board-work', on=False)
        self.assertFalse(ui_mode.state()['board'])
        self.assertFalse(tasks_api.inbox()['comments'])
        forge = next(group for group in config_simple.catalog() if group['id'] == 'agents')
        self.assertEqual([row['id'] for row in forge['items']], ['board-work'])
        with patch.object(needs_you, '_workspace_requests', return_value=[needs_you._row('workspace', 'approve', None, 'Work', 'Approve it.', 1, 'default')]):
            self.assertEqual([row['id'] for row in needs_you.rows()['rows']], ['approve'])
        config_simple.apply('board-work', on=True)
        self.assertTrue(tasks_api.inbox()['comments'])

    def test_an_undelivered_notice_cannot_be_printed_by_the_shell_after_switch_off(self):
        from imprint import notices
        found = notices.files("conversation:worker-0001")
        notices.write(found, ["notified:key"], "From the Istaryo Board: a comment")
        self.assertTrue(found.notice.exists())
        config_simple.apply('board-work', on=False)
        self.assertFalse(found.notice.exists())
        self.assertFalse(found.keys.exists())
        self.assertTrue(found.poke.exists())
