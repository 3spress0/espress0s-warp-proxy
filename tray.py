"""Windows notification-area icon. Tk's main loop dispatches the native messages."""

import ctypes as C
from ctypes import wintypes as W
from collections import deque
import sys


class Tray:
    def __init__(self, icon_path, title):
        self.icon_path, self.title = str(icon_path), title
        self._native = None
        self._events = deque()

    def show(self):
        """Install the icon before the caller hides its window."""
        if self._native is not None:
            return self._native.add()
        if sys.platform != "win32":
            return False
        try:
            self._native = _WindowsTray(self.icon_path, self.title, self._events.append)
            if self._native.add():
                return True
        except (OSError, AttributeError):
            pass
        self.close()
        return False

    def poll(self):
        events = tuple(self._events)
        self._events.clear()
        return events

    def close(self):
        if self._native is not None:
            self._native.close()
            self._native = None
        self._events.clear()


class _NotifyIcon(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("window", W.HWND), ("id", W.UINT),
        ("flags", W.UINT), ("message", W.UINT), ("icon", W.HICON),
        ("tip", W.WCHAR * 128), ("state", W.DWORD), ("state_mask", W.DWORD),
        ("info", W.WCHAR * 256), ("version", W.UINT), ("info_title", W.WCHAR * 64),
        ("info_flags", W.DWORD), ("guid", C.c_byte * 16), ("balloon_icon", W.HICON),
    ]


class _WindowsTray:
    CALLBACK = 0x8001  # WM_APP + 1
    NIM_ADD, NIM_DELETE, NIM_SETVERSION = 0, 2, 4
    WM_CONTEXTMENU = 0x007B
    NIN_SELECT, NIN_KEYSELECT = 0x0400, 0x0401

    def __init__(self, icon_path, title, emit):
        u = C.WinDLL("user32", use_last_error=True)
        s = C.WinDLL("shell32", use_last_error=True)
        k = C.WinDLL("kernel32", use_last_error=True)
        self.emit, self.added = emit, False
        result = C.c_ssize_t
        wndproc = C.WINFUNCTYPE(result, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

        class WindowClass(C.Structure):
            _fields_ = [
                ("style", W.UINT), ("proc", wndproc), ("cls_extra", C.c_int),
                ("wnd_extra", C.c_int), ("instance", W.HINSTANCE), ("icon", W.HICON),
                ("cursor", W.HANDLE), ("background", W.HBRUSH),
                ("menu", W.LPCWSTR), ("name", W.LPCWSTR),
            ]

        def api(dll, name, returns, *args):
            fn = getattr(dll, name)
            fn.restype = returns
            fn.argtypes = args
            return fn

        self.def_proc = api(u, "DefWindowProcW", result, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        self.notify = api(s, "Shell_NotifyIconW", W.BOOL, W.DWORD, C.POINTER(_NotifyIcon))
        self.destroy_window = api(u, "DestroyWindow", W.BOOL, W.HWND)
        self.destroy_icon = api(u, "DestroyIcon", W.BOOL, W.HICON)
        self.unregister = api(u, "UnregisterClassW", W.BOOL, W.LPCWSTR, W.HINSTANCE)
        self.create_menu = api(u, "CreatePopupMenu", W.HMENU)
        self.append_menu = api(u, "AppendMenuW", W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
        self.track_menu = api(u, "TrackPopupMenu", W.BOOL, W.HMENU, W.UINT, C.c_int, C.c_int,
                              C.c_int, W.HWND, C.c_void_p)
        self.destroy_menu = api(u, "DestroyMenu", W.BOOL, W.HMENU)
        self.foreground = api(u, "SetForegroundWindow", W.BOOL, W.HWND)
        self.post = api(u, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
        self.get_cursor = api(u, "GetCursorPos", W.BOOL, C.POINTER(W.POINT))

        self.instance = api(k, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)(None)
        self.taskbar_created = api(u, "RegisterWindowMessageW", W.UINT, W.LPCWSTR)("TaskbarCreated")
        self.name = f"EwpTrayWindow_{id(self):x}"
        self.proc = wndproc(self._window_proc)
        cls = WindowClass(proc=self.proc, instance=self.instance, name=self.name)
        register = api(u, "RegisterClassW", W.ATOM, C.POINTER(WindowClass))
        create = api(u, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
                     C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p)
        load = api(u, "LoadImageW", W.HANDLE, W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT)
        self.data = _NotifyIcon()
        if not register(C.byref(cls)):
            raise C.WinError(C.get_last_error())
        self.data.window = create(0, self.name, title, 0, 0, 0, 0, 0, None, None, self.instance, None)
        if not self.data.window:
            self.close()
            raise OSError("Could not create tray message window")
        self.data.icon = load(None, icon_path, 1, 0, 0, 0x10 | 0x40)  # IMAGE_ICON, LR_LOADFROMFILE | LR_DEFAULTSIZE
        if not self.data.icon:
            self.close()
            raise OSError("Could not load tray icon")
        self.data.size = C.sizeof(self.data)
        self.data.id = 1
        self.data.flags = 0x01 | 0x02 | 0x04 | 0x80  # NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        self.data.message = self.CALLBACK
        self.data.tip = title.encode("utf-16-le")[:254].decode("utf-16-le", errors="ignore")

    def add(self):
        if self.added:
            return True
        if not self.notify(self.NIM_ADD, C.byref(self.data)):
            return False
        self.added = True
        self.data.version = 4
        if self.notify(self.NIM_SETVERSION, C.byref(self.data)):
            return True
        self.notify(self.NIM_DELETE, C.byref(self.data))
        self.added = False
        return False

    def _window_proc(self, hwnd, message, wparam, lparam):
        if message == self.CALLBACK and (lparam >> 16) & 0xFFFF == self.data.id:
            event = lparam & 0xFFFF
            if event in (self.NIN_SELECT, self.NIN_KEYSELECT, 0x0203):  # WM_LBUTTONDBLCLK
                self.emit("show")
            elif event == self.WM_CONTEXTMENU:
                self._menu(hwnd, C.c_short(wparam & 0xFFFF).value, C.c_short((wparam >> 16) & 0xFFFF).value)
            return 0
        if self.taskbar_created and message == self.taskbar_created and self.added:
            self.added = False
            if not self.add():
                self.emit("unavailable")
            return 0
        return self.def_proc(hwnd, message, wparam, lparam)

    def _menu(self, hwnd, x, y):
        if (x, y) == (-1, -1):
            point = W.POINT()
            self.get_cursor(C.byref(point))
            x, y = point.x, point.y
        menu = self.create_menu()
        if not menu:
            self.emit("show")
            return
        try:
            if not (self.append_menu(menu, 0, 1, "Show EWP") and self.append_menu(menu, 0, 2, "Quit EWP")):
                self.emit("show")
                return
            self.foreground(hwnd)
            selected = self.track_menu(menu, 0x182, x, y, 0, hwnd, None)
            self.post(hwnd, 0, 0, 0)  # WM_NULL lets the popup dismiss correctly next time
            if selected in (1, 2):
                self.emit("show" if selected == 1 else "quit")
            else:
                self.notify(3, C.byref(self.data))  # NIM_SETFOCUS
        finally:
            self.destroy_menu(menu)

    def close(self):
        if self.added:
            self.notify(self.NIM_DELETE, C.byref(self.data))
            self.added = False
        if self.data.window:
            self.destroy_window(self.data.window)
            self.data.window = None
        if self.data.icon:
            self.destroy_icon(self.data.icon)
            self.data.icon = None
        self.unregister(self.name, self.instance)
