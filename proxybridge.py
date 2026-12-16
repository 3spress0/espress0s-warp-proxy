import ctypes
import os
import struct
import threading
import time
from ctypes import wintypes


PB_SERVICE_NAME = "ProxyBridgeSvc"
PB_PIPE_CTL = r"\\.\pipe\ProxyBridgeCtl"
PB_PIPE_EVT = r"\\.\pipe\ProxyBridgeEvt"
PB_PROTO_VERSION = 6
PB_MSG_MAX = 64 * 1024

PBOP_HELLO = 1
PBOP_ADD_PROXY = 2
PBOP_EDIT_PROXY = 3
PBOP_DELETE_PROXY = 4
PBOP_ADD_RULE = 6
PBOP_DELETE_RULE = 9
PBOP_START = 15
PBOP_STOP = 16

PBEVT_LOG = 1
PBEVT_CONN = 2

GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
SECURITY_SQOS_PRESENT = 0x00100000
SECURITY_IDENTIFICATION = 0x00010000
PIPE_READMODE_MESSAGE = 0x00000002
ERROR_FILE_NOT_FOUND = 2
ERROR_ACCESS_DENIED = 5
ERROR_BAD_PIPE = 230
ERROR_PIPE_BUSY = 231
ERROR_BROKEN_PIPE = 109
ERROR_NO_DATA = 232
ERROR_PIPE_NOT_CONNECTED = 233
ERROR_MORE_DATA = 234
ERROR_OPERATION_ABORTED = 995
SC_MANAGER_CONNECT = 0x0001
SERVICE_QUERY_STATUS = 0x0004
SERVICE_START = 0x0010
SC_STATUS_PROCESS_INFO = 0
SERVICE_RUNNING = 4
SERVICE_START_PENDING = 2


class ProxyBridgeError(RuntimeError):
    pass


class ProxyBridgeNotInstalled(ProxyBridgeError):
    pass


def _pack_string(value):
    if value is None:
        return struct.pack("<I", 0xFFFFFFFF)
    data = value.encode("utf-8")
    if len(data) > 32768:
        raise ValueError("ProxyBridge string exceeds 32768 bytes")
    return struct.pack("<I", len(data)) + data


def _pack_u32(value):
    return struct.pack("<I", value)


def _read_string(data, offset):
    if offset + 4 > len(data):
        raise ValueError("Incomplete ProxyBridge string")
    size = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    if size == 0xFFFFFFFF:
        return None, offset
    if size > 32768 or offset + size > len(data):
        raise ValueError("Invalid ProxyBridge string length")
    return data[offset:offset + size].decode("utf-8", errors="replace"), offset + size


def _uint_response(data):
    if len(data) < 4:
        raise ProxyBridgeError("ProxyBridge returned an incomplete response")
    return struct.unpack_from("<I", data)[0]


class _ServiceStatusProcess(ctypes.Structure):
    _fields_ = [
        ("dwServiceType", wintypes.DWORD),
        ("dwCurrentState", wintypes.DWORD),
        ("dwControlsAccepted", wintypes.DWORD),
        ("dwWin32ExitCode", wintypes.DWORD),
        ("dwServiceSpecificExitCode", wintypes.DWORD),
        ("dwCheckPoint", wintypes.DWORD),
        ("dwWaitHint", wintypes.DWORD),
        ("dwProcessId", wintypes.DWORD),
        ("dwServiceFlags", wintypes.DWORD),
    ]


