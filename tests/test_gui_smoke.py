"""Run a real Tk window where a display is available; no WARP traffic."""
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app_manager import AppManager


class GuiSmokeTests(unittest.TestCase):
    def test_manager_window_and_callbacks(self):
        try:
            root = tk.Tk()
        except tk.TclError as error:
            self.skipTest("Tk display unavailable: " + str(error))
        root.withdraw()
        try:
            with tempfile.TemporaryDirectory() as directory:
                launch, stop = Mock(), Mock()
                manager = AppManager(root, config_path=Path(directory) / "config.json",
                                     launch=launch, stop=stop)
                manager.store.save({"Example": "example.exe --flag"})
                manager.open()
                root.update()
                self.assertTrue(manager.win.winfo_exists())
                item = manager.saved_tree.get_children()[0]
                manager.saved_tree.selection_set(item)
                manager._launch()
                launch.assert_called_once_with("example.exe --flag")
                token = object()
                manager.update_active([(token, "Example", 42, "Proxy", 12)])
                manager.active_tree.selection_set(manager.active_tree.get_children()[0])
                with patch("app_manager.messagebox.askyesno", return_value=True):
                    manager._stop()
                stop.assert_called_once_with(token)
                self.assertTrue(manager.hide())
                root.update()
                self.assertEqual(manager.win.state(), "withdrawn")
                manager.open()
                root.update()
                self.assertEqual(manager.win.state(), "normal")
        finally:
            root.destroy()
