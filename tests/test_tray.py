import unittest
from unittest.mock import Mock, patch

import tray


class TrayTest(unittest.TestCase):
    def setUp(self):
        self.tray = tray.Tray("icon.ico", "EWP")

    def test_non_windows_never_creates_native_window(self):
        with patch.object(tray.sys, "platform", "linux"), patch.object(tray, "_WindowsTray") as native:
            self.assertFalse(self.tray.show())
            native.assert_not_called()

    def test_failed_add_closes_native_window(self):
        with patch.object(tray.sys, "platform", "win32"), patch.object(tray, "_WindowsTray") as native:
            native.return_value.add.return_value = False
            self.assertFalse(self.tray.show())
            native.return_value.close.assert_called_once()

    def test_events_are_delivered_once(self):
        with patch.object(tray.sys, "platform", "win32"), patch.object(tray, "_WindowsTray") as native:
            self.assertTrue(self.tray.show())
            emit = native.call_args.args[2]
            emit("show")
            emit("quit")
            self.assertEqual(self.tray.poll(), ("show", "quit"))
            self.assertEqual(self.tray.poll(), ())
            self.tray.close()
            self.tray.close()
            native.return_value.close.assert_called_once()


class NativeEventTest(unittest.TestCase):
    def setUp(self):
        self.native = tray._WindowsTray.__new__(tray._WindowsTray)
        self.native.data = tray._NotifyIcon(id=1)
        self.native.taskbar_created = 0xC012
        self.native.added = True
        self.native.emit = Mock()
        self.native.notify = Mock(return_value=True)
        self.native.def_proc = Mock(return_value=37)

    def test_keyboard_activate(self):
        n = self.native
        self.assertEqual(n._window_proc(1, n.CALLBACK, 0, (1 << 16) | n.NIN_KEYSELECT), 0)
        n.emit.assert_called_once_with("show")

    def test_explorer_restart_reinstalls_icon(self):
        n = self.native
        self.assertEqual(n._window_proc(1, n.taskbar_created, 0, 0), 0)
        self.assertTrue(n.added)
        self.assertEqual([x.args[0] for x in n.notify.call_args_list], [0, 4])
        n.emit.assert_not_called()

    def test_explorer_restart_failure_reports_unavailable(self):
        n = self.native
        n.notify.return_value = False
        n._window_proc(1, n.taskbar_created, 0, 0)
        self.assertFalse(n.added)
        n.emit.assert_called_once_with("unavailable")
