"""One device can leave Board work without changing a shared workspace."""
from unittest.mock import patch

from imprint import board_device, config_schema, config_simple, registry, tasks, tasks_tool
from imprint.dispatch import status
from test_task_platform import BoardCase


class DeviceSwitch(BoardCase):
    def test_simple_and_advanced_change_one_local_setting(self):
        self.assertTrue(board_device.enabled())
        config_simple.apply("board-work", on=False)
        self.assertFalse(board_device.enabled())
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
