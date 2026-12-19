import unittest
from unittest.mock import Mock, patch

from app_manager import AppManager


class AppManagerTests(unittest.TestCase):
    def setUp(self):
        self.launch = Mock()
        self.stop = Mock()
        self.manager = AppManager(None, config_path="config.json",
                                  launch=self.launch, stop=self.stop)

    def test_explicit_launch_passes_saved_command_unchanged(self):
        command = '"C:\\Program Files\\Example.exe" --flag'
        self.manager.profiles = {"Example": command}
        self.manager._selected_name = Mock(return_value="Example")
        self.launch.assert_not_called()
        self.manager._launch()
        self.launch.assert_called_once_with(command)

    def test_snapshot_without_open_window_does_not_stop_process(self):
        token = object()
        row = (token, "Example", 42, "Proxy", 2)
        self.manager.update_active([row])
        self.assertEqual(self.manager.active, [row])
        self.stop.assert_not_called()

    @patch("app_manager.messagebox.askyesno", side_effect=[False, True])
    def test_stop_requires_confirmation_and_targets_token(self, _confirm):
        token = object()
        self.manager.active_tree = Mock()
        self.manager.active_tree.selection.return_value = ("row",)
        self.manager.active = [(token, "Example", 42, "Proxy", 2)]
        self.manager.token_to_id = {token: "row"}
        self.manager._stop()
        self.stop.assert_not_called()
        self.manager._stop()
        self.stop.assert_called_once_with(token)

    def test_hide_waits_until_dialog_grab_released(self):
        self.manager.win = Mock()
        self.manager.win.grab_current.side_effect = [Mock(), None]
        self.assertFalse(self.manager.hide())
        self.manager.win.withdraw.assert_not_called()
        self.assertTrue(self.manager.hide())
        self.manager.win.withdraw.assert_called_once_with()