class ProxyBridgeClient:
    def __init__(self, log=None):
        self.log = log or (lambda message: None)
        self._kernel32 = None
        self._advapi32 = None
        self._ctl = None
        self._evt = None
        self._service_process_id = None
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._reader = None
        self.config_id = None
        self.proxy_port = None
        self.rules = {}
        self.started = False

    @property
    def connected(self):
        return self._ctl is not None and self._evt is not None and not self._closed.is_set()

    def _load_apis(self):
        if os.name != "nt":
            raise ProxyBridgeError("ProxyBridge routing is only available on Windows")
        if self._kernel32 is not None:
            return

        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        k = self._kernel32
        a = self._advapi32

        k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k.CreateFileW.restype = wintypes.HANDLE
        k.SetNamedPipeHandleState.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD),
                                              ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD)]
        k.SetNamedPipeHandleState.restype = wintypes.BOOL
        k.GetNamedPipeServerProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
        k.GetNamedPipeServerProcessId.restype = wintypes.BOOL
        k.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD,
                                ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        k.WriteFile.restype = wintypes.BOOL
        k.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                               ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        k.ReadFile.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL
        k.CancelIoEx.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
        k.CancelIoEx.restype = wintypes.BOOL

        a.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        a.OpenSCManagerW.restype = wintypes.HANDLE
        a.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
        a.OpenServiceW.restype = wintypes.HANDLE
        a.QueryServiceStatusEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPBYTE,
                                           wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        a.QueryServiceStatusEx.restype = wintypes.BOOL
        a.StartServiceW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.LPCWSTR)]
        a.StartServiceW.restype = wintypes.BOOL
        a.CloseServiceHandle.argtypes = [wintypes.HANDLE]
        a.CloseServiceHandle.restype = wintypes.BOOL

    def _error(self, operation, code=None):
        code = ctypes.get_last_error() if code is None else code
        if code == ERROR_FILE_NOT_FOUND:
            reason = "ProxyBridge is not installed or its service is unavailable"
        elif code == ERROR_ACCESS_DENIED:
            reason = 'This Windows account is not authorized to use ProxyBridgeSvc. Sign out and back in after installing ProxyBridge, or add the account to "ProxyBridge Users".'
        elif code == ERROR_PIPE_BUSY:
            reason = "ProxyBridge is already being controlled by its GUI or another client. Close ProxyBridge.exe and retry."
        elif code in (ERROR_BROKEN_PIPE, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED):
            reason = "The ProxyBridge service disconnected"
        else:
            reason = ctypes.FormatError(code).strip() or "Unknown Windows error"
        return ProxyBridgeError(f"{operation} failed ({code}): {reason}")

    def _query_service_pid(self):
        a = self._advapi32
        scm = a.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
        if not scm:
            raise self._error("OpenSCManager")
        service = None
        try:
            service = a.OpenServiceW(scm, PB_SERVICE_NAME, SERVICE_QUERY_STATUS | SERVICE_START)
            if not service:
                code = ctypes.get_last_error()
                if code == 1060:
                    raise ProxyBridgeNotInstalled("ProxyBridge is not installed. Install the official Windows release first.")
                raise self._error("OpenService", code)

            status = _ServiceStatusProcess()
            needed = wintypes.DWORD()
            if not a.QueryServiceStatusEx(service, SC_STATUS_PROCESS_INFO, ctypes.byref(status),
                                          ctypes.sizeof(status), ctypes.byref(needed)):
                raise self._error("QueryServiceStatusEx")

            if status.dwCurrentState != SERVICE_RUNNING:
                if not a.StartServiceW(service, 0, None):
                    code = ctypes.get_last_error()
                    if code != 1056:
                        raise self._error("StartService", code)
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    if not a.QueryServiceStatusEx(service, SC_STATUS_PROCESS_INFO, ctypes.byref(status),
                                                  ctypes.sizeof(status), ctypes.byref(needed)):
                        raise self._error("QueryServiceStatusEx")
                    if status.dwCurrentState == SERVICE_RUNNING:
                        break
                    time.sleep(0.1)
            if status.dwCurrentState != SERVICE_RUNNING or not status.dwProcessId:
                raise ProxyBridgeError("ProxyBridgeSvc did not reach the running state")
            return int(status.dwProcessId)
        finally:
            if service:
                a.CloseServiceHandle(service)
            a.CloseServiceHandle(scm)

    def _open_pipe(self, name, access):
        invalid = ctypes.c_void_p(-1).value
        for attempt in range(20):
            handle = self._kernel32.CreateFileW(
                name, access, 0, None, OPEN_EXISTING,
                SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, None
            )
            if handle != invalid and handle is not None:
                return handle
            code = ctypes.get_last_error()
            if code not in (ERROR_FILE_NOT_FOUND, ERROR_PIPE_BUSY) or attempt == 19:
                raise self._error("Open " + name, code)
            time.sleep(0.1)

    def _verify_pipe(self, handle):
        pid = wintypes.ULONG()
        if not self._kernel32.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)):
            raise self._error("GetNamedPipeServerProcessId")
        if int(pid.value) != self._service_process_id:
            raise ProxyBridgeError("Named pipe server does not match the ProxyBridgeSvc Windows service")
        mode = wintypes.DWORD(PIPE_READMODE_MESSAGE)
        if not self._kernel32.SetNamedPipeHandleState(handle, ctypes.byref(mode), None, None):
            raise self._error("SetNamedPipeHandleState")

    def connect(self):
        if self.connected:
            return
        self._load_apis()
        if self._ctl is not None or self._evt is not None:
            self._close_handles()
        self.config_id = None
        self.proxy_port = None
        self.rules.clear()
        self.started = False
        self._closed.clear()
        self._service_process_id = self._query_service_pid()
        try:
            self._ctl = self._open_pipe(PB_PIPE_CTL, GENERIC_READ | GENERIC_WRITE)
            self._verify_pipe(self._ctl)
            self._evt = self._open_pipe(PB_PIPE_EVT, GENERIC_READ)
            self._verify_pipe(self._evt)
            version = _uint_response(self._exchange(_pack_u32(PBOP_HELLO)))
            if version != PB_PROTO_VERSION:
                raise ProxyBridgeError(
                    f"ProxyBridge protocol mismatch: EWP supports version {PB_PROTO_VERSION}, "
                    f"installed service reports {version}. Update EWP or ProxyBridge."
                )
            self._reader = threading.Thread(target=self._read_events, name="ProxyBridge events", daemon=True)
            self._reader.start()
            self.log("Connected to ProxyBridgeSvc (protocol " + str(version) + ")")
        except Exception:
            self._close_handles()
            raise

    def _exchange(self, request):
        if self._ctl is None or self._closed.is_set():
            raise ProxyBridgeError("Not connected to ProxyBridgeSvc")
        with self._lock:
            request_buffer = ctypes.create_string_buffer(request)
            written = wintypes.DWORD()
            if not self._kernel32.WriteFile(self._ctl, request_buffer, len(request), ctypes.byref(written), None):
                raise self._error("WriteFile ProxyBridgeCtl")
            if written.value != len(request):
                raise ProxyBridgeError("ProxyBridge control pipe accepted an incomplete request")
            buffer = ctypes.create_string_buffer(PB_MSG_MAX)
            received = wintypes.DWORD()
            if not self._kernel32.ReadFile(self._ctl, buffer, PB_MSG_MAX, ctypes.byref(received), None):
                raise self._error("ReadFile ProxyBridgeCtl")
            return buffer.raw[:received.value]

    def _read_events(self):
        while not self._closed.is_set() and self._evt is not None:
            buffer = ctypes.create_string_buffer(PB_MSG_MAX)
            received = wintypes.DWORD()
            if not self._kernel32.ReadFile(self._evt, buffer, PB_MSG_MAX, ctypes.byref(received), None):
                code = ctypes.get_last_error()
                if not self._closed.is_set() and code not in (ERROR_OPERATION_ABORTED, ERROR_BROKEN_PIPE,
                                                               ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED):
                    self.log("ProxyBridge event pipe failed: " + str(code))
                if not self._closed.is_set():
                    self._closed.set()
                break
            data = buffer.raw[:received.value]
            if len(data) < 4:
                continue
            event_type = struct.unpack_from("<I", data)[0]
            try:
                if event_type == PBEVT_LOG:
                    message, _ = _read_string(data, 4)
                    if message:
                        self.log("ProxyBridge: " + message)
                elif event_type == PBEVT_CONN:
                    process, offset = _read_string(data, 4)
                    if offset + 4 > len(data):
                        continue
                    pid = struct.unpack_from("<I", data, offset)[0]
                    target, offset = _read_string(data, offset + 4)
                    if offset + 4 > len(data):
                        continue
                    port = struct.unpack_from("<I", data, offset)[0]
                    detail, _ = _read_string(data, offset + 4)
                    self.log(f"ProxyBridge connection: {process} ({pid}) -> {target}:{port} {detail or ''}".strip())
            except (ValueError, UnicodeError) as error:
                self.log("Could not parse ProxyBridge event: " + str(error))

    def _add_or_update_proxy(self, port):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Proxy port must be 1-65535")
        if self.config_id is None:
            request = (_pack_u32(PBOP_ADD_PROXY) + _pack_u32(0) + _pack_string("127.0.0.1")
                       + _pack_u32(port) + _pack_string("") + _pack_string("") + _pack_u32(1))
            config_id = _uint_response(self._exchange(request))
            if not config_id:
                raise ProxyBridgeError("ProxyBridge could not configure EWP's local HTTP proxy")
            self.config_id = config_id
        elif self.proxy_port != port:
            request = (_pack_u32(PBOP_EDIT_PROXY) + _pack_u32(self.config_id) + _pack_u32(0)
                       + _pack_string("127.0.0.1") + _pack_u32(port) + _pack_string("")
                       + _pack_string("") + _pack_u32(1))
            if not _uint_response(self._exchange(request)):
                raise ProxyBridgeError("ProxyBridge could not update EWP's local HTTP proxy")
        self.proxy_port = port

    def ensure_route(self, executable, port):
        if (not executable or executable.casefold() in ("cmd.exe", "powershell.exe", "pwsh.exe", "wscript.exe", "cscript.exe")
                or executable in (".", "..") or any(c in executable for c in '\\/:*?"<>|')):
            raise ValueError("Select a Windows executable, not a command shell or path")
        self.connect()
        self._add_or_update_proxy(port)
        key = executable.casefold()
        if key not in self.rules:
            request = (_pack_u32(PBOP_ADD_RULE) + _pack_string(executable) + _pack_string("*")
                       + _pack_string("*") + _pack_string("*") + _pack_u32(0)
                       + _pack_u32(0) + _pack_u32(self.config_id) + _pack_u32(0))
            rule_id = _uint_response(self._exchange(request))
            if not rule_id:
                raise ProxyBridgeError("ProxyBridge could not add the executable routing rule")
            self.rules[key] = rule_id
        if not self.started:
            if not _uint_response(self._exchange(_pack_u32(PBOP_START))):
                raise ProxyBridgeError("ProxyBridge failed to start. Check its diagnostics and WinDivert driver status.")
            self.started = True
        return key

    def remove_route(self, executable):
        key = executable.casefold()
        rule_id = self.rules.get(key)
        if rule_id is None or not self.connected:
            return
        if not _uint_response(self._exchange(_pack_u32(PBOP_DELETE_RULE) + _pack_u32(rule_id))):
            raise ProxyBridgeError("ProxyBridge could not remove the routing rule for " + executable)
        self.rules.pop(key, None)
        self.log("Removed ProxyBridge rule for " + executable)

    def _close_handles(self):
        self._closed.set()
        if self._evt is not None:
            self._kernel32.CancelIoEx(self._evt, None)
            self._kernel32.CloseHandle(self._evt)
            self._evt = None
        if self._ctl is not None:
            self._kernel32.CloseHandle(self._ctl)
            self._ctl = None
        if self._reader and self._reader.is_alive() and threading.current_thread() is not self._reader:
            self._reader.join(timeout=2)
        self._reader = None

    def close(self):
        if not self.connected:
            self._close_handles()
            return
        try:
            if self.started:
                _uint_response(self._exchange(_pack_u32(PBOP_STOP)))
                self.started = False
            for executable in list(self.rules):
                rule_id = self.rules[executable]
                try:
                    _uint_response(self._exchange(_pack_u32(PBOP_DELETE_RULE) + _pack_u32(rule_id)))
                except Exception as error:
                    self.log("Could not remove ProxyBridge rule: " + str(error))
            self.rules.clear()
            if self.config_id is not None:
                try:
                    _uint_response(self._exchange(_pack_u32(PBOP_DELETE_PROXY) + _pack_u32(self.config_id)))
                except Exception as error:
                    self.log("Could not remove ProxyBridge proxy configuration: " + str(error))
                self.config_id = None
                self.proxy_port = None
        finally:
            self._close_handles()
            self.log("Disconnected from ProxyBridgeSvc")
